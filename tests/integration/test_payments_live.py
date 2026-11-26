"""Matching a bank line to a voucher only when ERPNext could reconcile it, against a live site.

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_payments_live.py

Refuses to run on demo.localhost or video.localhost.
"""

import random

import pytest

from integration.test_agent_tools import admin, agent, books, drain, proposals_for, propose  # noqa: F401
from integration.test_bank_queue_live import scratch_site  # noqa: F401
from eat.erp.client import ERPError

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def ledger(admin, books):  # noqa: F811
    leaf = {"company": books["company"], "is_group": 0, "disabled": 0}

    def account(**f):
        return admin.get_list("Account", filters={**leaf, **f}, limit=1)[0]["name"]

    return {"receivable": account(account_type="Receivable"), "payable": account(account_type="Payable"),
            "income": account(root_type="Income", account_type=""),
            "cost_center": admin.get_list("Cost Center", filters={"company": books["company"], "is_group": 0}, limit=1)[0]["name"],
            "customer": admin.get_list("Customer", limit=1)[0]["name"],
            "supplier": admin.get_list("Supplier", limit=1)[0]["name"]}


def amount() -> float:
    return round(random.uniform(1000, 9999), 2)  # unique enough that no other voucher has it


def line(admin, books, value: float, description: str) -> str:  # noqa: F811
    side = "deposit" if value > 0 else "withdrawal"
    return admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": books["bank_account"],
                         side: abs(value), "description": description})["name"]


def sales_invoice(admin, books, ledger, value: float) -> str:  # noqa: F811
    return admin.insert({"doctype": "Sales Invoice", "docstatus": 1, "customer": ledger["customer"], "company": books["company"],
                         "posting_date": books["date"], "set_posting_time": 1, "due_date": books["date"],
                         "debit_to": ledger["receivable"], "update_stock": 0, "disable_rounded_total": 1,
                         "items": [{"item_name": "Services", "description": "Services", "uom": "Nos", "conversion_factor": 1,
                                    "qty": 1, "rate": value, "income_account": ledger["income"],
                                    "cost_center": ledger["cost_center"]}]})["name"]


def receipt(admin, books, ledger, value: float) -> str:  # noqa: F811
    """A customer payment already recorded into the bank account, not yet reconciled."""
    return admin.insert({"doctype": "Payment Entry", "docstatus": 1, "payment_type": "Receive", "company": books["company"],
                         "posting_date": books["date"], "party_type": "Customer", "party": ledger["customer"],
                         "paid_from": ledger["receivable"], "paid_to": books["bank_gl"], "paid_amount": value,
                         "received_amount": value, "source_exchange_rate": 1, "target_exchange_rate": 1,
                         "reference_no": "Mobile deposit", "reference_date": books["date"]})["name"]


def match(agent, bt, doctype, name, value):  # noqa: F811
    return propose(agent, "Match Bank Transaction",
                   {"bank_transaction": bt, "vouchers": [{"payment_doctype": doctype, "payment_name": name, "amount": value}]})


