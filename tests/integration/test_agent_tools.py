"""The agent_tools safety model, against the local ERPNext stack. Opt in with:

    uv run pytest -m integration

Runs on whatever company the site has (no reset), or applies the synthetic company to an empty
site. It adds a test bank account, bank transactions, proposals and log rows to that company.
"""

import json
import os
import random
import string
import uuid

import pytest

import mini_company
from eat.erp.client import ERPClient, ERPError
from eat.migrate import plan as planmod
from eat.migrate.apply import Applier
from eat.migrate.snapshot import Snapshot

pytestmark = pytest.mark.integration
AGENT = "agent@eat.localhost"


def word() -> str:
    """A unique payee word. Payee matching reads letters only, so no digits."""
    return "".join(random.choices(string.ascii_uppercase, k=8))


@pytest.fixture(scope="module")
def admin():
    try:
        return ERPClient(user=os.environ.get("EAT_ERP_USER", "Administrator"),
                         password=os.environ.get("EAT_ERP_PASSWORD", "admin"))
    except ERPError as e:
        pytest.skip(f"local ERPNext not reachable: {e}")


@pytest.fixture(scope="module")
def agent(admin, books):
    # A site with more than one company needs `company` (test_company_scope_live adds a second).
    keys = admin.call("agent_tools.api.provision_agent", email=AGENT, full_name="Test Agent", company=books["company"])
    client = ERPClient(api_key=keys["api_key"], api_secret=keys["api_secret"])
    client.http.headers["X-Agent-Client"] = "pytest"
    return client


@pytest.fixture(scope="module")
def books(admin, tmp_path_factory):
    if not admin.get_list("Company", limit=1):
        mp = pytest.MonkeyPatch()
        mp.setenv("EAT_DATA_DIR", str(tmp_path_factory.mktemp("eat")))
        snap = Snapshot(mini_company.write(tmp_path_factory.getbasetemp()))
        run, _ = planmod.write(planmod.build(snap), snap)
        assert Applier(admin, run, log=lambda m: None).apply()["failed"] == 0
        mp.undo()
    # The first company: a site may also hold a second (test_company_scope_live adds one).
    company = admin.get_list("Company", order_by="creation asc", limit=1)[0]["name"]
    leaf = {"company": company, "is_group": 0, "disabled": 0}
    bank_gl = admin.get_list("Account", filters={**leaf, "account_type": "Bank", "root_type": "Asset"}, order_by="creation asc", limit=1)[0]["name"]
    expense = admin.get_list("Account", filters={**leaf, "root_type": "Expense", "account_type": ""}, limit=1)[0]["name"]
    from eat.bank import bank_account_for
    bank_account = bank_account_for(admin, bank_gl)  # the one already on this ledger account, or a new one
    years = admin.get_list("Fiscal Year", fields=["year_end_date"], order_by="year_end_date desc", limit=1)
    return {"company": company, "bank_gl": bank_gl, "expense": expense, "bank_account": bank_account,
            "date": years[0]["year_end_date"]}


def bank_txn(admin, books, amount=42.5, withdrawal=True):
    side = "withdrawal" if withdrawal else "deposit"
    return admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"],
                         "bank_account": books["bank_account"], side: amount,
                         "description": f"AGENT TEST COFFEE {uuid.uuid4().hex[:8]}"})["name"]


def propose(agent, proposal_type, payload, summary="test"):
    return agent.call("agent_tools.api.propose", proposal_type=proposal_type, summary=summary, payload=payload,
                      rationale="integration test", confidence=90)


def status_of(err: ERPError) -> int:
    return err.status_code


def drain(agent, timeout: float = 300) -> dict:
    """Run the rules engine until nothing is left to examine, and wait for the background sweep that
    every import queues: the engine decides new lines on its own now, not only when run_rules is called."""
    import time

    deadline = time.time() + timeout
    while agent._request("POST", "/api/method/agent_tools.engine.run", json={"limit": 2000})["remaining"]:
        assert time.time() < deadline, "the queue didn't drain"
    while True:
        h = agent.call("agent_tools.bank_queue.health", "GET")
        if h["not_examined"] == 0 and h["sweep"] not in ("queued", "started"):
            return h
        assert time.time() < deadline, f"the background sweep didn't finish: {h}"
        time.sleep(1)


