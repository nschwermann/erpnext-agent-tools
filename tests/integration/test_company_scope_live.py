"""An agent limited to one company, on a site that holds two (a business and its owner's personal books).

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_company_scope_live.py

Adds a second company to the site, so it runs only on a scratch site: it asks the server which site it
reached (the frontend serves one site whatever the hostname) and refuses demo.localhost and video.localhost.
"""

import pytest

from integration.test_agent_tools import admin, books, propose, status_of, word  # noqa: F401
from integration.test_bank_queue_live import KEEP_OFF, history
from eat.erp.client import ERPClient, ERPError

pytestmark = pytest.mark.integration
PERSONAL = "Scope Test Personal"
SCOPED = "scoped-agent@eat.localhost"


@pytest.fixture(scope="module", autouse=True)
def scratch(admin):  # noqa: F811
    """Before anything else touches the site: which one this is, by the server's own answer."""
    site = admin.call("agent_tools.api.whoami", "GET").get("site")
    if not site or site in KEEP_OFF:
        pytest.skip(f"{site or 'this site'} may hold work a person is reviewing; point EAT_ERP_URL at a scratch site")
    return site


@pytest.fixture(scope="module")
def personal(admin, books):  # noqa: F811
    """A second company with its own bank account and one unreconciled line."""
    if not admin.exists("Company", {"name": PERSONAL}):
        admin.insert({"doctype": "Company", "company_name": PERSONAL, "abbr": "STP", "country": "United States",
                      "default_currency": "USD", "chart_of_accounts": "Standard"})
    group = admin.get_list("Account", filters={"company": PERSONAL, "account_type": "Bank", "is_group": 1}, limit=1)
    parent = group[0]["name"] if group else admin.get_list(
        "Account", filters={"company": PERSONAL, "root_type": "Asset", "is_group": 1}, order_by="lft asc", limit=1)[0]["name"]
    gl = admin.exists("Account", {"company": PERSONAL, "account_name": "Personal Checking"}) or admin.insert({
        "doctype": "Account", "account_name": "Personal Checking", "company": PERSONAL, "parent_account": parent,
        "account_type": "Bank"})["name"]
    from eat.bank import bank_account_for

    bank_account = bank_account_for(admin, gl)
    line = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "bank_account": bank_account,
                         "withdrawal": 61.25, "description": f"GROCERY {word()}"})["name"]
    expense = admin.get_list("Account", filters={"company": PERSONAL, "root_type": "Expense", "is_group": 0}, limit=1)[0]["name"]
    return {"company": PERSONAL, "bank_account": bank_account, "gl": gl, "line": line, "expense": expense}


@pytest.fixture(scope="module")
def scoped(admin, books, personal):  # noqa: F811
    keys = admin.call("agent_tools.api.provision_agent", email=SCOPED, full_name="Scoped Agent", company=books["company"])
    assert keys["companies"] == [books["company"]]
    client = ERPClient(url=admin.url, api_key=keys["api_key"], api_secret=keys["api_secret"])
    client.http.headers["X-Agent-Client"] = "pytest"
    return client


def refused(fn, *args, **kwargs) -> int:
    with pytest.raises(ERPError) as e:
        fn(*args, **kwargs)
    return status_of(e.value)


def test_whoami_lists_only_the_agents_company(scoped, books, admin):  # noqa: F811
    assert scoped.call("agent_tools.api.whoami", "GET")["companies"] == [books["company"]]
    assert {books["company"], PERSONAL} <= set(admin.call("agent_tools.api.whoami", "GET")["companies"])


def test_reads_leave_out_the_other_company(scoped, admin, personal):  # noqa: F811
    lines = scoped.call("agent_tools.tools.list_bank_transactions", "GET", limit=500)
    assert personal["line"] not in {r["name"] for r in lines}
    assert not scoped.call("agent_tools.tools.list_accounts", "GET", company=PERSONAL)
    assert not scoped.get_list("GL Entry", filters={"company": PERSONAL}, limit=1)
    assert refused(scoped.call, "agent_tools.tools.match_candidates", "GET", bank_transaction=personal["line"]) == 403
    assert refused(scoped.call, "agent_tools.tools.trial_balance", "GET", company=PERSONAL, as_of="2026-01-31") == 403
    assert refused(scoped.call, "agent_tools.tools.similar_history", "GET", description="GROCERY", company=PERSONAL) == 403


def test_similar_history_needs_a_company_only_when_the_caller_sees_two(scoped, admin):  # noqa: F811
    assert "accounts" in scoped.call("agent_tools.tools.similar_history", "GET", description="COFFEE")
    assert refused(admin.call, "agent_tools.tools.similar_history", "GET", description="COFFEE") == 417


def test_the_queue_counts_only_the_agents_lines(scoped, admin, personal):  # noqa: F811
    admin._request("POST", "/api/method/agent_tools.engine.run", json={"bank_account": personal["bank_account"]})
    assert personal["line"] in {r["bank_transaction"] for r in admin.call(
        "agent_tools.bank_queue.needs_person", "GET", bank_account=personal["bank_account"])["lines"]}
    seen = scoped.call("agent_tools.bank_queue.needs_person", "GET", bank_account=personal["bank_account"])
    assert seen["lines"] == [] and seen["total"] == 0
    health = scoped.call("agent_tools.bank_queue.health", "GET", bank_account=personal["bank_account"])
    assert sum(health["by_state"].values()) == 0
    ran = scoped._request("POST", "/api/method/agent_tools.engine.run", json={"bank_account": personal["bank_account"],
                                                                             "recheck": 1})
    assert ran["examined"] == 0 and ran["remaining"] == 0 and ran["requeued"] == 0


def test_the_agent_cannot_file_or_flag_in_the_other_company(scoped, admin, personal):  # noqa: F811
    assert refused(propose, scoped, "Categorize Bank Transaction",
                   {"bank_transaction": personal["line"], "account": personal["expense"]}) == 403
    assert refused(propose, scoped, "Journal Entry", {"company": PERSONAL, "posting_date": "2026-01-15", "accounts": [
        {"account": personal["expense"], "debit": 5}, {"account": personal["gl"], "credit": 5}]}) == 403
    mine = propose(admin, "Categorize Bank Transaction", {"bank_transaction": personal["line"], "account": personal["expense"]})
    assert refused(scoped.call, "agent_tools.api.flag_proposal", proposal=mine["name"], concern="not mine") == 403



def test_review_queue_leaves_out_the_other_companys_engine_proposals(scoped, admin, books, personal):  # noqa: F811
    """Three past uses of a payee in the personal books, so the engine files its proposal there at Review."""
    tag = word()
    history(admin, {**books, "company": PERSONAL, "bank_gl": personal["gl"], "expense": personal["expense"]},
            f"Corner Market {tag}", n=3)
    line = admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": books["date"], "withdrawal": 23.75,
                         "bank_account": personal["bank_account"], "description": f"CORNER MARKET {tag}"})["name"]
    admin._request("POST", "/api/method/agent_tools.engine.run", json={"bank_account": personal["bank_account"]})

    def lines(client):
        rows, after = [], None
        while True:
            page = client.call("agent_tools.tools.review_queue", "GET", after=after, limit=200)
            rows += [r["line"] for r in page["rows"]]
            if not page.get("next"):
                return rows, page["total"]
            after = page["next"]

    everyone, total = lines(admin)
    assert line in everyone
    mine, my_total = lines(scoped)
    assert line not in mine and my_total == total - sum(1 for r in admin.call(
        "agent_tools.tools.review_queue", "GET", bank_account=personal["bank_account"], limit=200)["rows"])
