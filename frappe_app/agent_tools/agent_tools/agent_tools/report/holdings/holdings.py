"""Holdings: every position in the tracked investment and retirement accounts, largest first."""

import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	filters = filters or {}
	where = {"account": filters["account"]} if filters.get("account") else {}
	if filters.get("company") in ("Personal", "Business"):
		# Personal: the accounts in Money, by Plaid id. Not by an empty company: Frappe once filled
		# the default company into personal holdings on insert.
		money = frappe.get_all("Bank Connection Account", {"parenttype": "Bank Connection", "status": "Money"},
							   pluck="plaid_account_id", limit_page_length=0)
		money = [m for m in money if m] or [""]
		where["plaid_account_id"] = ("in" if filters["company"] == "Personal" else "not in", money)
	rows = frappe.get_all("Bank Holding", where, ["account", "company", "security", "ticker", "security_type", "quantity", "price",
												  "value", "cost_basis", "gain", "as_of"], order_by="value desc", limit_page_length=0)
	total = sum(flt(r.value) for r in rows)
	by_account = {}
	for r in rows:
		by_account[r.account] = by_account.get(r.account, 0) + flt(r.value)
	for r in rows:
		r.share = flt(r.value) / total * 100 if total else 0
		r.return_pct = flt(r.gain) / flt(r.cost_basis) * 100 if r.cost_basis else None
	columns = [
		{"fieldname": "account", "label": _("Account"), "fieldtype": "Data", "width": 230},
		{"fieldname": "security", "label": _("Security"), "fieldtype": "Data", "width": 260},
		{"fieldname": "ticker", "label": _("Ticker"), "fieldtype": "Data", "width": 80},
		{"fieldname": "security_type", "label": _("Type"), "fieldtype": "Data", "width": 100},
		{"fieldname": "quantity", "label": _("Quantity"), "fieldtype": "Float", "width": 100},
		{"fieldname": "price", "label": _("Price"), "fieldtype": "Currency", "width": 100},
		{"fieldname": "value", "label": _("Value"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "share", "label": _("% of Total"), "fieldtype": "Percent", "width": 90},
		{"fieldname": "cost_basis", "label": _("Cost Basis"), "fieldtype": "Currency", "width": 120},
		{"fieldname": "gain", "label": _("Gain"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "return_pct", "label": _("Return %"), "fieldtype": "Percent", "width": 90},
		{"fieldname": "as_of", "label": _("Price As Of"), "fieldtype": "Date", "width": 100},
	]
	summary = [{"label": _("Total value"), "value": total, "datatype": "Currency", "indicator": "Blue"},
			   {"label": _("Total gain"), "value": sum(flt(r.gain) for r in rows), "datatype": "Currency", "indicator": "Green"}]
	summary += [{"label": a, "value": v, "datatype": "Currency", "indicator": "Blue"} for a, v in sorted(by_account.items(), key=lambda x: -x[1])]
	chart = {"data": {"labels": list(by_account), "datasets": [{"values": list(by_account.values())}]}, "type": "donut", "fieldtype": "Currency"}
	return columns, rows, None, chart, summary