def queue_lines(agent, tag: str) -> list[dict]:
    """Every unreconciled line whose description has `tag`, paging through list_bank_transactions."""
    found, after = [], None
    while True:
        page = agent.call("agent_tools.tools.list_bank_transactions", "GET", limit=500, after=after)
        found += [t for t in page if tag in (t["description"] or "")]
        if len(page) < 500:
            return found
        after = page[-1]["name"]


def proposals_for(admin, names, **filters) -> list[dict]:
    # POST, since a long list of names doesn't fit in a URL.
    return admin.call("frappe.client.get_list", doctype="Agent Proposal", limit_page_length=5000,
                      filters={"bank_transaction": ["in", list(names)], **filters},
                      fields=["name", "bank_transaction", "other_bank_transaction", "proposal_type", "status", "source",
                              "proposed_by", "confidence", "tier", "account", "description"])


def test_agent_can_read_the_books(agent, books):
    assert agent.get_list("Account", filters={"company": books["company"]}, limit=5)
    assert agent.get_list("GL Entry", limit=1) is not None
    assert agent.get_list("Bank Transaction", limit=1) is not None


@pytest.mark.parametrize("doc", [
    {"doctype": "Journal Entry", "voucher_type": "Journal Entry", "posting_date": "2026-11-20", "accounts": []},
    {"doctype": "Account", "account_name": "Agent Was Here", "parent_account": "", "company": ""},
    {"doctype": "Customer", "customer_name": "Agent Was Here"},
])
def test_agent_cannot_write_directly(agent, doc):
    with pytest.raises(ERPError) as e:
        agent.insert(doc)
    assert status_of(e.value) == 403


def test_categorize_then_approve(admin, agent, books):
    txn = bank_txn(admin, books)
    with pytest.raises(ERPError) as e:  # the agent can't reconcile it itself
        agent.update("Bank Transaction", txn, {"description": "edited"})
    assert status_of(e.value) == 403

    p = propose(agent, "Categorize Bank Transaction", {"bank_transaction": txn, "account": books["expense"]})
    assert p["status"] == "Pending" and p["bank_transaction"] == txn
    assert books["expense"] in p["preview"] and "42.50" in p["preview"]
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert doc["proposed_by"] == AGENT and doc["source"] == "pytest"
    # The columns a reviewer scans are written by the server, not the agent.
    expense_name = admin.get_doc("Account", books["expense"])["account_name"]
    assert (doc["amount"], doc["decision"], doc["account"]) == (-42.5, expense_name, books["expense"])
    assert doc["description"].startswith("AGENT TEST COFFEE") and doc["transaction_date"] == books["date"]
    # The columns a reviewer scans are filled by the server, not the agent.
    expense_name = admin.get_doc("Account", books["expense"])["account_name"]
    assert (doc["amount"], doc["decision"], doc["account"]) == (-42.5, expense_name, books["expense"])
    assert doc["description"].startswith("AGENT TEST COFFEE") and doc["transaction_date"] == books["date"]

    for attempt in (lambda: agent.update("Agent Proposal", p["name"], {"status": "Applied"}),
                    lambda: agent.call("agent_tools.api.approve", names=[p["name"]])):
        with pytest.raises(ERPError) as e:
            attempt()
        assert status_of(e.value) == 403

    [result] = admin.call("agent_tools.api.approve", names=[p["name"]], note="looks right")
    assert result["status"] == "Applied", result
    je = admin.get_doc("Journal Entry", result["result"])
    assert je["docstatus"] == 1 and je["voucher_type"] == "Bank Entry"
    assert {(r["account"], r["debit"], r["credit"]) for r in je["accounts"]} == {
        (books["bank_gl"], 0, 42.5), (books["expense"], 42.5, 0)}
    bt = admin.get_doc("Bank Transaction", txn)
    assert bt["unallocated_amount"] == 0 and bt["status"] == "Reconciled"
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert doc["reviewed_by"] == "Administrator" and doc["result_name"] == je["name"]

    [again] = admin.call("agent_tools.api.approve", names=[p["name"]])
    assert again["skipped"]  # applying twice does nothing


def test_invalid_proposal_is_refused_when_proposed(agent, books):
    unbalanced = {"company": books["company"], "posting_date": books["date"],
                  "accounts": [{"account": books["expense"], "debit": 10}, {"account": books["bank_gl"], "credit": 9}]}
    with pytest.raises(ERPError) as e:
        propose(agent, "Journal Entry", unbalanced)
    assert "don't balance" in str(e.value)


