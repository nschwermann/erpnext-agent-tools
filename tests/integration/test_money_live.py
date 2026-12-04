"""Personal money end to end: Plaid lines land in Money, transfers pair, suggestions learn, splits add up.

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_money_live.py

Uses the fake Plaid of test_plaid_live.py; scratch sites only.
"""

import random

import pytest

from integration.test_agent_tools import admin, books, word  # noqa: F401
from integration.test_company_scope_live import scratch  # noqa: F401
from integration.test_plaid_live import assign, plaid, sync, synced  # noqa: F401

pytestmark = pytest.mark.integration
GROCER = f"CORNER GROCER {word()}"  # payee history is per payee: a fresh one each run


def add(fake, key, amount, date, name, pfc=None):
	t = {"transaction_id": f"tx-{key}-{fake.tag}-{len(fake.events)}", "account_id": f"{key}-{fake.tag}", "amount": amount,
		 "date": date, "name": name, "merchant_name": name.title(), "pending": False,
		 "personal_finance_category": {"detailed": pfc, "primary": (pfc or "").split("_")[0] or None} if pfc else None}
	fake.events.append(("added", t))
	return t


def money_lines(admin, fake, key=None):
	tx = admin.get_list("Money Transaction", filters={"plaid_transaction_id": ["like", f"tx-{key or '%'}-{fake.tag}-%"]},
						fields=["name", "plaid_transaction_id", "account", "amount", "category", "suggested_category", "suggestion",
								"reviewed", "transfer_pair", "payee"], order_by="plaid_transaction_id")
	return {t["plaid_transaction_id"]: t for t in tx}