def test_a_deposit_cannot_be_matched_to_an_unpaid_invoice(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    si = sales_invoice(admin, books, ledger, value)
    bt = line(admin, books, value, "ACH CREDIT CUSTOMER PAYMENT")
    with pytest.raises(ERPError) as e:
        match(agent, bt, "Sales Invoice", si, value)
    text = str(e.value)
    assert f"Sales Invoice {si} doesn't post to" in text and "propose_payment" in text


def test_a_recorded_payment_matches_with_the_ledgers_amount(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    pe = receipt(admin, books, ledger, value)
    bt = line(admin, books, value, "MOBILE DEPOSIT")
    p = match(agent, bt, "Payment Entry", pe, 1.00)  # the agent's amount is ignored
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert f"{value:,.2f}" in doc["preview"] and '"amount": ' + str(value) in doc["payload"]
    [ok] = admin.call("agent_tools.api.approve", names=[p["name"]])
    assert ok["status"] == "Applied", ok
    assert admin.get_doc("Bank Transaction", bt)["status"] == "Reconciled"

    # One payment can't be matched to a second bank line.
    again = line(admin, books, value, "MOBILE DEPOSIT")
    with pytest.raises(ERPError) as e:
        match(agent, again, "Payment Entry", pe, value)
    assert f"already reconciled against {bt}" in str(e.value)


def test_money_moving_the_other_way_is_refused(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    pe = receipt(admin, books, ledger, value)
    bt = line(admin, books, -value, "WITHDRAWAL")
    with pytest.raises(ERPError) as e:
        match(agent, bt, "Payment Entry", pe, value)
    assert "moves money into" in str(e.value) and "withdrawal" in str(e.value)


def test_a_cancelled_payment_is_refused(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    pe = receipt(admin, books, ledger, value)
    admin.call("frappe.client.cancel", doctype="Payment Entry", name=pe)
    bt = line(admin, books, value, "MOBILE DEPOSIT")
    with pytest.raises(ERPError) as e:
        match(agent, bt, "Payment Entry", pe, value)
    assert "isn't submitted" in str(e.value)


def test_the_rules_engine_still_files_its_valid_matches(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    pe = receipt(admin, books, ledger, value)
    good = line(admin, books, value, "MOBILE DEPOSIT REF 4471")
    drain(agent)
    [p] = proposals_for(admin, [good], status="Pending")
    assert p["proposal_type"] == "Match Bank Transaction" and p["source"] == "rules engine"
    assert pe in admin.get_doc("Agent Proposal", p["name"])["payload"]


def pay(agent, bt, invoice, **extra):  # noqa: F811
    return propose(agent, "Record Payment", {"bank_transaction": bt, "invoice_doctype": "Sales Invoice", "invoice": invoice,
                                             **extra})


def gl(admin, voucher):  # noqa: F811
    rows = admin.call("frappe.client.get_list", doctype="GL Entry", limit_page_length=50,
                      filters={"voucher_no": voucher, "is_cancelled": 0}, fields=["account", "debit", "credit", "party"])
    return {(r["account"], r["debit"], r["credit"]) for r in rows}


def test_propose_payment_checks_the_invoice_at_filing(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    si = sales_invoice(admin, books, ledger, value)
    deposit = line(admin, books, value, "ACH CREDIT PAYMENT")
    for extra, message in (({"amount": value + 1}, "more than the"), ({"party": "Somebody Else"}, "not Somebody Else's")):
        with pytest.raises(ERPError) as e:
            pay(agent, deposit, si, **extra)
        assert message in str(e.value)
    small = line(admin, books, round(value / 2, 2), "ACH CREDIT PAYMENT")
    with pytest.raises(ERPError) as e:  # more than the line has
        pay(agent, small, si, amount=value)
    assert "unreconciled on this bank line" in str(e.value)
    withdrawal = line(admin, books, -value, "ACH DEBIT")
    with pytest.raises(ERPError) as e:
        pay(agent, withdrawal, si)
    assert "is money in" in str(e.value)
    p = pay(agent, small, si)  # a part payment defaults to what the line has
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert '"amount": ' + str(round(value / 2, 2)) in doc["payload"] and "part payment" in doc["preview"]
    assert doc["tier"] in ("Review", "Hold") and doc["proposal_type"] == "Record Payment"


def test_approving_a_payment_posts_it_pays_the_invoice_and_reconciles_the_line(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    si = sales_invoice(admin, books, ledger, value)
    bt = line(admin, books, value, "ACH CREDIT PAYMENT")
    p = pay(agent, bt, si)
    [result] = admin.call("agent_tools.api.approve", names=[p["name"]])
    assert result["status"] == "Applied", result
    pe = admin.get_doc("Payment Entry", result["result"])
    assert (pe["docstatus"], pe["payment_type"], pe["party"], pe["paid_amount"]) == (1, "Receive", ledger["customer"], value)
    assert pe["references"][0]["reference_name"] == si and pe["owner"] == "Administrator"  # posted as the approver
    assert gl(admin, pe["name"]) == {(books["bank_gl"], value, 0), (ledger["receivable"], 0, value)}
    invoice = admin.get_doc("Sales Invoice", si)
    assert invoice["outstanding_amount"] == 0 and invoice["status"] == "Paid"
    line_doc = admin.get_doc("Bank Transaction", bt)
    assert line_doc["status"] == "Reconciled" and line_doc["payment_entries"][0]["payment_entry"] == pe["name"]


def test_a_part_payment_leaves_the_invoice_partly_paid(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    si = sales_invoice(admin, books, ledger, value)
    bt = line(admin, books, round(value / 4, 2), "ACH CREDIT PAYMENT")
    [result] = admin.call("agent_tools.api.approve", names=[pay(agent, bt, si)["name"]])
    assert result["status"] == "Applied", result
    invoice = admin.get_doc("Sales Invoice", si)
    assert invoice["outstanding_amount"] == round(value - round(value / 4, 2), 2) and invoice["status"] == "Partly Paid"


def test_the_rules_engine_records_a_named_customers_payment_of_one_open_invoice(admin, agent, books, ledger):  # noqa: F811
    value = amount()
    si = sales_invoice(admin, books, ledger, value)
    customer = ledger["customer"].upper().replace("'", "")
    bt = line(admin, books, value, f"ACH CREDIT {customer} PAYMENT")
    drain(agent)
    [p] = proposals_for(admin, [bt], status="Pending")
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert doc["proposal_type"] == "Record Payment" and si in doc["payload"] and doc["source"] == "rules engine"
    assert doc["tier"] == "Review"  # never Bulk