def test_failed_apply_rolls_back_and_can_be_retried(admin, agent, books):
    remark = f"retry test {uuid.uuid4().hex[:8]}"
    payload = {"company": books["company"], "posting_date": books["date"], "user_remark": remark,
               "accounts": [{"account": books["expense"], "debit": 5}, {"account": books["bank_gl"], "credit": 5}]}
    p = propose(agent, "Journal Entry", payload)
    admin.update("Account", books["expense"], {"disabled": 1})
    try:
        [failed] = admin.call("agent_tools.api.approve", names=[p["name"]])
    finally:
        admin.update("Account", books["expense"], {"disabled": 0})
    assert failed["status"] == "Failed" and "disabled" in failed["error"]
    assert not admin.get_list("Journal Entry", filters={"user_remark": remark})
    [ok] = admin.call("agent_tools.api.approve", names=[p["name"]])
    assert ok["status"] == "Applied"
    assert len(admin.get_list("Journal Entry", filters={"user_remark": remark, "docstatus": 1})) == 1


def test_reject(admin, agent, books):
    p = propose(agent, "Categorize Bank Transaction", {"bank_transaction": bank_txn(admin, books), "account": books["expense"]})
    [r] = admin.call("agent_tools.api.reject", names=[p["name"]], note="wrong account")
    assert r["status"] == "Rejected"
    [again] = admin.call("agent_tools.api.approve", names=[p["name"]])
    assert again["skipped"] and again["status"] == "Rejected"


def test_bank_rule_and_party_proposals(admin, agent, books):
    tag = uuid.uuid4().hex[:6]
    rule = propose(agent, "Bank Transaction Rule", {
        "rule_name": f"Coffee {tag}", "company": books["company"], "transaction_type": "Withdrawal",
        "description_rules": [{"check": "Contains", "value": "COFFEE"}], "account": books["expense"]})
    assert 'contains "COFFEE"' in rule["preview"]
    group = admin.get_list("Supplier Group", filters={"is_group": 0}, limit=1)[0]["name"]
    supplier = propose(agent, "Supplier", {"supplier_name": f"Corner Coffee {tag}", "supplier_group": group})
    results = admin.call("agent_tools.api.approve", names=[rule["name"], supplier["name"]])
    assert [r["status"] for r in results] == ["Applied", "Applied"], results
    assert admin.get_doc("Bank Transaction Rule", results[0]["result"])["account"] == books["expense"]
    assert admin.get_doc("Supplier", results[1]["result"])["supplier_name"] == f"Corner Coffee {tag}"


def test_proposals_and_log_are_immutable_even_for_admin(admin, agent, books):
    p = propose(agent, "Categorize Bank Transaction", {"bank_transaction": bank_txn(admin, books), "account": books["expense"]})
    for attempt in (lambda: admin.update("Agent Proposal", p["name"], {"summary": "edited"}),
                    lambda: admin._request("DELETE", f"/api/resource/Agent Proposal/{p['name']}")):
        with pytest.raises(ERPError) as e:
            attempt()
        assert status_of(e.value) == 403
    log = admin.get_list("Agent Action Log", filters={"user": AGENT}, limit=1)[0]["name"]
    for attempt in (lambda: admin.update("Agent Action Log", log, {"tool": "edited"}),
                    lambda: admin._request("DELETE", f"/api/resource/Agent Action Log/{log}")):
        with pytest.raises(ERPError) as e:
            attempt()
        assert status_of(e.value) == 403


def test_every_agent_call_is_logged_server_side(admin, agent, books):
    marker = uuid.uuid4().hex[:8]
    agent.http.headers["X-Agent-Tool"] = f"list_accounts {marker}"
    try:
        agent.get_list("Account", limit=1)
    finally:
        del agent.http.headers["X-Agent-Tool"]
    with pytest.raises(ERPError):
        agent.insert({"doctype": "Journal Entry", "posting_date": "2026-11-20", "accounts": []})
    p = propose(agent, "Supplier", {"supplier_name": f"Logged {marker}"})

    fields = ["tool", "outcome", "status_code", "proposal", "http_method", "args"]
    rows = admin.get_list("Agent Action Log", filters={"user": AGENT}, fields=fields, order_by="creation desc", limit=10)
    by_tool = {r["tool"]: r for r in reversed(rows)}  # newest wins
    assert by_tool[f"list_accounts {marker}"]["outcome"] == "OK"
    denied = by_tool["POST resource/Journal Entry"]
    assert denied["outcome"] == "Denied" and denied["status_code"] == 403
    proposed = by_tool["agent_tools.api.propose"]
    assert proposed["outcome"] == "OK" and proposed["proposal"] == p["name"] and marker in proposed["args"]
    assert not admin.get_list("Agent Action Log", filters={"user": "Administrator"}, limit=1)


