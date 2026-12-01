"""Upcoming Payments: the minimum payment and due date of every tracked card and loan, soonest first.
Read from the banks through Plaid daily, so nobody types them in; the budget reads the same fields."""

from frappe import _
from frappe.utils import flt

from agent_tools import networth


def execute(filters=None):
	filters = filters or {}
	rows = [r for r in networth.accounts(filters.get("company")) if r.category in ("Credit Card", "Loan")]
	rows.sort(key=lambda r: (r.next_payment_due is None, str(r.next_payment_due or ""), r.institution or ""))
	columns = [
		{"fieldname": "next_payment_due", "label": _("Due"), "fieldtype": "Date", "width": 100},
		{"fieldname": "institution", "label": _("Bank"), "fieldtype": "Data", "width": 140},
		{"fieldname": "account", "label": _("Account"), "fieldtype": "Data", "width": 240},
		{"fieldname": "company", "label": _("Whose"), "fieldtype": "Data", "width": 110},
		{"fieldname": "minimum_payment", "label": _("Minimum Payment"), "fieldtype": "Currency", "width": 140},
		{"fieldname": "owed", "label": _("Owed"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "interest_rate", "label": _("Rate %"), "fieldtype": "Percent", "width": 80},
		{"fieldname": "payment_source", "label": _("From"), "fieldtype": "Data", "width": 170},
	]
	data = [{"next_payment_due": r.next_payment_due, "institution": r.institution, "account": f"{r.account_name} {r.mask or ''}".strip(),
			 "company": r.company, "minimum_payment": r.minimum_payment, "owed": abs(flt(r.balance)), "interest_rate": r.interest_rate,
			 "payment_source": r.payment_source or _("Not available yet")} for r in rows]
	t = networth.totals(rows)
	summary = [{"label": _("Due in the next 30 days"), "value": t["due_30"], "datatype": "Currency", "indicator": "Orange"},
			   {"label": _("Minimum payments, all"), "value": sum(flt(r.minimum_payment) for r in rows), "datatype": "Currency", "indicator": "Blue"},
			   {"label": _("Owed, all"), "value": sum(abs(flt(r.balance)) for r in rows), "datatype": "Currency", "indicator": "Red"}]
	return columns, data, None, None, summary
