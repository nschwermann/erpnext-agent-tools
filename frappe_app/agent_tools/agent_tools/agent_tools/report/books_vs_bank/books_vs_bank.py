"""Books vs Bank: each ledger account a bank feed is assigned to, its balance in the books today next
to the balance the bank reports, and the difference. Every difference is something to find: an entry
missing from the books, one recorded twice or on the wrong account, or bank lines not yet worked."""

import frappe
from frappe import _
from frappe.utils import flt

from agent_tools import feeds, networth, scope


def book_balance(ledger: str) -> float:
	"""What the books say: cash held for an asset ledger, owed for a liability (both positive)."""
	root = frappe.get_cached_value("Account", ledger, "root_type")
	dr, cr = frappe.db.sql("SELECT IFNULL(SUM(debit),0), IFNULL(SUM(credit),0) FROM `tabGL Entry` WHERE account=%s AND is_cancelled=0",
						   ledger)[0]
	return round(flt(cr) - flt(dr) if root == "Liability" else flt(dr) - flt(cr), 2)


def execute(filters=None):
	filters = filters or {}
	company = filters.get("company")
	scope.require(company)
	# Only the companies the user may see (Company User Permissions, through frappe.get_list), and only
	# accounts assigned to a company's books: personal accounts are in Money, never listed here.
	visible = set(scope.companies())
	rows = [r for r in networth.accounts(company) if r.status == feeds.ASSIGNED and r.company in visible]
	data = []
	for r in rows:
		row = r
		books = book_balance(row.ledger)
		bank = round(abs(flt(r.balance)) if r.category == "Credit Card" else flt(r.balance), 2)
		waiting = frappe.db.count("Bank Transaction", {"bank_account": row.bank_account, "docstatus": 1, "status": "Unreconciled"})
		data.append({"company": r.company, "category": _(r.category), "account": f"{r.institution} {r.account_name} {r.mask or ''}".strip(),
					 "ledger": row.ledger, "books": books, "bank": bank, "difference": round(books - bank, 2),
					 "unreconciled": waiting, "balance_as_of": r.balance_as_of})
	data.sort(key=lambda d: (d["company"] or "", -abs(d["difference"])))
	columns = [
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 110},
		{"fieldname": "account", "label": _("At the Bank"), "fieldtype": "Data", "width": 250},
		{"fieldname": "ledger", "label": _("Ledger Account"), "fieldtype": "Link", "options": "Account", "width": 250},
		{"fieldname": "books", "label": _("Books Say"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "bank", "label": _("Bank Says"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "difference", "label": _("Difference"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "unreconciled", "label": _("Lines to Work"), "fieldtype": "Int", "width": 110},
		{"fieldname": "balance_as_of", "label": _("Bank As Of"), "fieldtype": "Datetime", "width": 150},
	]
	off = [d for d in data if abs(d["difference"]) >= 0.01]
	summary = [{"label": _("Accounts that agree"), "value": len(data) - len(off), "datatype": "Int", "indicator": "Green"},
			   {"label": _("Accounts that don't"), "value": len(off), "datatype": "Int", "indicator": "Red" if off else "Green"},
			   {"label": _("Lines to work"), "value": sum(d["unreconciled"] for d in data), "datatype": "Int", "indicator": "Orange"}]
	message = _("Cards and loans: owed. Cash accounts: held. The books count only what's posted; the bank's balance includes lines not yet worked.")
	return columns, data, message, None, summary