def test_read_tools_see_history_and_queue(admin, agent, books, tmp_path):
    from eat.bank import import_csv

    tag = word()
    csv = tmp_path / "statement.csv"
    # A payee no earlier run or seeded history shares two words with, so its history is its own.
    payee = f"{word()} {tag}"
    csv.write_text(f"Date,Description,Amount\n{books['date']},POS DEBIT {payee},-31.25\n"
                   f"{books['date']},POS DEBIT {payee},-18.75\n")
    assert import_csv(admin, csv, books["bank_gl"])["added"] == 2
    assert import_csv(admin, csv, books["bank_gl"])["added"] == 0  # importing again adds nothing

    mine = queue_lines(agent, tag)
    assert len(mine) == 2 and all(t["ledger_account"] == books["bank_gl"] for t in mine)

    first = propose(agent, "Categorize Bank Transaction", {"bank_transaction": mine[0]["name"], "account": books["expense"]})
    admin.call("agent_tools.api.approve", names=[first["name"]])
    history = agent.call("agent_tools.tools.similar_history", "GET", description=payee, company=books["company"])
    assert history["accounts"][0]["account"] == books["expense"] and history["strength"] == 1.0

    second = propose(agent, "Categorize Bank Transaction", {"bank_transaction": mine[1]["name"], "account": books["expense"]})
    row = next(t for t in queue_lines(agent, tag) if t["name"] == mine[1]["name"])
    # The background rules engine may have filed one too; either way the line shows an open proposal.
    assert row["pending_proposal"] in {p["name"] for p in proposals_for(admin, [mine[1]["name"]], status="Pending")}
    assert second["name"] in {p["name"] for p in proposals_for(admin, [mine[1]["name"]], status="Pending")}
    assert row["queue_state"] == "Proposed"
    assert agent.call("agent_tools.tools.list_proposals", "GET", status="Pending")


def test_a_transfer_pairs_with_its_other_side(admin, agent, books):
    from eat.bank import bank_account_for

    others = [a["name"] for a in admin.get_list("Account", filters={"company": books["company"], "account_type": "Bank", "is_group": 0})
              if a["name"] != books["bank_gl"]]
    if not others:
        pytest.skip("the company has only one bank account")
    other_bank = bank_account_for(admin, others[0])
    amount = round(random.uniform(100, 999), 2)  # unique, so no earlier run's line is a second "other side"
    out = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": books["bank_account"],
                        "withdrawal": amount, "description": "ONLINE TRANSFER TO SAVINGS"})["name"]
    back = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": other_bank,
                         "deposit": amount, "description": "ONLINE TRANSFER FROM CHECKING"})["name"]
    drain(agent)
    [transfer] = [p for p in proposals_for(admin, [out, back], status="Pending") if p["proposal_type"] == "Internal Transfer"]
    doc = admin.get_doc("Agent Proposal", transfer["name"])
    assert doc["proposal_type"] == "Internal Transfer" and {doc["bank_transaction"], doc["other_bank_transaction"]} == {out, back}
    assert (doc["confidence"], doc["tier"]) == (97, "Bulk")
    [applied] = admin.call("agent_tools.api.approve", names=[doc["name"]])
    assert applied["status"] == "Applied", applied
    assert {admin.get_doc("Bank Transaction", n)["status"] for n in (out, back)} == {"Reconciled"}


def test_a_transfer_already_in_the_books_matches_its_entry(admin, agent, books):
    """Migrated books have a journal entry for each card payment: both bank lines match it, and no
    second transfer is proposed."""
    from eat.bank import bank_account_for

    others = [a["name"] for a in admin.get_list("Account", filters={"company": books["company"], "account_type": "Bank", "is_group": 0})
              if a["name"] != books["bank_gl"]]
    if not others:
        pytest.skip("the company has only one bank account")
    other_bank = bank_account_for(admin, others[0])
    amount = round(random.uniform(100, 999), 2)
    entry = admin.insert({"doctype": "Journal Entry", "company": books["company"], "posting_date": books["date"], "docstatus": 1,
                          "accounts": [{"account": others[0], "debit_in_account_currency": amount},
                                       {"account": books["bank_gl"], "credit_in_account_currency": amount}]})["name"]
    out = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": books["bank_account"],
                        "withdrawal": amount, "description": "ONLINE TRANSFER TO SAVINGS"})["name"]
    back = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": other_bank,
                         "deposit": amount, "description": "ONLINE TRANSFER FROM CHECKING"})["name"]
    drain(agent)
    got = proposals_for(admin, [out, back], status="Pending")
    assert {p["proposal_type"] for p in got} == {"Match Bank Transaction"}, got
    assert {json.loads(admin.get_doc("Agent Proposal", p["name"])["payload"])["vouchers"][0]["payment_name"] for p in got} == {entry}
    assert len(got) == 2


