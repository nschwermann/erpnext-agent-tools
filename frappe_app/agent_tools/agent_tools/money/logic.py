"""Personal money: the rules, pure (no frappe), tested in tests/test_money.py. `api.py` stores them.

Personal finance here is not double-entry. Each bank line is a transaction with a category, or
split across several. Transfers between one's own accounts (paying a card from checking) are
paired and never count as spending. Balances come from what the banks report.

Amounts use the person's sign: money out is negative, money in is positive (Plaid's is the reverse).
"""

from __future__ import annotations

import re
from datetime import date

from agent_tools.feeds import plain_text

SPENDING, BILL, FUND, INCOME, TRANSFER = "Spending", "Bill", "Fund", "Income", "Transfer"

# Starter categories: (group, name, kind, Plaid personal finance categories it takes, by prefix).
# Everything is editable on the site; this only seeds an empty list.
STARTER = [
	("Income", "Interest", INCOME, ["INCOME_INTEREST_EARNED"]),
	("Income", "Refunds", INCOME, ["INCOME_OTHER_INCOME", "TRANSFER_IN_CASH_ADVANCES_AND_LOANS"]),
	("Income", "Paycheck", INCOME, ["INCOME_WAGES", "INCOME_SALARY"]),
	("Income", "Other Income", INCOME, ["INCOME"]),
	("Housing", "Mortgage", BILL, ["LOAN_PAYMENTS_MORTGAGE_PAYMENT", "RENT_AND_UTILITIES_RENT"]),
	("Housing", "Utilities", BILL, ["RENT_AND_UTILITIES_GAS_AND_ELECTRICITY", "RENT_AND_UTILITIES_WATER",
									"RENT_AND_UTILITIES_SEWAGE_AND_WASTE_MANAGEMENT", "RENT_AND_UTILITIES_OTHER_UTILITIES"]),
	("Housing", "Internet & Phone", BILL, ["RENT_AND_UTILITIES_INTERNET_AND_CABLE", "RENT_AND_UTILITIES_TELEPHONE"]),
	("Housing", "Home Maintenance", SPENDING, ["HOME_IMPROVEMENT"]),
	("Household", "Household Supplies", FUND, []),
	("Household", "Pet Care", SPENDING, ["GENERAL_MERCHANDISE_PET_SUPPLIES", "MEDICAL_VETERINARY_SERVICES"]),
	("Food", "Groceries", SPENDING, ["FOOD_AND_DRINK_GROCERIES"]),
	("Food", "Restaurants", SPENDING, ["FOOD_AND_DRINK_RESTAURANT", "FOOD_AND_DRINK_FAST_FOOD", "FOOD_AND_DRINK_OTHER_FOOD_AND_DRINK"]),
	("Food", "Coffee", SPENDING, ["FOOD_AND_DRINK_COFFEE"]),
	("Food", "Alcohol & Bars", SPENDING, ["FOOD_AND_DRINK_BEER_WINE_AND_LIQUOR", "ENTERTAINMENT_CASINOS_AND_GAMBLING"]),
	("Transportation", "Car Payment", BILL, ["LOAN_PAYMENTS_CAR_PAYMENT"]),
	("Transportation", "Gas", SPENDING, ["TRANSPORTATION_GAS"]),
	("Transportation", "Car Maintenance", SPENDING, ["GENERAL_SERVICES_AUTOMOTIVE"]),
	("Transportation", "Parking & Tolls", SPENDING, ["TRANSPORTATION_PARKING", "TRANSPORTATION_TOLLS"]),
	("Transportation", "Rideshare & Transit", SPENDING, ["TRANSPORTATION_TAXIS_AND_RIDE_SHARES", "TRANSPORTATION_PUBLIC_TRANSIT",
														 "TRANSPORTATION_BIKES_AND_SCOOTERS", "TRANSPORTATION_OTHER_TRANSPORTATION"]),
	("Health", "Medical", SPENDING, ["MEDICAL"]),
	("Health", "Pharmacy", SPENDING, ["MEDICAL_PHARMACIES_AND_SUPPLEMENTS"]),
	("Health", "Fitness", BILL, ["PERSONAL_CARE_GYMS_AND_FITNESS_CENTERS"]),
	("Bills", "Insurance", BILL, ["GENERAL_SERVICES_INSURANCE"]),
	("Bills", "Subscriptions", BILL, ["ENTERTAINMENT_TV_AND_MOVIES", "ENTERTAINMENT_MUSIC_AND_AUDIO"]),
	("Personal", "Clothing", SPENDING, ["GENERAL_MERCHANDISE_CLOTHING_AND_ACCESSORIES"]),
	("Personal", "Personal Care", SPENDING, ["PERSONAL_CARE"]),
	("Personal", "Entertainment", SPENDING, ["ENTERTAINMENT"]),
	("Personal", "Shopping", SPENDING, ["GENERAL_MERCHANDISE"]),
	("Personal", "Education", FUND, ["GENERAL_SERVICES_EDUCATION"]),
	("Funds", "Gifts", FUND, ["GENERAL_MERCHANDISE_GIFTS_AND_NOVELTIES"]),
	("Funds", "Vacation", FUND, ["TRAVEL"]),
	("Funds", "Retreat", FUND, []),
	("Funds", "Emergency", FUND, []),
	("Giving", "Charity", SPENDING, ["GOVERNMENT_AND_NON_PROFIT_DONATIONS"]),
	("Financial", "Taxes", BILL, ["GOVERNMENT_AND_NON_PROFIT_TAX_PAYMENT"]),
	("Financial", "Fees & Interest", SPENDING, ["BANK_FEES", "LOAN_PAYMENTS_OTHER_PAYMENT"]),
	("Financial", "Student Loans", BILL, ["LOAN_PAYMENTS_STUDENT_LOAN_PAYMENT"]),
	("Business", "Paid by Business", INCOME, []),
	("Business", "Put into Business", TRANSFER, []),
	("Business", "Business Expense", TRANSFER, []),
	("Transfers", "Credit Card Payment", TRANSFER, ["LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"]),
	("Transfers", "Transfer", TRANSFER, ["TRANSFER_IN", "TRANSFER_OUT"]),
]


