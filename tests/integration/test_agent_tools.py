"""The agent_tools safety model, against the local ERPNext stack. Opt in with:

    uv run pytest -m integration

Runs on whatever company the site has (no reset), or applies the synthetic company to an empty
site. It adds a test bank account, bank transactions, proposals and log rows to that company.
"""

import os
import uuid

import pytest

import mini_company
from eat.erp.client import ERPClient, ERPError
from eat.migrate import plan as planmod
from eat.migrate.apply import Applier
from eat.migrate.snapshot import Snapshot

pytestmark = pytest.mark.integration
AGENT = "agent@eat.localhost"


@pytest.fixture(scope="module")
def admin():
    try:
        return ERPClient(user=os.environ.get("EAT_ERP_USER", "Administrator"),
                         password=os.environ.get("EAT_ERP_PASSWORD", "admin"))
    except ERPError as e:
        pytest.skip(f"local ERPNext not reachable: {e}")


@pytest.fixture(scope="module")
def agent(admin):
    keys = admin.call("agent_tools.api.provision_agent", email=AGENT, full_name="Test Agent")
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
    company = admin.get_list("Company", limit=1)[0]["name"]
    leaf = {"company": company, "is_group": 0, "disabled": 0}
    bank_gl = admin.get_list("Account", filters={**leaf, "account_type": "Bank"}, limit=1)[0]["name"]
    expense = admin.get_list("Account", filters={**leaf, "root_type": "Expense", "account_type": ""}, limit=1)[0]["name"]
    if not admin.exists("Bank", {"name": "EAT Test Bank"}):
        admin.insert({"doctype": "Bank", "bank_name": "EAT Test Bank"})
    bank_account = admin.exists("Bank Account", {"account": bank_gl, "bank": "EAT Test Bank"})
    if not bank_account:
        bank_account = admin.insert({"doctype": "Bank Account", "account_name": "EAT Test Checking", "bank": "EAT Test Bank",
                                     "account": bank_gl, "is_company_account": 1, "company": company})["name"]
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

    tag = uuid.uuid4().hex[:6].upper()
    csv = tmp_path / "statement.csv"
    csv.write_text(f"Date,Description,Amount\n{books['date']},POS DEBIT LANTERN CAFE {tag},-31.25\n"
                   f"{books['date']},POS DEBIT LANTERN CAFE {tag},-18.75\n")
    assert import_csv(admin, csv, books["bank_gl"])["added"] == 2
    assert import_csv(admin, csv, books["bank_gl"])["added"] == 0  # importing again adds nothing

    queue = agent.call("agent_tools.tools.list_bank_transactions", "GET", limit=500)
    mine = [t for t in queue if tag in t["description"]]
    assert len(mine) == 2 and all(t["ledger_account"] == books["bank_gl"] for t in mine)

    first = propose(agent, "Categorize Bank Transaction", {"bank_transaction": mine[0]["name"], "account": books["expense"]})
    admin.call("agent_tools.api.approve", names=[first["name"]])
    history = agent.call("agent_tools.tools.similar_history", "GET", description=f"LANTERN CAFE {tag}")
    assert history["accounts"][0]["account"] == books["expense"] and history["words_matched"] == 2

    second = propose(agent, "Categorize Bank Transaction", {"bank_transaction": mine[1]["name"], "account": books["expense"]})
    queue = agent.call("agent_tools.tools.list_bank_transactions", "GET", limit=500)
    assert next(t for t in queue if t["name"] == mine[1]["name"])["pending_proposal"] == second["name"]
    assert agent.call("agent_tools.tools.list_proposals", "GET", status="Pending")


def test_match_candidates_find_the_other_side(admin, agent, books):
    out = bank_txn(admin, books, amount=77.77, withdrawal=True)
    back = bank_txn(admin, books, amount=77.77, withdrawal=False)
    found = agent.call("agent_tools.tools.match_candidates", "GET", bank_transaction=out)
    assert back in {c["name"] for c in found}
