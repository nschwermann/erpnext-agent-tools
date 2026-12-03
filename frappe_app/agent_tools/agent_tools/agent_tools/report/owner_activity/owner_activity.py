"""Owner Activity: what the accountant needs from the owner's personal money, and nothing more.

Three kinds of line, all reviewed first (by the owner, or the owner's agent), all in categories marked
"Accountant Sees These":
- income, for the tax return (paychecks, interest...);
- spending the tax return asks about (gifts to charity, taxes paid, medical, mortgage...);
- money between the owner and the business: a personal card the business paid, an owner draw,
  money put into the business, a business purchase made on a personal card. Where the business
  bank line on the other side is known, it is linked, so the books can be matched to it.

No balances, net worth, holdings, other spending or notes: the accountant, and the accountant's
agent, have no access to Money itself, and this report reads it on their behalf (the agent through
tools.owner_activity). Split lines show only their shared parts."""

import frappe
from frappe import _
from frappe.utils import flt, get_first_day, getdate, nowdate

from agent_tools.money import logic as ml


def _shared() -> dict[str, str]:
	return dict(frappe.get_all("Money Category", {"share_with_accountant": 1}, ["name", "kind"], as_list=True))


def kind_of(category: str, kind: str) -> str:
	if category in ml.BUSINESS:
		return "Business"
	return "Income" if kind == ml.INCOME else "Tax"


LABELS = {"Business": "Owner and Business", "Income": "Income", "Tax": "Tax Item"}


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start = getdate(filters.from_date or f"{getdate(nowdate()).year}-01-01")
	end = getdate(filters.to_date or nowdate())
	shared = _shared()
	if filters.show in LABELS:
		shared = {k: v for k, v in shared.items() if kind_of(k, v) == filters.show}
	cats = tuple(shared) or ("",)
	params = {"s": start, "e": end, "cats": cats}
	whole = frappe.db.sql("""SELECT t.date, t.account, t.payee, t.category, t.amount, t.business_line
		FROM `tabMoney Transaction` t WHERE t.reviewed=1 AND t.date BETWEEN %(s)s AND %(e)s AND t.category IN %(cats)s""",
						  params, as_dict=True)
	parts = frappe.db.sql("""SELECT t.date, t.account, t.payee, p.category, p.amount, t.business_line
		FROM `tabMoney Split` p JOIN `tabMoney Transaction` t ON t.name=p.parent AND p.parenttype='Money Transaction'
		WHERE t.reviewed=1 AND t.date BETWEEN %(s)s AND %(e)s AND p.category IN %(cats)s""", params, as_dict=True)
	data = sorted(whole + parts, key=lambda r: (str(r.date), r.account or ""))
	accounts = {b.name: b.bank_account for b in frappe.get_all(
		"Bank Transaction", {"name": ("in", [r.business_line for r in data if r.business_line] or [""])}, ["name", "bank_account"])}
	for r in data:
		r.kind = _(LABELS[kind_of(r.category, shared[r.category])])
		r.business_account = accounts.get(r.business_line)
	waiting = frappe.db.count("Money Transaction", {"reviewed": 0, "date": ("between", (start, end))})
	columns = [
		{"fieldname": "date", "label": _("Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "kind", "label": _("Kind"), "fieldtype": "Data", "width": 150},
		{"fieldname": "category", "label": _("Category"), "fieldtype": "Data", "width": 150},
		{"fieldname": "payee", "label": _("From / To"), "fieldtype": "Data", "width": 200},
		{"fieldname": "account", "label": _("Personal Account"), "fieldtype": "Data", "width": 200},
		{"fieldname": "amount", "label": _("Amount"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "business_line", "label": _("Business Bank Line"), "fieldtype": "Link", "options": "Bank Transaction", "width": 170},
		{"fieldname": "business_account", "label": _("Business Account"), "fieldtype": "Data", "width": 200},
	]
	income = sum(flt(r.amount) for r in data if kind_of(r.category, shared[r.category]) == "Income")
	tax = -sum(flt(r.amount) for r in data if kind_of(r.category, shared[r.category]) == "Tax")
	from_business = sum(flt(r.amount) for r in data if r.category == ml.PAID_BY_BUSINESS)
	into_business = -sum(flt(r.amount) for r in data if r.category in (ml.PUT_INTO_BUSINESS, ml.BUSINESS_EXPENSE))
	summary = [
		{"label": _("Personal Income"), "value": income, "datatype": "Currency", "indicator": "Green"},
		{"label": _("Tax Items Paid"), "value": tax, "datatype": "Currency", "indicator": "Orange"},
		{"label": _("Paid by the Business"), "value": from_business, "datatype": "Currency", "indicator": "Blue"},
		{"label": _("Put into the Business"), "value": into_business, "datatype": "Currency", "indicator": "Blue"},
	]
	message = _("{0} personal lines in these dates are still waiting for the owner to review; reviewed ones appear here if "
				"they are income, tax items or business.").format(waiting) if waiting else None
	return columns, data, message, None, summary
