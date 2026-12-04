"""Personal money rules (frappe_app/agent_tools/agent_tools/money/logic.py), no bench needed."""

import pytest

from agent_tools import feeds
from agent_tools.money import logic as ml

MAPPING = {c[1]: c[3] for c in ml.STARTER}


def test_plaid_lines_take_the_persons_sign():
	spend = ml.line({"transaction_id": "t1", "date": "2026-11-01", "amount": 85.20, "name": "TARGET 00012",
					 "merchant_name": "Target", "personal_finance_category": {"primary": "GENERAL_MERCHANDISE",
																			  "detailed": "GENERAL_MERCHANDISE_SUPERSTORES"}})
	assert (spend["amount"], spend["payee"], spend["plaid_category"]) == (-85.20, "Target", "GENERAL_MERCHANDISE_SUPERSTORES")
	assert ml.line({"transaction_id": "t2", "date": "2026-11-02", "amount": -2350, "name": "PAYROLL"})["amount"] == 2350


def test_plaid_text_in_money_loses_its_html():
	t = ml.line({"transaction_id": "t3", "date": "2026-11-03", "amount": 5, "name": "VENMO <i>x</i>",
				 "merchant_name": "<svg onload=alert(1)>Venmo"})
	assert (t["payee"], t["description"]) == ("Venmo", "VENMO x")


def test_the_most_specific_plaid_prefix_wins():
	assert ml.plaid_match("FOOD_AND_DRINK_GROCERIES", MAPPING) == "Groceries"
	assert ml.plaid_match("MEDICAL_PHARMACIES_AND_SUPPLEMENTS", MAPPING) == "Pharmacy"  # not Medical
	assert ml.plaid_match("MEDICAL_DENTAL_CARE", MAPPING) == "Medical"
	assert ml.plaid_match("GENERAL_MERCHANDISE_SUPERSTORES", MAPPING) == "Shopping"
	assert ml.plaid_match(None, MAPPING) is None


def test_your_own_history_beats_plaid():
	got = ml.suggest({"Household Supplies": 4, "Groceries": 1}, "GENERAL_MERCHANDISE_SUPERSTORES", MAPPING)
	assert got == ("Household Supplies", "You chose it 4 of 5 times for this payee")


def test_the_same_payee_and_amount_beats_the_payee_alone():
	app = {"Fitness": 30, "Gifts": 24}  # neither is 60% of the payee's lines
	assert ml.suggest(app, "TRANSFER_OUT_TRANSFER_OUT_FROM_APPS", MAPPING, {"Fitness": 17}) == \
		("Fitness", "You chose it 17 of 17 times for this payee and amount")
	assert ml.suggest(app, "TRANSFER_OUT_TRANSFER_OUT_FROM_APPS", MAPPING, {})[0] == "Transfer"  # a new amount: Plaid
	assert ml.suggest({"Gifts": 9, "Fitness": 1}, None, MAPPING, {"Gifts": 1, "Fitness": 1}) == \
		("Gifts", "You chose it 9 of 10 times for this payee")  # amount history split: the payee's


def test_a_split_history_falls_back_to_plaid():
	assert ml.suggest({"Groceries": 1, "Household Supplies": 1}, "FOOD_AND_DRINK_GROCERIES", MAPPING)[0] == "Groceries"
	assert ml.suggest({}, "SOMETHING_NEW", MAPPING) is None


def test_a_card_payment_pairs_with_the_checking_withdrawal():
	payment = {"account": "Card 4444", "amount": 187.4, "date": "2026-10-14"}
	others = [{"account": "Checking 3333", "amount": -187.4, "date": "2026-10-13"},
			  {"account": "Checking 3333", "amount": -187.4, "date": "2026-11-15"},   # too far
			  {"account": "Card 4444", "amount": -187.4, "date": "2026-10-14"},      # same account
			  {"account": "Savings 8888", "amount": -187.4, "date": "2026-10-15", "transfer_pair": "x"}]  # taken
	assert ml.transfer_candidates(payment, others) == [others[0]]


@pytest.mark.parametrize("parts,problem", [
	([{"category": "Groceries", "amount": -55}, {"category": "Household Supplies", "amount": -30.2}], None),
	([{"category": "Groceries", "amount": -55}, {"category": "Household Supplies", "amount": -30}], "add up"),
	([{"category": "Groceries", "amount": -85.2}], "at least two"),
	([{"category": "Groceries", "amount": -95.2}, {"category": "Refunds", "amount": 10}], "same sign"),
	([{"category": "", "amount": -55}, {"category": "Household Supplies", "amount": -30.2}], "needs a category"),
])
def test_splits_add_up_to_the_whole(parts, problem):
	got = ml.check_splits(-85.20, parts)
	assert (got is None) if problem is None else (problem in got)


