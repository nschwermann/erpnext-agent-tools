"""Read tools for agents: one request per tool, so each is one Agent Action Log row.

Each checks the caller's read permission first; none of them writes anything.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from agent_tools import payees


def open_proposals(names: list[str]) -> dict[str, str]:
	"""{bank transaction: its pending proposal}, counting a transfer's other side too."""
	found = {}
	if not names:
		return found
	for field in ("bank_transaction", "other_bank_transaction"):
		for p in frappe.get_all("Agent Proposal", filters={"status": "Pending", field: ["in", names]}, fields=["name", field]):
			found[p[field]] = p.name
	return found


def need(doctype, ptype="read"):
	if not frappe.has_permission(doctype, ptype):
		frappe.throw(_("No {0} permission on {1}").format(ptype, doctype), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def list_bank_transactions(status: str = "Unreconciled", bank_account: str | None = None, limit: int = 50) -> list[dict]:
	"""Bank transactions to work on, with any open proposal already filed for each."""
	need("Bank Transaction")
	filters = {"docstatus": 1}
	if status:
		filters["status"] = status
	if bank_account:
		filters["bank_account"] = bank_account
	rows = frappe.get_list(
		"Bank Transaction", filters=filters, limit_page_length=cint(limit) or 50, order_by="date asc, name asc",
		fields=["name", "date", "description", "reference_number", "deposit", "withdrawal", "unallocated_amount",
				"bank_account", "status"],
	)
	pending = open_proposals([r.name for r in rows])
	accounts = {r.bank_account for r in rows}
	ledger = {a: frappe.db.get_value("Bank Account", a, "account") for a in accounts}
	for r in rows:
		r["ledger_account"] = ledger.get(r.bank_account)
		r["pending_proposal"] = pending.get(r.name)
	return rows


@frappe.whitelist(methods=["GET"])
def similar_history(description: str, deposit: int = 0) -> dict:
	"""How the payee named in a bank description has been posted before: accounts, uses, typical amounts.

	Read from the payee index, which every submitted journal entry updates. Payees whose every word
	is in the description win; one shared word ("GAS") alone doesn't count.
	"""
	need("Journal Entry")
	company = frappe.defaults.get_user_default("Company") or frappe.get_all("Company", pluck="name", limit=1)[0]
	h = payees.history(company, description, "In" if cint(deposit) else "Out")
	for a in h["accounts"]:
		amounts = a.pop("amounts")
		a["amount_range"] = [min(amounts), max(amounts)] if amounts else None
	return h


@frappe.whitelist(methods=["GET"])
def match_candidates(bank_transaction: str, days: int = 45) -> list[dict]:
	"""Existing vouchers for exactly this amount, posted within `days` of it (ERPNext's own matching,
	permission-filtered). Higher rank means the reference number or party also matches."""
	need("Bank Transaction")
	keep = ("rank", "doctype", "name", "paid_amount", "reference_no", "reference_date", "party", "party_type",
			"posting_date", "currency")
	return [{k: v for k, v in c.items() if k in keep} for c in exact_candidates(bank_transaction, days)][:20]


def exact_candidates(bank_transaction: str, days: int = 45) -> list[dict]:
	"""Payments, invoices and journal entries for exactly this amount. Transfers have their own detector."""
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import get_linked_payments

	types = ["exact_match", "payment_entry", "journal_entry", "sales_invoice", "purchase_invoice"]
	when = getdate(frappe.db.get_value("Bank Transaction", bank_transaction, "date"))
	return get_linked_payments(bank_transaction, types, add_days(when, -cint(days)), add_days(when, cint(days)))


@frappe.whitelist(methods=["GET"])
def list_accounts(company: str | None = None, root_type: str | None = None, search: str | None = None) -> list[dict]:
	"""Leaf accounts that can be posted to."""
	need("Account")
	filters = {"is_group": 0, "disabled": 0}
	if company:
		filters["company"] = company
	if root_type:
		filters["root_type"] = root_type
	or_filters = {"account_name": ["like", f"%{search}%"], "parent_account": ["like", f"%{search}%"]} if search else None
	return frappe.get_list("Account", filters=filters, or_filters=or_filters, limit_page_length=500, order_by="lft",
						   fields=["name", "account_name", "parent_account", "root_type", "account_type", "company"])


@frappe.whitelist(methods=["GET"])
def trial_balance(company: str, as_of: str) -> list[dict]:
	"""Balances by account at a date, from ERPNext's Trial Balance report (profit and loss year to date)."""
	from erpnext.accounts.utils import get_fiscal_year
	from frappe.desk.query_report import run

	need("GL Entry")
	fy = get_fiscal_year(getdate(as_of), company=company, as_dict=True)
	result = run("Trial Balance", filters={
		"company": company, "fiscal_year": fy.name, "from_date": str(fy.year_start_date), "to_date": as_of,
		"with_period_closing_entry_for_opening": 1, "with_period_closing_entry_for_current_period": 1,
		"show_zero_values": 0,
	})
	rows = []
	for r in result["result"]:
		if isinstance(r, dict) and r.get("account") and not r.get("is_group"):
			balance = flt(r.get("closing_debit")) - flt(r.get("closing_credit"))
			if balance:
				rows.append({"account": r["account"], "balance": round(balance, 2)})
	return rows


@frappe.whitelist(methods=["GET"])
def general_ledger(account: str, from_date: str, to_date: str, limit: int = 100) -> list[dict]:
	need("GL Entry")
	return frappe.get_list(
		"GL Entry", filters={"account": account, "is_cancelled": 0, "posting_date": ["between", [from_date, to_date]]},
		fields=["posting_date", "voucher_type", "voucher_no", "debit", "credit", "party_type", "party", "remarks"],
		order_by="posting_date asc, creation asc", limit_page_length=cint(limit) or 100,
	)


@frappe.whitelist(methods=["GET"])
def list_proposals(status: str | None = None, limit: int = 50) -> list[dict]:
	"""Your proposals and how they were reviewed, so rejections can inform the next attempt."""
	need("Agent Proposal")
	filters = {"proposed_by": frappe.session.user}
	if status:
		filters["status"] = status
	return frappe.get_list(
		"Agent Proposal", filters=filters, limit_page_length=cint(limit) or 50, order_by="creation desc",
		fields=["name", "proposal_type", "transaction_date", "description", "amount", "decision", "status",
				"bank_transaction", "confidence", "review_note",
				"result_doctype", "result_name", "error", "creation"],
	)
