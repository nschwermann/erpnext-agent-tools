"""Read tools for agents: one request per tool, so each is one Agent Action Log row.

Each checks the caller's read permission first; none of them writes anything.
"""

from collections import defaultdict
from statistics import median

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from agent_tools.logic import tokens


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
	pending = {
		p.bank_transaction: p.name
		for p in frappe.get_all("Agent Proposal", filters={"status": "Pending", "bank_transaction": ["in", [r.name for r in rows] or [""]]},
								fields=["name", "bank_transaction"])
	}
	accounts = {r.bank_account for r in rows}
	ledger = {a: frappe.db.get_value("Bank Account", a, "account") for a in accounts}
	for r in rows:
		r["ledger_account"] = ledger.get(r.bank_account)
		r["pending_proposal"] = pending.get(r.name)
	return rows


@frappe.whitelist(methods=["GET"])
def similar_history(description: str, amount: float | None = None, limit: int = 10) -> dict:
	"""How past transactions from the same payee were posted: the accounts used, how often, typical amounts.

	Matches payee words in journal entry remarks (migrated QuickBooks purchases and earlier bank entries
	carry the payee there) and supplier or customer names on invoices and payments.
	"""
	need("Journal Entry")
	words = tokens(description)
	if not words:
		return {"tokens": [], "matches": 0, "accounts": []}
	cash = set(frappe.get_all("Account", filters={"account_type": ["in", ["Bank", "Cash"]]}, pluck="name"))

	# Apostrophes are dropped on both sides, so "CHINS GAS" finds "Chin's Gas and Oil".
	clean = "REPLACE(UPPER({0}), CHAR(39), '')"
	where = " OR ".join(f"{clean.format('je.user_remark')} LIKE %(w{i})s OR {clean.format('jea.user_remark')} LIKE %(w{i})s"
						for i in range(len(words)))
	hits = frappe.db.sql(
		f"""SELECT je.name, je.posting_date, je.user_remark,
				GROUP_CONCAT(COALESCE(jea.user_remark, '') SEPARATOR ' | ') AS line_remarks
			FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
			WHERE je.docstatus = 1 AND ({where})
			GROUP BY je.name ORDER BY je.posting_date DESC LIMIT 200""",
		{f"w{i}": f"%{w}%" for i, w in enumerate(words)}, as_dict=True,
	)
	for h in hits:
		text = f"{h.user_remark or ''} {h.line_remarks or ''}".upper().replace("'", "")
		h.score = sum(w in text for w in words)
	best = max((h.score for h in hits), default=0)
	# Prefer entries that share several payee words; one common word ("GAS") alone is weak evidence.
	threshold = best if best >= 2 else 1

	by_account = defaultdict(list)
	matched = []
	for h in hits:
		if h.score < threshold:
			continue
		rows = frappe.get_all("Journal Entry Account", filters={"parent": h.name},
							  fields=["account", "debit", "credit", "party_type", "party"])
		for r in rows:
			if r.account in cash:
				continue
			by_account[r.account].append({"voucher": h.name, "date": str(h.posting_date), "remark": h.user_remark,
										  "amount": flt(r.debit) or -flt(r.credit), "party": r.party, "score": h.score})
		matched.append(h.name)

	if frappe.has_permission("Purchase Invoice", "read"):
		for w in words:
			for pi in frappe.get_list("Purchase Invoice", filters={"docstatus": 1, "supplier": ["like", f"%{w}%"]},
									  fields=["name", "posting_date", "supplier"], limit_page_length=50):
				for item in frappe.get_all("Purchase Invoice Item", filters={"parent": pi.name}, fields=["expense_account", "amount"]):
					by_account[item.expense_account].append({"voucher": pi.name, "date": str(pi.posting_date), "remark": pi.supplier,
															 "amount": flt(item.amount), "party": pi.supplier, "score": 1})
				matched.append(pi.name)

	total = sum(len(v) for v in by_account.values()) or 1
	accounts = []
	for account, uses in by_account.items():
		amounts = [abs(u["amount"]) for u in uses]
		uses.sort(key=lambda u: u["date"], reverse=True)
		accounts.append({
			"account": account,
			"uses": len(uses),
			"share": round(len(uses) / total, 2),
			"last_used": uses[0]["date"],
			"amount_median": round(median(amounts), 2),
			"amount_range": [min(amounts), max(amounts)],
			"parties": sorted({u["party"] for u in uses if u["party"]})[:5],
			"examples": uses[:3],
		})
	accounts.sort(key=lambda a: (a["uses"], a["last_used"]), reverse=True)
	return {"tokens": words, "words_matched": best, "matches": len(set(matched)), "accounts": accounts[: cint(limit) or 10]}


@frappe.whitelist(methods=["GET"])
def match_candidates(bank_transaction: str, days: int = 45) -> list[dict]:
	"""Existing vouchers for exactly this amount, posted within `days` of it (ERPNext's own matching,
	permission-filtered). Higher rank means the reference number or party also matches."""
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import get_linked_payments

	need("Bank Transaction")
	keep = ("rank", "doctype", "name", "paid_amount", "reference_no", "reference_date", "party", "party_type",
			"posting_date", "currency")
	types = ["exact_match", "payment_entry", "journal_entry", "sales_invoice", "purchase_invoice", "bank_transaction"]
	when = getdate(frappe.db.get_value("Bank Transaction", bank_transaction, "date"))
	window = (add_days(when, -cint(days)), add_days(when, cint(days)))
	found = get_linked_payments(bank_transaction, types, *window)
	return [{k: v for k, v in c.items() if k in keep} for c in found][:20]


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
		fields=["name", "proposal_type", "summary", "status", "bank_transaction", "confidence", "review_note",
				"result_doctype", "result_name", "error", "creation"],
	)