@pytest.fixture(scope="module")
def linked(admin, plaid):  # noqa: F811
	plaid.accounts = [plaid.account("chk", "Checking", "3333", "depository", "checking", 5000.00),
					  plaid.account("card", "Card", "4444", "credit", "credit card", 300.00)]
	plaid.target = add(plaid, "card", 85.20, "2026-11-01", "TARGET", "GENERAL_MERCHANDISE_SUPERSTORES")
	plaid.grocer = add(plaid, "card", 42.10, "2026-11-02", GROCER, "FOOD_AND_DRINK_GROCERIES")
	plaid.pay_out = add(plaid, "chk", 187.40, "2026-11-05", "EXAMPLE BANK ONLINE PMT", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
	plaid.pay_in = add(plaid, "card", -187.40, "2026-11-06", "PAYMENT THANK YOU", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
	got = admin.call("agent_tools.plaid.finish", link_token="link-fake")["connections"]
	name = got[0]["name"]
	synced(admin, name)
	assign(admin, name, chk={"money": 1}, card={"money": 1})
	sync(admin, name)
	return name


def test_personal_lines_land_in_money_not_the_books(admin, plaid, linked):
	lines = money_lines(admin, plaid)
	assert len(lines) == 4
	t = lines[plaid.target["transaction_id"]]
	assert (t["amount"], t["payee"], t["reviewed"]) == (-85.20, "Target", 0)
	assert lines[plaid.grocer["transaction_id"]]["suggested_category"] == "Groceries"
	assert not admin.get_list("Bank Transaction", filters={"transaction_id": ["like", f"tx-%-{plaid.tag}-%"]})
	accounts = {a["plaid_account_id"]: a for a in admin.get_list("Money Account", fields=["name", "kind", "on_budget", "plaid_account_id"])}
	assert accounts[f"card-{plaid.tag}"]["kind"] == "Credit Card" and accounts[f"chk-{plaid.tag}"]["on_budget"] == 1


def test_a_card_payment_pairs_with_its_checking_withdrawal(admin, plaid, linked):
	lines = money_lines(admin, plaid)
	out, into = lines[plaid.pay_out["transaction_id"]], lines[plaid.pay_in["transaction_id"]]
	assert out["transfer_pair"] == into["name"] and into["transfer_pair"] == out["name"]
	assert out["suggested_category"] == into["suggested_category"] == "Credit Card Payment"
	assert admin.call("agent_tools.money.api.accept", names=[out["name"], into["name"]]) == 2


def test_a_receipt_splits_across_categories(admin, plaid, linked):
	t = money_lines(admin, plaid)[plaid.target["transaction_id"]]
	admin.call("agent_tools.money.api.split", name=t["name"], splits=[
		{"category": "Groceries", "amount": -55.00}, {"category": "Household Supplies", "amount": -30.20, "note": "toilet paper"}])
	with pytest.raises(Exception):
		admin.call("agent_tools.money.api.split", name=t["name"], splits=[
			{"category": "Groceries", "amount": -55.00}, {"category": "Household Supplies", "amount": -30.00}])
	o = admin.call("agent_tools.money.api.overview", "GET", month="2026-11")
	spent = {r["category"]: r["amount"] for r in o["spending"]}
	assert spent["Household Supplies"] <= -30.20 and spent["Groceries"] <= -55.00
	assert "Credit Card Payment" not in [r["category"] for r in o["spending"] if r["kind"] != "Transfer"]


def test_suggestions_learn_from_your_choices(admin, plaid, linked):
	g = money_lines(admin, plaid)[plaid.grocer["transaction_id"]]
	admin.call("agent_tools.money.api.categorize", names=[g["name"]], category="Household Supplies")  # the grocer, for supplies
	again = add(plaid, "card", 18.40, "2026-11-20", GROCER, "FOOD_AND_DRINK_GROCERIES")
	sync(admin, linked)
	t = money_lines(admin, plaid)[again["transaction_id"]]
	assert t["suggested_category"] == "Household Supplies" and "You chose it 1 of 1" in t["suggestion"]
	assert t["name"] in {r["name"] for r in admin.call("agent_tools.money.api.inbox", "GET")}


def test_a_pending_line_shows_until_it_settles_and_counts_only_then(admin, plaid, linked):
	held = add(plaid, "card", 46.76, "2026-11-25", f"HY-VEE {plaid.tag}")
	held["pending"] = True
	sync(admin, linked)
	assert held["transaction_id"] not in money_lines(admin, plaid)  # not a line to review or count
	o = admin.call("agent_tools.money.api.overview", "GET", month="2026-11")
	shown = {p["name"]: p for p in o["pending"]}
	assert shown[held["transaction_id"]]["amount"] == -46.76
	plaid.events.append(("modified", {**held, "amount": 48.01}))  # the tip went on
	sync(admin, linked)
	assert admin.get_doc("Money Pending", held["transaction_id"])["amount"] == -48.01
	posted = add(plaid, "card", 48.01, "2026-11-26", f"HY-VEE {plaid.tag}")
	posted["pending_transaction_id"] = held["transaction_id"]
	plaid.events.append(("removed", held))
	sync(admin, linked)
	assert held["transaction_id"] not in {p["name"] for p in admin.call("agent_tools.money.api.overview", "GET")["pending"]}
	assert money_lines(admin, plaid)[posted["transaction_id"]]["amount"] == -48.01
	dropped = add(plaid, "card", 1.00, "2026-11-27", f"GAS PUMP HOLD {plaid.tag}")
	dropped["pending"] = True
	plaid.events.append(("removed", dropped))  # an authorization the merchant let go
	sync(admin, linked)
	assert not admin.get_list("Money Pending", filters={"name": dropped["transaction_id"]})


def test_the_agent_cannot_see_money(admin, linked, books):  # noqa: F811
	keys = admin.call("agent_tools.api.provision_agent", email="money-probe@eat.localhost", full_name="Money Probe",
					  company=books["company"])
	from eat.erp.client import ERPClient, ERPError

	agent = ERPClient(url=admin.url, api_key=keys["api_key"], api_secret=keys["api_secret"])
	for call in (lambda: agent.get_list("Money Transaction"), lambda: agent.call("agent_tools.money.api.overview", "GET")):
		with pytest.raises(ERPError) as e:
			call()
		assert e.value.status_code == 403


# -- the business, and what the accountant sees ---------------------------------------------

@pytest.fixture(scope="module")
def accountant(admin):  # noqa: F811
	"""An accountant: Accounts Manager and Accounts User, no Personal Finance."""
	from eat.erp.client import ERPClient

	email = "accountant-probe@eat.localhost"
	if not admin.exists("User", {"name": email}):
		admin.insert({"doctype": "User", "email": email, "first_name": "Accountant", "send_welcome_email": 0,
					  "roles": [{"role": "Accounts Manager"}, {"role": "Accounts User"}]})
	secret = admin.call("frappe.core.doctype.user.user.generate_keys", user=email)["api_secret"]
	return ERPClient(url=admin.url, api_key=admin.get_doc("User", email)["api_key"], api_secret=secret)


@pytest.fixture(scope="module")
def with_business(admin, plaid, linked, books):  # noqa: F811
	"""The business pays the personal card and sends a draw; a paycheck lands in checking."""
	cents = random.randint(1, 99) / 100
	plaid.card_paid, plaid.draw = 333 + cents, 1200 + cents
	for amount, date in ((plaid.card_paid, "2026-11-10"), (plaid.draw, "2026-11-12")):
		admin.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": date, "bank_account": books["bank_account"],
					  "withdrawal": amount, "description": f"OWNER {word()}"})
	plaid.by_business = add(plaid, "card", -plaid.card_paid, "2026-11-11", "PAYMENT THANK YOU", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
	plaid.owner_draw = add(plaid, "chk", -plaid.draw, "2026-11-13", "BUSINESS CHECKING TRANSFER", "TRANSFER_IN_ACCOUNT_TRANSFER")
	plaid.paycheck = add(plaid, "chk", -2350.00, "2026-11-14", "ACME PAYROLL", "INCOME_WAGES")
	sync(admin, linked)
	lines = money_lines(admin, plaid)
	for key in ("by_business", "owner_draw", "paycheck"):
		t = lines[getattr(plaid, key)["transaction_id"]]
		assert admin.call("agent_tools.money.api.accept", names=[t["name"]]) == 1, (key, t)
	return lines


def test_money_from_the_business_is_linked_to_its_business_line(admin, plaid, with_business, books):  # noqa: F811
	lines = money_lines(admin, plaid)
	for key, amount in (("by_business", plaid.card_paid), ("owner_draw", plaid.draw)):
		t = admin.get_doc("Money Transaction", lines[getattr(plaid, key)["transaction_id"]]["name"])
		assert t["category"] == "Paid by Business" and t["business_line"], key
		b = admin.get_doc("Bank Transaction", t["business_line"])
		assert (b["bank_account"], b["withdrawal"]) == (books["bank_account"], amount)
	assert admin.get_doc("Money Transaction", lines[plaid.paycheck["transaction_id"]]["name"])["category"] == "Paycheck"


def test_the_accountant_sees_income_and_business_lines_and_nothing_else(admin, plaid, with_business, accountant):
	from eat.erp.client import ERPError

	got = accountant.call("frappe.desk.query_report.run", "GET", report_name="Owner Activity",
						  filters='{"from_date": "2026-11-01", "to_date": "2026-11-30"}')
	rows = [r for r in got["result"] if isinstance(r, dict) and r.get("date")]
	mine = {(r["category"], round(r["amount"], 2)) for r in rows}
	assert {("Paycheck", 2350.0), ("Paid by Business", plaid.card_paid), ("Paid by Business", plaid.draw)} <= mine
	assert not {r["category"] for r in rows} & {"Groceries", "Household Supplies", "Credit Card Payment", "Shopping"}
	assert set(rows[0]) <= {"date", "kind", "category", "payee", "account", "amount", "business_line", "business_account"}
	for call in (lambda: accountant.get_list("Money Transaction"), lambda: accountant.get_list("Money Account"),
				 lambda: accountant.call("agent_tools.money.api.overview", "GET"),
				 lambda: accountant.call("frappe.desk.query_report.run", "GET", report_name="Upcoming Payments"),
				 lambda: accountant.call("frappe.desk.query_report.run", "GET", report_name="Holdings"),
				 lambda: accountant.call("frappe.desk.desk_page.getpage", "GET", name="money")):
		with pytest.raises(ERPError) as e:
			call()
		assert e.value.status_code == 403
	apps = [a["title"] for a in accountant.call("frappe.apps.get_apps", "GET")]
	assert "Money" not in apps and "Business" in apps
	business = accountant.call("agent_tools.business.overview", "GET")
	assert business["company"] and not business["is_owner"] and "this_year" in business


# -- System Manager without Personal Finance ---------------------------------------------------

@pytest.fixture(scope="module")
def system_manager(admin):  # noqa: F811
	"""An accountant given System Manager: System Manager, Accounts Manager and Accounts User, no Personal Finance."""
	from eat.erp.client import ERPClient

	email = "sysmgr-probe@eat.localhost"
	if not admin.exists("User", {"name": email}):
		admin.insert({"doctype": "User", "email": email, "first_name": "System Manager", "send_welcome_email": 0,
					  "roles": [{"role": "System Manager"}, {"role": "Accounts Manager"}, {"role": "Accounts User"}]})
	secret = admin.call("frappe.core.doctype.user.user.generate_keys", user=email)["api_secret"]
	return ERPClient(url=admin.url, api_key=admin.get_doc("User", email)["api_key"], api_secret=secret)


def test_system_manager_alone_never_reaches_a_bank_connection(admin, plaid, linked, system_manager):
	from eat.erp.client import ERPError

	sm = system_manager
	dates = {"start_date": "2026-01-01", "end_date": "2026-11-30"}
	for call in (lambda: sm.get_list("Bank Connection"), lambda: sm.get_doc("Bank Connection", linked),
				 lambda: sm.call("frappe.client.get_password", doctype="Bank Connection", name=linked, fieldname="access_token"),
				 lambda: sm.call("agent_tools.plaid.suggest_ledgers", connection=linked),
				 lambda: sm.call("agent_tools.plaid.investment_activity", connection=linked, **dates),
				 lambda: sm.call("agent_tools.plaid.sync_now", connection=linked),
				 lambda: sm.call("agent_tools.plaid.refresh_balances", connection=linked),
				 lambda: sm.call("agent_tools.plaid.link_token")):
		with pytest.raises(ERPError) as e:
			call()
		assert e.value.status_code == 403
	# The owner still reads the token, and the Plaid reads that cost money or time take POST only.
	assert admin.call("frappe.client.get_password", doctype="Bank Connection", name=linked, fieldname="access_token") == f"access-{plaid.tag}"
	for method in ("agent_tools.plaid.investment_activity", "agent_tools.plaid.suggest_ledgers"):
		with pytest.raises(ERPError):
			admin.call(method, "GET", connection=linked, **dates)


def test_moving_a_business_account_to_money_leaves_no_line_in_the_books(admin, plaid, linked, books):  # noqa: F811
	import time

	plaid.accounts.append(plaid.account("biz2", "Office Card", "5555"))
	t = add(plaid, "biz2", 19.95, "2026-11-03", f"OFFICE {word()}")
	sync(admin, linked)
	assign(admin, linked, biz2={"company": books["company"], "import_from": "2026-11-01"})
	admin.call("agent_tools.plaid.create_ledgers", connection=linked)
	sync(admin, linked)
	got = admin.get_list("Bank Transaction", filters={"transaction_id": t["transaction_id"]}, fields=["name", "docstatus"])
	assert [g["docstatus"] for g in got] == [1]
	row = next(r for r in admin.get_doc("Bank Connection", linked)["accounts"] if r["plaid_account_id"].startswith("biz2-"))
	before = admin.get_doc("Bank Connection", linked)["last_synced"]
	assert admin.call("agent_tools.plaid.move_account", connection=linked, row=row["name"], money=1) == {"cancelled": 1, "money": 1}
	synced(admin, linked, before)
	deadline = time.time() + 60
	while admin.get_list("Bank Transaction", filters={"transaction_id": t["transaction_id"]}) and time.time() < deadline:
		time.sleep(1)
	assert not admin.get_list("Bank Transaction", filters={"transaction_id": t["transaction_id"]})  # cancelled and deleted
	assert not admin.get_list("Deleted Document", filters={"deleted_doctype": "Bank Transaction", "deleted_name": got[0]["name"]})
	assert t["transaction_id"] in money_lines(admin, plaid, "biz2")


# -- the Money app's figures, bills and gates --------------------------------------------------

def test_income_counts_pay_and_lists_its_lines_but_never_the_business(admin, plaid, with_business):
	lines = money_lines(admin, plaid)
	paycheck, draw = (lines[getattr(plaid, k)["transaction_id"]]["name"] for k in ("paycheck", "owner_draw"))
	income = admin.call("agent_tools.money.api.transactions", "GET", month="2026-11", bucket="income", with_total=1)
	business = admin.call("agent_tools.money.api.transactions", "GET", month="2026-11", bucket="business", with_total=1)
	assert paycheck in {r["name"] for r in income["rows"]} and draw not in {r["name"] for r in income["rows"]}
	assert draw in {r["name"] for r in business["rows"]}
	o = admin.call("agent_tools.money.api.overview", "GET", month="2026-11")
	assert o["income"] == income["total"] and o["business_in"] >= plaid.draw
	spending = admin.call("agent_tools.money.api.transactions", "GET", month="2026-11", bucket="spending", with_total=1)
	assert round(-spending["total"], 2) == o["spent"]  # the figure and the lines behind it agree
	assert not {"Credit Card Payment", "Paycheck", "Paid by Business"} & {r["category"] for r in spending["rows"]}
	split = admin.call("agent_tools.money.api.transactions", "GET", month="2026-11", category="Household Supplies", search="Target")
	assert any(r["part"] == -30.20 and r["amount"] == -85.20 for r in split)  # a split line counts only its part


def test_a_mortgage_bill_is_what_leaves_checking_escrow_included(admin, plaid, linked):
	from datetime import date, timedelta

	from integration.test_plaid_live import refreshed

	today = date.today()
	plaid.accounts.append(plaid.account("home", "Mortgage", "7777", "loan", "mortgage", 250000.00))
	plaid.liabilities = {"mortgage": [{"account_id": f"home-{plaid.tag}", "next_monthly_payment": 1210.37, "last_payment_amount": 1210.37,
									   "next_payment_due_date": str(today + timedelta(days=5)), "interest_rate": {"percentage": 3.0}}]}
	lender = f"BANK {plaid.tag.upper()} MORTGAGE"  # the bank holding the loan, as the payee
	for days in (26, 56, 86):
		add(plaid, "chk", 1987.65, str(today - timedelta(days=days)), lender, "LOAN_PAYMENTS_MORTGAGE_PAYMENT")
	sync(admin, linked)
	assign(admin, linked, home={"money": 1})
	refreshed(admin, linked)
	bills = admin.call("agent_tools.money.api.bills", "GET", days=30)["bills"]
	home = next(b for b in bills if plaid.tag in b["name"] and "Mortgage" in b["name"])
	assert home["amount"] == 1987.65 and home["source"].startswith("Your monthly payments") and "1,210.37" in home["note"]
	assert lender.title() not in {b["name"] for b in bills}  # the loan's payments are its bill, not a second one
	report = admin.call("frappe.desk.query_report.run", "GET", report_name="Upcoming Payments", filters='{"company": "Personal"}')
	assert any(r.get("minimum_payment") == 1987.65 for r in report["result"] if isinstance(r, dict) and plaid.tag in (r.get("account") or ""))


def test_investment_accounts_show_with_their_balance_and_positions(admin, plaid, linked, books):  # noqa: F811
	from integration.test_plaid_live import refreshed

	plaid.accounts += [plaid.account("ira", "SEP-IRA", "5151", "investment", "sep ira", 1003.10),
					   plaid.account("brk", "Individual", "5252", "investment", "brokerage", 38.76)]
	plaid.holdings = {"holdings": [{"account_id": f"ira-{plaid.tag}", "security_id": "s1", "quantity": 4, "institution_price": 250.00,
									"institution_value": 1000.00, "cost_basis": 800.00}],
					  "securities": [{"security_id": "s1", "name": "Total Market Index", "ticker_symbol": "VTI", "type": "etf"}]}
	sync(admin, linked)
	assign(admin, linked, ira={"money": 1}, brk={"money": 1})
	refreshed(admin, linked)
	# Personal: no company, even though Frappe fills an empty company with the default one on insert.
	assert [h["company"] for h in admin.get_list("Bank Holding", filters={"connection": linked}, fields=["company"])] == [None]
	got = admin.call("agent_tools.money.api.holdings", "GET")
	mine = {a["mask"]: a for a in got["accounts"] if a["connection"] == linked}
	assert (mine["5151"]["balance"], mine["5151"]["held"], mine["5151"]["other"], mine["5151"]["gain"]) == (1003.10, 1000.00, 3.10, 200.00)
	assert [h["ticker"] for h in mine["5151"]["holdings"]] == ["VTI"]
	assert (mine["5252"]["balance"], mine["5252"]["holdings"], mine["5252"]["institution"]) == (38.76, [], mine["5151"]["institution"])
	assert got["total"] == pytest.approx(admin.call("agent_tools.money.api.overview", "GET")["investments"])  # the dashboard's figure
	# The Holdings report splits Personal from Business by the account, not by the holding's company:
	# a personal holding that carries a company (as Frappe's default once filled in) stays Personal.
	[held] = admin.get_list("Bank Holding", filters={"connection": linked}, fields=["name"])
	admin.update("Bank Holding", held["name"], {"company": books["company"]})
	assert admin.get_doc("Bank Holding", held["name"])["company"] == books["company"]  # the old filter would call it Business
	assert [h["ticker"] for a in admin.call("agent_tools.money.api.holdings", "GET")["accounts"]
			if a["connection"] == linked for h in a["holdings"]] == ["VTI"]  # the Money page ignores the company too
	ira = f"{mine['5151']['institution']} SEP-IRA"
	for company, expect in (("Personal", 1), ("Business", 0)):
		r = admin.call("frappe.desk.query_report.run", "GET", report_name="Holdings", filters='{"company": "%s"}' % company)
		assert sum(1 for x in r["result"] if isinstance(x, dict) and (x.get("account") or "").startswith(ira)) == expect, company


READS = ["overview", "accounts", "bills", "holdings", "trend", "budget", "transactions", "inbox", "waiting", "categories",
		 "money_accounts", "bank_logins"]
WRITES = [("save_category", {"category_name": "Probe"}), ("set_note", {"name": "x", "notes": "x"}),
		  ("categorize", {"names": ["x"], "category": "Groceries"}), ("unreview", {"name": "x"}),
		  ("assign_account", {"connection": "x", "row": "x", "to": "money"}),
		  ("set_budget", {"month": "2026-12", "amounts": {"Groceries": 1}})]


def test_the_money_app_is_for_the_owner_alone(admin, accountant, system_manager):  # noqa: F811
	from eat.erp.client import ERPError

	for who in (accountant, system_manager):
		for method in READS:
			with pytest.raises(ERPError) as e:
				who.call(f"agent_tools.money.api.{method}", "GET")
			assert e.value.status_code == 403, method
		for method, args in WRITES:
			with pytest.raises(ERPError) as e:
				who.call(f"agent_tools.money.api.{method}", **args)
			assert e.value.status_code == 403, method
	for method in READS:  # reads are GET only
		with pytest.raises(ERPError):
			admin.call(f"agent_tools.money.api.{method}")
	got = admin.call("agent_tools.money.api.accounts", "GET")
	assert {g["kind"] for g in got["groups"]} <= {"Cash", "Credit Card", "Loan", "Investment"}
	assert len(admin.call("agent_tools.money.api.trend", "GET", months=3, month="2026-11")) == 3


def test_the_owner_assigns_a_new_account_from_money(admin, plaid, linked):
	from eat.erp.client import ERPError

	plaid.accounts.append(plaid.account("sav", "Savings", "8888", "depository", "savings", 1200.00))
	t = add(plaid, "sav", -15.00, "2026-11-15", "INTEREST PAID", "INCOME_INTEREST_EARNED")
	sync(admin, linked)
	logins = admin.call("agent_tools.money.api.bank_logins", "GET")
	login = next(c for c in logins["logins"] if c["name"] == linked)
	row = next(a for a in login["accounts"] if a["account_name"].startswith("Savings"))
	assert row["status"] == "Unassigned" and row["choice"] is None and logins["companies"]
	before = admin.get_doc("Bank Connection", linked)["last_synced"]
	assert admin.call("agent_tools.money.api.assign_account", connection=linked, row=row["name"], to="money") == {"status": "Money"}
	synced(admin, linked, before)
	assert t["transaction_id"] in money_lines(admin, plaid, "sav")  # its history came into Money
	with pytest.raises(ERPError) as e:  # out of Money is on the bank connection (Advanced): its lines stay in Money
		admin.call("agent_tools.money.api.assign_account", connection=linked, row=row["name"], to="ignore")
	assert "Advanced" in str(e.value)


def test_a_budget_holds_from_its_month_and_counts_what_the_month_spent(admin, plaid, linked):
	"""A month far from the other tests' lines: a budget set in it, the next month inheriting it, and
	its spent the same figure as the month's spending by category."""
	from eat.erp.client import ERPError

	year = random.randint(2040, 2099)  # a month of its own each run: budgets and lines stay on the site
	month, after = f"{year}-03", f"{year}-04"
	add(plaid, "card", 61.50, f"{month}-04", GROCER, "FOOD_AND_DRINK_GROCERIES")
	add(plaid, "card", 30.00, f"{month}-09", f"DINER {plaid.tag}", "FOOD_AND_DRINK_RESTAURANT")
	sync(admin, linked)
	got = money_lines(admin, plaid)
	admin.call("agent_tools.money.api.categorize", names=[r["name"] for r in got.values() if r["payee"] == GROCER.title()
															and not r["reviewed"]], category="Groceries")
	diner = [r["name"] for r in got.values() if r["payee"].startswith("Diner") and not r["reviewed"]]
	admin.call("agent_tools.money.api.categorize", names=diner, category="Restaurants")
	b = admin.call("agent_tools.money.api.set_budget", month=month, amounts={"Groceries": 50, "Restaurants": 40})
	rows = {r["category"]: r for r in b["rows"]}
	assert (rows["Groceries"]["spent"], rows["Groceries"]["status"]) == (61.50, "over")
	assert rows["Restaurants"]["left"] == 10.00 and rows["Restaurants"]["status"] != "over"  # a future month: none of it gone yet
	o = admin.call("agent_tools.money.api.overview", "GET", month=month)
	assert o["budget"]["spent"] == round(o["spent"] + o["refunds"], 2) == 91.50  # the month's spending, before refunds
	assert o["budget"]["budgeted"] >= 90
	nxt = admin.call("agent_tools.money.api.budget", "GET", month=after)
	held = {r["category"]: r for r in nxt["rows"]}
	assert (held["Groceries"]["budget"], held["Groceries"]["since"], held["Groceries"]["spent"]) == (50, month, 0)
	assert nxt["history_months"][-1] == month and held["Groceries"]["history"][-1] == 61.50
	add(plaid, "card", 12.00, f"{after}-02", GROCER, "FOOD_AND_DRINK_GROCERIES")
	sync(admin, linked)
	admin.call("agent_tools.money.api.categorize", names=[r["name"] for r in money_lines(admin, plaid).values()
														   if r["payee"] == GROCER.title() and not r["reviewed"]], category="Groceries")

	def april():
		return {r["category"]: r for r in admin.call("agent_tools.money.api.budget", "GET", month=after)["rows"]}["Groceries"]

	admin.call("agent_tools.money.api.set_budget", month=after, amounts={"Groceries": 0})  # $0 from April: nothing allowed
	assert (april()["budget"], april()["status"], april()["left"]) == (0, "over", -12.00)
	admin.call("agent_tools.money.api.set_budget", month=after, amounts={"Groceries": None})  # no budget from April: March's stops
	assert (april()["budget"], april()["status"], april()["since"]) == (None, "unbudgeted", None)
	assert {r["category"]: r["budget"] for r in admin.call("agent_tools.money.api.budget", "GET", month=month)["rows"]}["Groceries"] == 50
	admin.call("agent_tools.money.api.set_budget", month=after, amounts={"Groceries": 45})
	assert (april()["budget"], april()["since"]) == (45, after)
	for bad in ({"Paycheck": 10}, {"Groceries": -5}, {"Groceries": "lots"}):
		with pytest.raises(ERPError):
			admin.call("agent_tools.money.api.set_budget", month=month, amounts=bad)
	with pytest.raises(ERPError):
		admin.call("agent_tools.money.api.set_budget", month=f"{year}-3", amounts={"Groceries": 5})


# -- the owner's agent, and the accountant's ---------------------------------------------------

@pytest.fixture(scope="module")
def owner_agent(admin, books):  # noqa: F811
	"""The owner's own agent: Agent, Auditor and Owner Agent, nothing else."""
	from eat.erp.client import ERPClient

	keys = admin.call("agent_tools.api.provision_agent", email="owner-agent-probe@eat.localhost", full_name="Owner Agent Probe",
					  company=books["company"], owner=1)
	assert set(keys["roles"]) == {"Agent", "Auditor", "Owner Agent"}
	agent = ERPClient(url=admin.url, api_key=keys["api_key"], api_secret=keys["api_secret"])
	agent.http.headers["X-Agent-Tool"] = "owner-agent-probe"
	return agent


def test_the_owners_agent_works_money_as_the_owner_would(admin, plaid, linked, owner_agent):  # noqa: F811
	from eat.erp.client import ERPError

	for method in [m for m in READS if m != "bank_logins"]:
		owner_agent.call(f"agent_tools.money.api.{method}", "GET")
	lunch = add(plaid, "card", 23.75, "2026-11-13", f"ATL CONCOURSE GRILL {word()}", "FOOD_AND_DRINK_RESTAURANT")
	sync(admin, linked)
	found = owner_agent.call("agent_tools.money.api.transactions", "GET", start="2026-11-13", end="2026-11-13",
							 search="CONCOURSE", with_total=1)
	line = next(r for r in found["rows"] if r["amount"] == -23.75)
	assert owner_agent.call("agent_tools.money.api.categorize", names=[line["name"]], category="Restaurants") == 1
	owner_agent.call("agent_tools.money.api.set_note", name=line["name"], notes="Delay: dinner at ATL")
	got = admin.get_doc("Money Transaction", line["name"])
	assert (got["category"], got["reviewed"], got["notes"]) == ("Restaurants", 1, "Delay: dinner at ATL")
	budget = owner_agent.call("agent_tools.money.api.set_budget", month="2027-01", amounts={"Restaurants": 321})
	assert budget
	side = owner_agent.call("agent_tools.money.api.save_category", category_name=f"Side Gig {word()}", category_group="Income",
							kind="Income")
	assert not admin.get_doc("Money Category", side)["share_with_accountant"]  # the agent can't widen what the accountant sees
	# Bank logins, what the accountant sees, and the lines themselves stay the owner's: the agent edits only
	# through the Money methods, never by writing the documents.
	for call in (lambda: owner_agent.call("agent_tools.money.api.bank_logins", "GET"),
				 lambda: owner_agent.call("agent_tools.money.api.assign_account", connection=linked, row="x", to="ignore"),
				 lambda: owner_agent.call("agent_tools.money.api.save_category", category_name="Restaurants", name="Restaurants",
										  share_with_accountant=1),
				 lambda: owner_agent.update("Money Category", "Restaurants", {"share_with_accountant": 1}),
				 lambda: owner_agent.update("Money Transaction", line["name"], {"amount": -1.00}),
				 lambda: owner_agent.insert({"doctype": "Money Budget", "month": "2027-02", "category": "Groceries", "amount": 5}),
				 lambda: owner_agent.get_list("Bank Connection")):
		with pytest.raises(ERPError) as e:
			call()
		assert e.value.status_code == 403
	assert not admin.get_doc("Money Category", "Restaurants")["share_with_accountant"]
	assert admin.get_doc("Money Transaction", line["name"])["amount"] == -23.75
	logged = admin.get_list("Agent Action Log", filters={"user": "owner-agent-probe@eat.localhost"}, fields=["name"], limit=1)
	assert logged, "every call the owner's agent makes is logged"


def test_the_accountants_agent_reads_owner_activity_and_nothing_else_of_money(admin, plaid, linked, with_business, books):  # noqa: F811
	from eat.erp.client import ERPClient, ERPError

	gift = add(plaid, "chk", 150.00, "2026-11-20", f"RED CROSS {word()}", "GOVERNMENT_AND_NON_PROFIT_DONATIONS")
	dinner = add(plaid, "card", 61.40, "2026-11-20", f"STEAKHOUSE {word()}", "FOOD_AND_DRINK_RESTAURANT")
	sync(admin, linked)
	lines = money_lines(admin, plaid)
	admin.call("agent_tools.money.api.categorize", names=[lines[gift["transaction_id"]]["name"]], category="Charity")
	admin.call("agent_tools.money.api.categorize", names=[lines[dinner["transaction_id"]]["name"]], category="Restaurants")
	keys = admin.call("agent_tools.api.provision_agent", email="money-probe@eat.localhost", full_name="Money Probe",
					  company=books["company"])
	agent = ERPClient(url=admin.url, api_key=keys["api_key"], api_secret=keys["api_secret"])
	got = agent.call("agent_tools.tools.owner_activity", "GET", from_date="2026-11-01", to_date="2026-11-30")
	seen = {(r["kind"], r["category"], round(r["amount"], 2)) for r in got["lines"]}
	assert ("Tax Item", "Charity", -150.0) in seen
	assert ("Income", "Paycheck", 2350.0) in seen and ("Owner and Business", "Paid by Business", plaid.card_paid) in seen
	assert not {c for _k, c, _a in seen} & {"Restaurants", "Groceries", "Household Supplies", "Credit Card Payment"}
	assert got["summary"]["Tax Items Paid"] >= 150.0
	tax = agent.call("agent_tools.tools.owner_activity", "GET", from_date="2026-11-01", to_date="2026-11-30", show="Tax")
	assert {r["kind"] for r in tax["lines"]} == {"Tax Item"}
	for method in READS:
		with pytest.raises(ERPError) as e:
			agent.call(f"agent_tools.money.api.{method}", "GET")
		assert e.value.status_code == 403, method


def test_the_owners_agent_money_calls_are_in_the_log_for_the_owner_alone(admin, owner_agent, system_manager, books):  # noqa: F811
	from eat.erp.client import ERPClient

	owner_agent.call("agent_tools.money.api.transactions", "GET", search=f"PRIVATE {word()}")
	owner_agent.call("agent_tools.api.whoami", "GET")  # the books: not personal
	who = "owner-agent-probe@eat.localhost"
	mine = admin.get_list("Agent Action Log", filters={"user": who}, fields=["path", "personal", "args"])
	assert any(r["personal"] and "money.api.transactions" in r["path"] for r in mine)
	assert any(not r["personal"] and r["path"].endswith("agent_tools.api.whoami") for r in mine)
	keys = admin.call("agent_tools.api.provision_agent", email="money-probe@eat.localhost", full_name="Money Probe",
					  company=books["company"])
	theirs = ERPClient(url=admin.url, api_key=keys["api_key"], api_secret=keys["api_secret"])
	for reader in (theirs, system_manager):  # the accountant's agent (Auditor), and a System Manager who isn't the owner
		rows = reader.get_list("Agent Action Log", filters={"user": who}, fields=["name", "personal", "args"])
		assert rows and not any(r["personal"] for r in rows)  # the books calls, never the personal ones
		assert not any("PRIVATE" in (r["args"] or "") for r in rows)
	personal = next(r for r in admin.get_list("Agent Action Log", filters={"user": who, "personal": 1}, fields=["name"]))
	from eat.erp.client import ERPError
	with pytest.raises(ERPError) as e:
		theirs.get_doc("Agent Action Log", personal["name"])
	assert e.value.status_code == 403
	mine = owner_agent.get_list("Agent Action Log", filters={"user": who, "personal": 1}, fields=["name"])  # its own
	assert mine and owner_agent.get_doc("Agent Action Log", mine[0]["name"])["personal"] == 1
	books = next(r for r in system_manager.get_list("Agent Action Log", filters={"user": who, "personal": 0}, fields=["name"]))
	for reader in (theirs, system_manager):  # a books row opens for whoever reads the log
		assert reader.get_doc("Agent Action Log", books["name"])["personal"] == 0
	assert admin.get_doc("Agent Action Log", personal["name"])["personal"] == 1


def test_the_owners_unshared_new_category_stays_unshared(admin):  # noqa: F811
	name = admin.call("agent_tools.money.api.save_category", category_name=f"Gig Income {word()}", category_group="Income",
					  kind="Income", share_with_accountant=0)
	assert not admin.get_doc("Money Category", name)["share_with_accountant"]
	shared = admin.call("agent_tools.money.api.save_category", category_name=f"Royalties {word()}", category_group="Income",
						kind="Income")
	assert admin.get_doc("Money Category", shared)["share_with_accountant"]  # left out: the usual rule


def test_only_the_owner_hands_out_an_owner_agent(admin, system_manager, books):  # noqa: F811
	from eat.erp.client import ERPError

	with pytest.raises(ERPError) as e:
		system_manager.call("agent_tools.api.provision_agent", email="sneaky-agent@eat.localhost", company=books["company"], owner=1)
	assert e.value.status_code == 403
