"""Balances at a glance, from what the banks report through Plaid (plaid.py refreshes it daily):
cash, cards, loans, and investment and retirement accounts, with their holdings and the payments
coming due. Live balances, not the books: loans and investments aren't posted to the ledger here.

Counted: every account of a Bank Connection that is Assigned (bank lines imported) or Balance
Only (tracked by balance). Ignored and unassigned accounts are left out.
"""

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

from agent_tools import feeds


PERSONAL = "Personal"  # personal accounts live in Money, not in a company


def accounts(company: str | None = None) -> list[dict]:
	"""`company`: "Personal" for the accounts in Money, "Business" for every company's books, or one
	company's name; empty for everything."""
	filters = {"status": ("in", (feeds.ASSIGNED, feeds.BALANCE_ONLY, feeds.MONEY)), "parenttype": "Bank Connection"}
	if company == PERSONAL:
		filters["status"] = feeds.MONEY
	elif company == "Business":
		filters["status"] = ("in", (feeds.ASSIGNED, feeds.BALANCE_ONLY))
	elif company:
		filters["company"] = company
	rows = frappe.get_all("Bank Connection Account", filters,
						  ["name", "parent", "ledger", "bank_account", "account_name", "mask", "kind", "account_type", "company", "status", "balance", "available",
						   "credit_limit", "balance_as_of", "minimum_payment", "next_payment_due", "interest_rate", "payment_source", "plaid_account_id",
						   "last_payment", "last_payment_date"],
						  limit_page_length=0)
	banks = dict(frappe.get_all("Bank Connection", fields=["name", "institution_name"], as_list=True))
	for r in rows:
		if r.status == feeds.MONEY:
			r.company = PERSONAL
		r.institution = banks.get(r.parent)
		r.category = feeds.category({"type": r.account_type})
		r.worth = feeds.signed_balance(r.account_type, r.balance)
	loan_payments(rows)
	return rows


def loan_payments(rows: list[dict]):
	"""Each loan's monthly payment as it leaves the account (feeds.loan_payment): Plaid's figure, or
	the larger payment the person was seen making (a mortgage with escrow). `plaid_payment` keeps
	Plaid's own figure and `payment_note` says why they differ."""
	loans = [r for r in rows if r.category == "Loan"]
	observed = {}
	personal = [r for r in loans if r.status == feeds.MONEY]
	if personal:
		from agent_tools.money import api as money

		observed = money.lender_payments(personal)
	for r in loans:
		seen = observed.get(r.name)
		r.plaid_payment = r.minimum_payment
		r.minimum_payment, r.payment_source, r.payment_note = feeds.loan_payment(
			r.minimum_payment, r.last_payment, seen, r.payment_source)
		if seen and not r.next_payment_due:
			from agent_tools.money import logic as ml

			r.next_payment_due = ml.next_month(seen["date"])


def totals(rows: list[dict]) -> dict:
	t = {"Cash": 0.0, "Investment": 0.0, "Credit Card": 0.0, "Loan": 0.0}
	for r in rows:
		t[r.category] = t.get(r.category, 0.0) + flt(r.worth)
	soon = add_days(nowdate(), 30)
	t["due_30"] = sum(flt(r.minimum_payment) for r in rows
					  if r.minimum_payment and r.next_payment_due and getdate(r.next_payment_due) <= getdate(soon))
	t["net"] = t["Cash"] + t["Investment"] + t["Credit Card"] + t["Loan"]
	return t