def test_payees_compare_loosely():
	assert ml.payee_key("AMAZON MKTPL*2K4") == ml.payee_key("Amazon Mktpl*9X1") == "amazon mktpl"


def test_money_accounts_route_lines_to_money_and_track_loans_by_balance():
	row = {"money": 1, "account_type": "depository"}
	assert feeds.account_status(row) == feeds.MONEY
	assert feeds.route({"date": "2024-12-01", "amount": 5, "pending": False}, row)[0] == feeds.IMPORT
	assert feeds.route({"date": "2024-12-01", "amount": 5, "pending": True}, row)[0] == feeds.PENDING  # shown, not counted
	assert feeds.route({"date": "2026-10-30", "amount": -300.00, "pending": True}, {**row, "account_type": "loan"})[0] == feeds.SKIP
	assert feeds.route({"date": "2026-10-30", "amount": -300.00}, {**row, "account_type": "loan"}) == (feeds.SKIP, "tracked by balance")


# -- the business and the accountant -------------------------------------------------------

def test_money_between_owner_and_business_is_recognized_by_its_side():
	assert ml.business_side(5000.00, "Credit Card", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT") == ("withdrawal", "Paid by Business")
	assert ml.business_side(3150, "Cash", "TRANSFER_IN_ACCOUNT_TRANSFER") == ("withdrawal", "Paid by Business")  # an owner draw
	assert ml.business_side(-1650, "Cash", "TRANSFER_OUT_ACCOUNT_TRANSFER") == ("deposit", "Put into Business")
	assert ml.business_side(-85.20, "Credit Card", "GENERAL_MERCHANDISE_SUPERSTORES") is None  # a purchase: the person decides
	assert ml.business_side(2350, "Cash", "INCOME_WAGES") is None  # a paycheck is not the business
	assert ml.business_side(-187.4, "Credit Card", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT") is None


def test_the_accountant_sees_income_tax_items_and_business_lines_never_other_spending():
	kinds = {c[1]: c[2] for c in ml.STARTER}
	shared = {name for name, kind in kinds.items() if ml.shared_by_default(name, kind)}
	assert {"Paycheck", "Interest", "Other Income", "Paid by Business", "Put into Business", "Business Expense"} <= shared
	assert "Refunds" not in shared  # a store refund isn't income for the tax return
	assert set(ml.TAX) <= set(kinds) and set(ml.TAX) <= shared  # what the return asks about
	spending = {n for n, k in kinds.items() if k in (ml.SPENDING, ml.BILL, ml.FUND)}
	assert shared & spending == set(ml.TAX)
	assert not {"Restaurants", "Groceries", "Clothing", "Vacation", "Alcohol & Bars"} & shared
	assert set(ml.BUSINESS) <= set(kinds)


# -- the month's figures ---------------------------------------------------------------------

def _row(category, amount):
	kinds = {c[1]: c[2] for c in ml.STARTER}
	return {"category": category, "kind": kinds[category], "amount": amount}


def test_income_is_pay_and_interest_never_refunds_transfers_or_the_business():
	month = [_row("Paycheck", 4200.00), _row("Interest", 3.12), _row("Refunds", 42.50), _row("Groceries", -612.40),
			 _row("Mortgage", -1987.65), _row("Restaurants", -88.00), _row("Credit Card Payment", -1500.00),
			 _row("Credit Card Payment", 1500.00), _row("Transfer", -250.00), _row("Paid by Business", 1200.00),
			 _row("Put into Business", -300.00), _row("Business Expense", -64.99)]
	got = ml.cash_flow(month)
	assert got["income"] == 4203.12
	assert got["spending"] == 2688.05 and got["refunds"] == 42.50 and got["spent"] == 2645.55  # less refunds
	assert (got["business_in"], got["business_out"]) == (1200.00, 364.99)
	assert got["net"] == round(4203.12 - 2645.55, 2)


def test_a_month_of_only_refunds_and_business_money_has_no_income():
	"""What a small "income" figure was before: refunds and money from the business counted as income."""
	got = ml.cash_flow([_row("Refunds", 92.77), _row("Paid by Business", 200.00)])
	assert got["income"] == 0 and got["spent"] == -92.77 and got["business_in"] == 200.00


def test_each_figure_lists_the_categories_behind_it():
	cats = [{"name": c[1], "kind": c[2]} for c in ml.STARTER]
	assert "Paycheck" in ml.in_bucket(cats, "income") and "Refunds" not in ml.in_bucket(cats, "income")
	assert not set(ml.BUSINESS) & set(ml.in_bucket(cats, "income"))
	spending = ml.in_bucket(cats, "spending")
	assert {"Groceries", "Mortgage", "Vacation", "Refunds"} <= set(spending)
	assert not {"Transfer", "Credit Card Payment", "Paycheck", "Put into Business"} & set(spending)
	assert set(ml.in_bucket(cats, "business")) == set(ml.BUSINESS)


# -- loans and bills ---------------------------------------------------------------------------

LENDER_PAYMENTS = [{"date": d, "amount": a, "payee": "Example Lender", "payee_key": "example lender", "category": "Mortgage",
		   "account": "Checking"}
		  for d, a in (("2026-11-09", -1987.65), ("2026-10-09", -1987.65), ("2026-09-09", -1987.65), ("2026-08-08", -1987.65),
					   ("2026-07-08", -2011.40), ("2026-06-09", -2011.40))]


def test_the_monthly_payment_is_the_newest_amount_paid_more_than_once():
	got = ml.recurring_payment(LENDER_PAYMENTS, "2026-11-30")
	assert (got["amount"], got["date"], got["account"]) == (1987.65, "2026-11-09", "Checking")
	extra = [{"date": "2026-11-20", "amount": -5000.00}] + LENDER_PAYMENTS  # a one-off extra principal payment
	assert ml.recurring_payment(extra, "2026-11-30")["amount"] == 1987.65
	assert ml.recurring_payment(LENDER_PAYMENTS[:1], "2026-11-30") is None  # once isn't every month
	assert ml.recurring_payment(LENDER_PAYMENTS, "2027-06-01") is None  # nothing in the last 100 days


def test_a_payment_to_the_lender_is_found_by_payee_or_category():
	assert ml.pays_lender({"amount": -1987.65, "payee": "EXAMPLE LENDER PMT"}, "Example Lender", None)
	assert ml.pays_lender({"amount": -1987.65, "payee": "ACH 1234", "category": "Mortgage"}, "Other Bank", "Mortgage")
	assert not ml.pays_lender({"amount": 1987.65, "payee": "Example Lender"}, "Example Lender", "Mortgage")  # money in
	assert not ml.pays_lender({"amount": -50.0, "payee": "Corner Grocer", "category": "Groceries"}, "Example Lender", "Mortgage")


def test_bills_paid_every_month_come_due_a_month_after_the_last():
	lines = [{"date": "2026-10-12", "amount": -61.20, "payee": "City Water", "category": "Utilities", "account": "Checking"},
			 {"date": "2026-11-12", "amount": -58.75, "payee": "City Water", "category": "Utilities", "account": "Checking"},
			 {"date": "2026-11-01", "amount": -15.99, "payee": "Streaming Co", "category": "Subscriptions"},
			 {"date": "2026-11-15", "amount": -15.99, "payee": "Streaming Co", "category": "Subscriptions"},  # one month only: not yet
			 {"date": "2026-11-20", "amount": -120.00, "payee": "Plumber", "category": "Utilities"}]
	got = ml.recurring_bills(lines, "2026-11-30")
	assert [(b["payee"], b["amount"], b["due"]) for b in got] == [("City Water", 58.75, "2026-12-12")]
	assert ml.next_month("2026-01-31") == "2026-02-28"


# -- investments ----------------------------------------------------------------------------------

IRA = {"plaid_account_id": "ira-1", "name": "SEP-IRA", "institution": "Example Brokerage", "mask": "1111", "subtype": "sep ira",
	   "balance": 1003.10, "as_of": "2026-12-01 13:03:21", "connection": "c1"}
BROKERAGE = {"plaid_account_id": "brk-1", "name": "Individual", "institution": "Other Broker", "mask": "2222", "subtype": "brokerage",
			 "balance": 38.76, "as_of": "2026-12-01 13:03:15", "connection": "c2"}


def holding(account, ticker, value, cost_basis, gain):
	return {"plaid_account_id": account, "security": f"{ticker} Fund", "ticker": ticker, "security_type": "etf",
			"quantity": 1.0, "price": value, "value": value, "cost_basis": cost_basis, "gain": gain, "as_of": "2026-11-30"}


def test_every_investment_account_shows_with_its_balance_even_without_positions():
	got = ml.investments([BROKERAGE, IRA], [])
	assert [(a["name"], a["balance"], a["holdings"], a["other"]) for a in got["accounts"]] == \
		[("SEP-IRA", 1003.10, [], None), ("Individual", 38.76, [], None)]
	assert (got["total"], got["held"], got["gain"], got["cost_basis"]) == (1041.86, 0, 0, 0)
	assert all("plaid_account_id" not in a for a in got["accounts"])  # the page doesn't need Plaid's ids
	assert got["accounts"][0]["institution"] == "Example Brokerage" and got["accounts"][0]["as_of"] == IRA["as_of"]


def test_positions_sit_under_their_own_account_by_plaid_id():
	held = [holding("ira-1", "VTI", 600.00, 500.00, 100.00), holding("ira-1", "BND", 400.00, 450.00, -50.00),
			holding("brk-1", "AAPL", 38.76, 30.00, 8.76), holding("elsewhere", "XYZ", 999.0, 1.0, 998.0)]
	got = ml.investments([IRA, BROKERAGE], held)
	ira, brk = got["accounts"]
	assert [h["ticker"] for h in ira["holdings"]] == ["VTI", "BND"] and [h["ticker"] for h in brk["holdings"]] == ["AAPL"]
	assert (ira["held"], ira["other"], ira["gain"], ira["cost_basis"]) == (1000.00, 3.10, 50.00, 950.00)  # 3.10 cash
	assert brk["other"] == 0
	assert got["total"] == 1041.86  # the banks' balances: the overview's figure, not the positions' sum
	assert round(ira["holdings"][0]["share"], 1) == round(600 / (1000 + 38.76 + 999) * 100, 1)


def test_a_position_with_no_cost_basis_has_no_gain():
	got = ml.investments([IRA], [holding("ira-1", "CASH", 1003.10, 0, 0)])
	[h] = got["accounts"][0]["holdings"]
	assert (h["cost_basis"], h["gain"]) == (None, None) and (got["gain"], got["cost_basis"]) == (0, 0)


# -- the budget ----------------------------------------------------------------------------------

CATEGORIES = [{"name": c[1], "category_group": c[0], "kind": c[2], "hidden": 0} for c in ml.STARTER]


def test_a_budget_holds_from_its_month_until_a_later_one_changes_it():
	rows = [{"month": "2026-12", "category": "Groceries", "amount": 650}, {"month": "2027-02", "category": "Groceries", "amount": 700},
			{"month": "2026-12", "category": "Restaurants", "amount": 200}, {"month": "2027-01", "category": "Restaurants", "amount": 0},
			{"month": "2026-12", "category": "Gas", "amount": 120}, {"month": "2027-01", "category": "Gas", "amount": 0, "no_budget": 1}]
	assert ml.budget_for(rows, "2026-11") == {}
	assert ml.budget_for(rows, "2027-01") == {"Groceries": {"amount": 650, "since": "2026-12"},
											   "Restaurants": {"amount": 0, "since": "2027-01"}}  # $0 from January: nothing allowed
	assert "Gas" not in ml.budget_for(rows, "2027-01")  # no budget from January: December's stops
	assert ml.budget_for(rows, "2027-06")["Groceries"] == {"amount": 700, "since": "2027-02"}
	assert ml.is_month("2026-12") and not ml.is_month("2026-13") and not ml.is_month("2026-12-01") and not ml.is_month(None)


def test_the_month_is_paced_by_the_day():
	assert ml.month_pace("2026-12", "2026-12-10") == (10, 31)
	assert ml.month_pace("2026-11", "2026-12-10") == (30, 30)  # a past month is all gone
	assert ml.month_pace("2027-01", "2026-12-10") == (0, 31)
	assert ml.month_pace("2028-02", "2028-02-29") == (29, 29)


@pytest.mark.parametrize("budget,spent,kind,pace,status", [
	(200, 250, ml.SPENDING, 0.5, "over"),
	(200, 200, ml.SPENDING, 1.0, "ok"),          # exactly on budget isn't over
	(200, 180, ml.SPENDING, 0.5, "ahead"),       # 90% spent, half the month gone
	(200, 120, ml.SPENDING, 0.5, "ok"),          # within the slack
	(1990, 1990, ml.BILL, 0.1, "ok"),            # a bill comes in one lump: never ahead of pace
	(0, 4.50, ml.SPENDING, 0.5, "over"),         # $0 is nothing allowed: the first purchase is over
	(0, 0, ml.SPENDING, 0.5, "ok"),              # held at $0
	(None, 40, ml.SPENDING, 0.5, "unbudgeted"),  # no budget isn't $0
	(None, 0, ml.FUND, 0.5, "none"),
])
def test_a_category_is_over_ahead_or_on_track(budget, spent, kind, pace, status):
	assert ml.budget_status(budget, spent, kind, pace) == status


def test_the_month_against_its_budget():
	month = [_row("Groceries", -412.30), _row("Restaurants", -260.00), _row("Mortgage", -1987.65), _row("Coffee", -18.50),
			 _row("Shopping", -12.00), _row("Paycheck", 4200.00), _row("Refunds", 25.00), _row("Credit Card Payment", -900.00),
			 _row("Put into Business", -300.00)]
	budgets = ml.budget_for([{"month": "2026-12", "category": c, "amount": a} for c, a in
							 (("Groceries", 700), ("Restaurants", 250), ("Mortgage", 1990), ("Gas", 120), ("Shopping", 0),
							  ("Entertainment", 0))], "2026-12")
	got = ml.budget_month(month, budgets, CATEGORIES, 10, 31)
	rows = {r["category"]: r for r in got["rows"]}
	assert set(rows) == {"Groceries", "Restaurants", "Mortgage", "Coffee", "Gas", "Shopping", "Entertainment"}  # no income, transfers or business
	assert (rows["Restaurants"]["status"], rows["Restaurants"]["left"]) == ("over", -10.00)
	assert (rows["Groceries"]["status"], rows["Groceries"]["expected"]) == ("ahead", round(700 * 10 / 31, 2))
	assert rows["Mortgage"]["status"] == "ok" and rows["Mortgage"]["expected"] is None
	assert (rows["Shopping"]["budget"], rows["Shopping"]["left"], rows["Shopping"]["status"]) == (0, -12.00, "over")  # locked at $0
	assert (rows["Entertainment"]["budget"], rows["Entertainment"]["status"]) == (0, "ok")  # held at $0, nothing spent
	assert (rows["Coffee"]["budget"], rows["Coffee"]["left"], rows["Coffee"]["status"]) == (None, None, "unbudgeted")
	assert (rows["Gas"]["spent"], rows["Gas"]["status"]) == (0, "ok")
	assert got["budgeted"] == 3060 and got["spent"] == ml.cash_flow(month)["spending"] == 2690.45  # the month's spending figure
	assert got["left"] == round(3060 - 2690.45, 2) and got["unbudgeted"] == 18.50
	assert (got["over"], got["held"], got["has_budget"]) == (2, 2, True)
	assert (got["day"], got["days"], got["expected"]) == (10, 31, round(3060 * 10 / 31, 2))
	every = ml.budget_month(month, budgets, CATEGORIES, 10, 31, every=True)["rows"]
	assert {"Pet Care", "Vacation", "Mortgage"} <= {r["category"] for r in every}  # the editor lists every spending category
	assert not {"Paycheck", "Refunds", "Transfer", "Paid by Business"} & {r["category"] for r in every}
	assert ml.budget_month(month, {}, CATEGORIES, 10, 31)["has_budget"] is False


def test_a_refund_in_its_own_category_brings_that_category_down():
	got = ml.budget_month([_row("Shopping", -120.00), _row("Shopping", 45.00)], {"Shopping": {"amount": 100, "since": "2026-12"}},
						  CATEGORIES, 31, 31)
	assert got["rows"][0]["spent"] == 75.00 and got["rows"][0]["status"] == "ok"


def test_a_suggested_budget_is_the_median_month_rounded_up():
	assert ml.suggest_budget([512.00, 640.10, 455.75, 380.20, 120.00, 0]) == 420  # median 417.98, up to $10
	assert ml.suggest_budget([14.99, 21.98, 9.99, 14.99, 19.50, 14.99]) == 15  # $5 under $100
	assert ml.suggest_budget([1987.65] * 4 + [2011.40] * 2) == 2000  # $50 above $1,000
	assert ml.suggest_budget([640.00, 0, 0, 0, 0, 0]) is None  # a one-off: no suggestion, never $0 (nothing allowed)
	assert ml.suggest_budget([]) is None and ml.round_up(0) == 0 and ml.round_up(100) == 100