# Money between the person and their business. The business pays a personal card or sends an owner
# draw (Paid by Business); the person puts money in, or buys something for the business on a
# personal card (Business Expense). The matcher needs these names; the accountant sees their lines.
PAID_BY_BUSINESS, PUT_INTO_BUSINESS, BUSINESS_EXPENSE = "Paid by Business", "Put into Business", "Business Expense"
BUSINESS = (PAID_BY_BUSINESS, PUT_INTO_BUSINESS, BUSINESS_EXPENSE)
NOT_FOR_THE_ACCOUNTANT = {"Refunds"}  # income-kind, but a store refund isn't taxable income


def shared_by_default(name: str, kind: str) -> bool:
	"""Whether the accountant sees a category's lines unless the person says otherwise: income (for
	the tax return) and money between the person and the business. Spending never."""
	return name in BUSINESS or (kind == INCOME and name not in NOT_FOR_THE_ACCOUNTANT)


def business_side(amount: float, account_kind: str | None, plaid_category: str | None) -> tuple[str, str] | None:
	"""For a personal line no other personal account explains: which side of a business bank line
	could be its other half, and the category that follows. ("withdrawal", Paid by Business): money
	came in (a card payment, a transfer into checking) and the business sent it. ("deposit", Put
	into Business): money went out of checking and the business received it."""
	pc = plaid_category or ""
	if amount > 0 and ((account_kind == "Credit Card" and pc.startswith("LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"))
					   or (account_kind == "Cash" and pc.startswith("TRANSFER_IN"))):
		return "withdrawal", PAID_BY_BUSINESS
	if amount < 0 and account_kind == "Cash" and pc.startswith("TRANSFER_OUT"):
		return "deposit", PUT_INTO_BUSINESS
	return None


