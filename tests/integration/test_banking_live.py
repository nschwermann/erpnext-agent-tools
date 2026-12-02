"""Banking (agent_tools/banking.py): the bank register and the transaction view, against the local stack.

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_banking_live.py

Read only, for people who keep the books, within the companies they may see. Adds a second company
(test_company_scope_live's), so it runs only on a scratch site, never demo.localhost or video.localhost.
"""

import pytest

from integration.test_agent_tools import admin, agent, bank_txn, books, status_of, word  # noqa: F401
from integration.test_bank_queue_live import KEEP_OFF
from integration.test_company_scope_live import PERSONAL, personal  # noqa: F401
from eat.erp.client import ERPClient, ERPError

pytestmark = pytest.mark.integration
SCOPED = "scoped-bookkeeper@eat.localhost"
NO_ROLE = "no-books-role@eat.localhost"


@pytest.fixture(scope="module", autouse=True)
def scratch(admin):  # noqa: F811
    site = admin.call("agent_tools.api.whoami", "GET").get("site")
    if not site or site in KEEP_OFF:
        pytest.skip(f"{site or 'this site'} may hold work a person is reviewing; point EAT_ERP_URL at a scratch site")
    return site


def user_client(admin, email, roles, company=None):  # noqa: F811
    """A person with `roles`, limited to `company` by a Company User Permission when given."""
    if not admin.exists("User", {"name": email}):
        admin.insert({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0,
                      "roles": [{"role": r} for r in roles]})
    if company and not admin.exists("User Permission", {"user": email, "allow": "Company", "for_value": company}):
        admin.insert({"doctype": "User Permission", "user": email, "allow": "Company", "for_value": company,
                      "apply_to_all_doctypes": 1})
    secret = admin.call("frappe.core.doctype.user.user.generate_keys", user=email)["api_secret"]
    return ERPClient(url=admin.url, api_key=admin.get_doc("User", email)["api_key"], api_secret=secret)


@pytest.fixture(scope="module")
def bookkeeper(admin, books, personal):  # noqa: F811
    """An Accounts User who may see the business only."""
    return user_client(admin, SCOPED, ["Accounts User"], company=books["company"])


@pytest.fixture(scope="module")
def outsider(admin):  # noqa: F811
    """A desk user with no bookkeeping role."""
    return user_client(admin, NO_ROLE, ["Sales User"])


@pytest.fixture(scope="module")
def entry(admin, books):  # noqa: F811
    """A journal entry paying for fuel from the books' bank account, and a bank line nothing accounts for."""
    tag = word()
    je = admin.insert({"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": books["company"],
                       "posting_date": books["date"], "docstatus": 1, "user_remark": f"Fuel for the van {tag}",
                       "accounts": [{"account": books["expense"], "debit_in_account_currency": 37.21},
                                    {"account": books["bank_gl"], "credit_in_account_currency": 37.21,
                                     "user_remark": f"Corner Gas {tag}"}]})["name"]
    line = bank_txn(admin, books, amount=12.34)
    return {"je": je, "line": line, "tag": tag}


def register(client, account, **kw):
    return client.call("agent_tools.banking.register_rows", "GET", account=account, **kw)


def refused(fn, *args, **kwargs) -> int:
    with pytest.raises(ERPError) as e:
        fn(*args, **kwargs)
    return status_of(e.value)


def test_accounts_list_the_business_bank_account(admin, books):  # noqa: F811
    got = admin.call("agent_tools.banking.accounts", "GET", company=books["company"])
    mine = next(a for a in got["accounts"] if a["ledger"] == books["bank_gl"])
    assert books["bank_account"] in mine["bank_accounts"]
    assert mine["kind"] in ("Bank", "Credit Card")


def test_the_register_has_the_entry_and_the_unmatched_bank_line(admin, books, entry):  # noqa: F811
    got = register(admin, books["bank_gl"], from_date=books["date"], to_date=books["date"], search=entry["tag"])
    row = next(r for r in got["rows"] if r["voucher_no"] == entry["je"])
    assert row["in_books"] and row["kind"] in ("Expense", "Credit Card Expense")
    assert row["spent"] == 37.21 and row["received"] is None
    assert row["payee"] == f"Corner Gas {entry['tag']}" and row["memo"] == f"Fuel for the van {entry['tag']}"
    assert row["category"] and row["balance"] is not None

    lines = register(admin, books["bank_gl"], from_date=books["date"], to_date=books["date"], status="bank", limit=1000)
    line = next(r for r in lines["rows"] if r["voucher_no"] == entry["line"])
    assert not line["in_books"] and line["spent"] == 12.34 and line["balance"] is None
    assert line["status"] in ("to_review", "pending", "needs_person")
    assert all(r["status"] in ("to_review", "pending", "needs_person") for r in lines["rows"])


def test_the_running_balance_ends_at_the_books_balance(admin, books):  # noqa: F811
    got = register(admin, books["bank_gl"], status="books", limit=1)
    acct = next(a for a in admin.call("agent_tools.banking.accounts", "GET", company=books["company"])["accounts"]
                if a["ledger"] == books["bank_gl"])
    assert got["closing"] == acct["books"]
    if got["rows"] and got["rows"][0]["date"] == max(r["date"] for r in got["rows"]):
        assert got["rows"][0]["balance"] == got["closing"]


def test_the_transaction_view_reads_a_journal_entry_and_a_bank_line(admin, books, entry):  # noqa: F811
    t = admin.call("agent_tools.banking.transaction", "GET", voucher_type="Journal Entry", voucher_no=entry["je"])
    assert t["kind"] in ("Expense", "Credit Card Expense") and t["total"] == 37.21
    assert t["account"]["account"] == books["bank_gl"] and t["account"]["direction"] == "out"
    assert [(l["account"], l["amount"]) for l in t["lines"]] == [(books["expense"], 37.21)]
    line = admin.call("agent_tools.banking.transaction", "GET", voucher_type="Bank Transaction", voucher_no=entry["line"])
    assert line["is_bank_line"] and line["amount"] == -12.34 and line["account"]["account"] == books["bank_gl"]


def test_a_bookkeeper_sees_their_company_only(bookkeeper, books, personal, entry):  # noqa: F811
    assert bookkeeper.call("agent_tools.banking.accounts", "GET")["companies"] == [books["company"]]
    assert register(bookkeeper, books["bank_gl"], from_date=books["date"], to_date=books["date"])["rows"] is not None
    assert bookkeeper.call("agent_tools.banking.transaction", "GET", voucher_type="Journal Entry",
                           voucher_no=entry["je"])["voucher_no"] == entry["je"]
    assert refused(bookkeeper.call, "agent_tools.banking.accounts", "GET", company=PERSONAL) == 403
    assert refused(register, bookkeeper, personal["gl"]) == 403
    assert refused(bookkeeper.call, "agent_tools.banking.transaction", "GET", voucher_type="Bank Transaction",
                   voucher_no=personal["line"]) == 403


@pytest.mark.parametrize("who", ["outsider", "agent"])
def test_no_bookkeeping_role_no_banking(request, who, books, entry):  # noqa: F811
    client = request.getfixturevalue(who)
    assert refused(client.call, "agent_tools.banking.accounts", "GET", company=books["company"]) == 403
    assert refused(register, client, books["bank_gl"]) == 403
    assert refused(client.call, "agent_tools.banking.transaction", "GET", voucher_type="Journal Entry",
                   voucher_no=entry["je"]) == 403
