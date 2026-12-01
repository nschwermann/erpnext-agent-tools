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
	assert feeds.route({"date": "2024-12-01", "amount": 5, "pending": True}, row)[0] == feeds.SKIP
	assert feeds.route({"date": "2026-10-30", "amount": -300.00}, {**row, "account_type": "loan"}) == (feeds.SKIP, "tracked by balance")


# -- the business and the accountant -------------------------------------------------------

def test_money_between_owner_and_business_is_recognized_by_its_side():
	assert ml.business_side(5000.00, "Credit Card", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT") == ("withdrawal", "Paid by Business")
	assert ml.business_side(3150, "Cash", "TRANSFER_IN_ACCOUNT_TRANSFER") == ("withdrawal", "Paid by Business")  # an owner draw
	assert ml.business_side(-1650, "Cash", "TRANSFER_OUT_ACCOUNT_TRANSFER") == ("deposit", "Put into Business")
	assert ml.business_side(-85.20, "Credit Card", "GENERAL_MERCHANDISE_SUPERSTORES") is None  # a purchase: the person decides
	assert ml.business_side(2350, "Cash", "INCOME_WAGES") is None  # a paycheck is not the business
	assert ml.business_side(-187.4, "Credit Card", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT") is None


def test_the_accountant_sees_income_and_business_lines_never_spending():
	kinds = {c[1]: c[2] for c in ml.STARTER}
	shared = {name for name, kind in kinds.items() if ml.shared_by_default(name, kind)}
	assert {"Paycheck", "Interest", "Other Income", "Paid by Business", "Put into Business", "Business Expense"} <= shared
	assert "Refunds" not in shared  # a store refund isn't income for the tax return
	assert not shared & {n for n, k in kinds.items() if k in (ml.SPENDING, ml.BILL, ml.FUND)}
	assert set(ml.BUSINESS) <= set(kinds)