def line(txn: dict) -> dict:
	"""A Money Transaction from a posted Plaid transaction."""
	pfc = txn.get("personal_finance_category") or {}
	return {"date": str(txn["date"]), "amount": round(-float(txn["amount"]), 2),
			"payee": plain_text(txn.get("merchant_name") or txn.get("name") or "")[:140],
			"description": plain_text(txn.get("name") or txn.get("original_description") or "")[:500],
			"plaid_transaction_id": txn["transaction_id"], "plaid_category": pfc.get("detailed") or pfc.get("primary") or None}


def plaid_match(plaid_category: str | None, mapping: dict[str, list[str]]) -> str | None:
	"""The category whose Plaid prefix matches `plaid_category` most specifically."""
	if not plaid_category:
		return None
	best, length = None, 0
	for category, prefixes in mapping.items():
		for p in prefixes:
			if plaid_category.startswith(p) and len(p) > length:
				best, length = category, len(p)
	return best


def _usual(history: dict[str, int] | None) -> tuple[str, int, int] | None:
	"""The category chosen most, with how often, when it's at least 60% of the choices."""
	total = sum((history or {}).values())
	if total:
		category, n = max(history.items(), key=lambda kv: kv[1])
		if n / total >= 0.6:
			return category, n, total
	return None


def suggest(history: dict[str, int], plaid_category: str | None, mapping: dict[str, list[str]],
			same_amount: dict[str, int] | None = None) -> tuple[str, str] | None:
	"""(category, why) for a new line, or None when it needs a person.

	The person's own choices come first: for this payee at this exact amount (a payment app: $20 is a
	gym class, other amounts aren't), then for the payee at any amount, each when one category is
	at least 60% of the choices. Then Plaid's category, through the categories' Plaid prefixes."""
	usual = _usual(same_amount)
	if usual:
		return usual[0], f"You chose it {usual[1]} of {usual[2]} times for this payee and amount"
	usual = _usual(history)
	if usual:
		return usual[0], f"You chose it {usual[1]} of {usual[2]} times for this payee"
	found = plaid_match(plaid_category, mapping)
	if found:
		return found, f"Plaid says {plaid_category.replace('_', ' ').lower()}"
	return None


def transfer_candidates(txn: dict, others: list[dict], days: int = 5) -> list[dict]:
	"""Lines in the person's other accounts that could be the other side of `txn`: the opposite
	amount, within `days`, not already paired."""
	d = date.fromisoformat(str(txn["date"])[:10])
	return [o for o in others
			if o["account"] != txn["account"] and not o.get("transfer_pair")
			and round(float(o["amount"]) + float(txn["amount"]), 2) == 0
			and abs((date.fromisoformat(str(o["date"])[:10]) - d).days) <= days]


def check_splits(amount: float, splits: list[dict]) -> str | None:
	"""Why a split is wrong, or None. Each part has a category and the same sign as the whole, and
	the parts add up to the whole."""
	if not splits:
		return None
	if len(splits) < 2:
		return "A split needs at least two parts"
	for s in splits:
		if not s.get("category"):
			return "Every part of a split needs a category"
		if float(s.get("amount") or 0) == 0 or (float(s["amount"]) > 0) != (float(amount) > 0):
			return "Every part of a split has the same sign as the transaction, and isn't zero"
	if round(sum(float(s["amount"]) for s in splits), 2) != round(float(amount), 2):
		return f"The parts add up to {sum(float(s['amount']) for s in splits):.2f}, not {float(amount):.2f}"
	return None


def payee_key(payee: str) -> str:
	"""Payees compared loosely: "AMAZON MKTPL*2K4" and "Amazon Mktpl*9X1" are the same."""
	words = re.findall(r"[a-z]+", (payee or "").lower())
	return " ".join(w for w in words if len(w) > 1)[:80]
