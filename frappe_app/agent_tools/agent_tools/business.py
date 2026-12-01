"""The business at a glance: the landing page of the books (page/business), the way Money is for
personal finance. Read only.

What the books say is in the bank and owed on the cards, next to what the banks say; profit this
month and this year; what is waiting for a person (bank lines, agent proposals, unpaid invoices and
bills); and links to the reports and lists an owner or accountant opens most. The accountant lands
here. The owner lands on Money and switches between the two.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, get_first_day, get_last_day, getdate, nowdate

ROLES = ("System Manager", "Accounts Manager", "Accounts User")


def can_see(user: str | None = None) -> bool:
	return bool(set(ROLES) & set(frappe.get_roles(user)))


def has_app_permission() -> bool:
	"""Business on the apps screen: whoever keeps the books."""
	return can_see()


def default_company() -> str | None:
	return (frappe.defaults.get_user_default("company") or frappe.db.get_single_value("Global Defaults", "default_company")
			or frappe.db.get_value("Company", {}, "name"))


def _year_start(company: str, day):
	try:
		from erpnext.accounts.utils import get_fiscal_year

		return getdate(get_fiscal_year(day, company=company)[1])
	except Exception:  # no fiscal year for the date: the calendar year
		return getdate(day).replace(month=1, day=1)


def profit(company: str, start, end) -> dict:
	"""Income, expenses and profit posted between two dates, year-end closing entries left out."""
	rows = frappe.db.sql("""SELECT a.root_type, SUM(g.credit) - SUM(g.debit) FROM `tabGL Entry` g
		JOIN `tabAccount` a ON a.name=g.account
		WHERE g.company=%s AND g.is_cancelled=0 AND g.voucher_type!='Period Closing Voucher'
			AND a.root_type IN ('Income', 'Expense') AND g.posting_date BETWEEN %s AND %s GROUP BY a.root_type""",
						 (company, start, end))
	got = {root: flt(v) for root, v in rows}
	income, expenses = got.get("Income", 0.0), -got.get("Expense", 0.0)
	return {"income": income, "expenses": expenses, "profit": income - expenses}


@frappe.whitelist()
def overview(company: str | None = None, month: str | None = None) -> dict:
	frappe.only_for(ROLES)
	company = company or default_company()
	if not company:
		frappe.throw(_("No company yet"))
	frappe.has_permission("Company", "read", company, throw=True)
	from agent_tools.agent_tools.report.books_vs_bank import books_vs_bank

	start = getdate(f"{month}-01") if month else get_first_day(nowdate())
	end = get_last_day(start)
	banks = books_vs_bank.execute({"company": company})[1]
	cash = sum(b["books"] for b in banks if b["category"] != _("Credit Card"))
	owed = sum(b["books"] for b in banks if b["category"] == _("Credit Card"))

	def outstanding(doctype):
		n, total = frappe.db.sql(f"""SELECT COUNT(*), IFNULL(SUM(outstanding_amount), 0) FROM `tab{doctype}`
			WHERE company=%s AND docstatus=1 AND outstanding_amount>0""", company)[0]
		return {"count": n, "total": flt(total)}

	lines = frappe.db.count("Bank Transaction", {"company": company, "docstatus": 1, "status": "Unreconciled"})
	proposals = frappe.db.count("Agent Proposal", {"company": company, "status": "Pending"}) \
		if frappe.db.table_exists("Agent Proposal") else 0
	return {
		"company": company,
		"companies": frappe.get_list("Company", pluck="name", order_by="name"),
		"currency": frappe.get_cached_value("Company", company, "default_currency"),
		"month": str(start)[:7],
		"cash": cash, "owed": owed,
		"this_month": profit(company, start, end),
		"this_year": profit(company, _year_start(company, end), end),
		"banks": banks,
		"todo": {"bank_lines": lines, "proposals": proposals,
				 "invoices": outstanding("Sales Invoice"), "bills": outstanding("Purchase Invoice")},
		"is_owner": "Personal Finance" in frappe.get_roles(),
	}