def test_one_entry_is_matched_to_one_line(admin, agent, books):
    """Two months of the same subscription, one month in the books: only one line claims the entry."""
    amount = round(random.uniform(100, 999), 2)
    entry = admin.insert({"doctype": "Journal Entry", "company": books["company"], "posting_date": books["date"], "docstatus": 1,
                          "accounts": [{"account": books["expense"], "debit_in_account_currency": amount},
                                       {"account": books["bank_gl"], "credit_in_account_currency": amount}]})["name"]
    lines = [admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": books["bank_account"],
                           "withdrawal": amount, "description": f"SUBSCRIPTION {word()}"})["name"] for _ in range(2)]
    drain(agent)
    claims = [p for p in proposals_for(admin, lines, status="Pending") if p["proposal_type"] == "Match Bank Transaction"
              and entry in admin.get_doc("Agent Proposal", p["name"])["payload"]]
    assert len(claims) == 1, claims


def test_rules_engine_decides_what_it_can_and_scores_it(admin, agent, books, tmp_path):
    from eat.bank import import_csv

    tag = word()
    payee = f"Lantern Cafe {tag}"
    # Twelve past purchases from this payee, all to the expense account: the payee index learns them on submit.
    for i in range(12):
        admin.insert({"doctype": "Journal Entry", "docstatus": 1, "company": books["company"], "posting_date": books["date"],
                      "user_remark": f"QBO Cash {i} {payee}", "accounts": [
                          {"account": books["bank_gl"], "credit_in_account_currency": 20 + i, "user_remark": payee},
                          {"account": books["expense"], "debit_in_account_currency": 20 + i,
                           "cost_center": admin.get_list("Cost Center", filters={"company": books["company"], "is_group": 0}, limit=1)[0]["name"]}]})
    csv = tmp_path / "statement.csv"
    csv.write_text(f"Date,Description,Amount\n{books['date']},POS DEBIT LANTERN CAFE {tag} #4471,-24.50\n"
                   f"{books['date']},NEVER SEEN BEFORE {tag},-9.99\n")
    import_csv(admin, csv, books["bank_gl"])

    drain(agent)
    lines = {t["description"]: t for t in queue_lines(agent, tag)}
    known, unknown = lines[f"POS DEBIT LANTERN CAFE {tag} #4471"], lines[f"NEVER SEEN BEFORE {tag}"]
    [filed] = proposals_for(admin, [known["name"], unknown["name"]])
    assert filed["bank_transaction"] == known["name"] and known["queue_state"] == "Proposed"
    assert filed["proposal_type"] == "Categorize Bank Transaction" and filed["account"] == books["expense"]
    assert (filed["confidence"], filed["tier"], filed["source"]) == (93, "Bulk", "rules engine")
    assert unknown["queue_state"] == "Needs Person" and unknown["queue_reason"].startswith("Rules engine: no history")

    # Running it again files nothing new for these lines.
    again = agent._request("POST", "/api/method/agent_tools.engine.run", json={})
    assert not [f for f in again["filed"] if f["bank_transaction"] in (known["name"], unknown["name"])]
    assert len(proposals_for(admin, [known["name"], unknown["name"]])) == 1


def test_the_agent_cannot_raise_a_score(admin, agent, books):
    p = propose(agent, "Categorize Bank Transaction", {"bank_transaction": bank_txn(admin, books), "account": books["expense"]})
    doc = admin.get_doc("Agent Proposal", p["name"])
    assert doc["agent_confidence"] == 90 and doc["confidence"] < 90  # what the agent said is kept, not used
    flagged = agent.call("agent_tools.api.propose", proposal_type="Categorize Bank Transaction", summary="flagged",
                         payload={"bank_transaction": bank_txn(admin, books), "account": books["expense"]},
                         rationale="test", confidence=99, warning_flags=["possible_duplicate"])
    assert flagged["tier"] == "Hold" and flagged["evidence"]["flags"] == ["possible_duplicate"]
