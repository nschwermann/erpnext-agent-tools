"""Read tools for agents: one request per tool, so each is one Agent Action Log row.

Each checks the caller's read permission first; none of them writes anything.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from agent_tools import payees, scope


def open_proposals(names: list[str]) -> dict[str, str]:
	"""{bank transaction: its pending proposal}, counting a transfer's other side too."""
	found = {}
	if not names:
		return found
	# Raw SQL: the rules engine asks this for every line, and the query builder costs more than the
	# (indexed) query does.
	for field in ("bank_transaction", "other_bank_transaction"):
		for name, line in frappe.db.sql(
				f"SELECT name, `{field}` FROM `tabAgent Proposal` WHERE status = 'Pending' AND `{field}` IN %s",
				(tuple(names),)):
			found[line] = name
	return found


def need(doctype, ptype="read"):
	if not frappe.has_permission(doctype, ptype):
		frappe.throw(_("No {0} permission on {1}").format(ptype, doctype), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def list_bank_transactions(status: str = "Unreconciled", bank_account: str | None = None, limit: int = 50,
						   queue_state: str | None = None, after: str | None = None) -> list[dict]:
	"""Bank transactions to work on, oldest first, with each one's queue state and any open proposal.

	`queue_state` (Not Examined, Proposed, Needs Person, Reconciled) narrows to one state. For the next
	page, pass the last row's name as `after`: paging is by (date, name), so it never skips a line.
	"""
	from agent_tools import bank_queue

	need("Bank Transaction")
	filters = [["docstatus", "=", 1]]
	if status:
		filters.append(["status", "=", status])
	if bank_account:
		filters.append(["bank_account", "=", bank_account])
	queued = bank_queue.installed()
	if queue_state and queued:
		filters.append([bank_queue.FIELD, "=", queue_state])
	cursor = bank_queue.after_cursor(after) if after else None
	or_filters = None
	if cursor:
		filters.append(["date", ">=", cursor[0]])
		or_filters = [["date", ">", cursor[0]], ["name", ">", cursor[1]]]
	fields = ["name", "date", "description", "reference_number", "deposit", "withdrawal", "unallocated_amount",
			  "bank_account", "status"] + ([bank_queue.FIELD, bank_queue.REASON] if queued else [])
	rows = frappe.get_list("Bank Transaction", filters=filters, or_filters=or_filters, fields=fields,
						   limit_page_length=min(cint(limit) or 50, 500), order_by="date asc, name asc")
	pending = open_proposals([r.name for r in rows])
	accounts = {r.bank_account for r in rows}
	ledger = {a: frappe.db.get_value("Bank Account", a, "account") for a in accounts}
	for r in rows:
		r["ledger_account"] = ledger.get(r.bank_account)
		r["pending_proposal"] = pending.get(r.name)
		if queued:
			r["queue_state"], r["queue_reason"] = r.pop(bank_queue.FIELD), r.pop(bank_queue.REASON)
	return rows


@frappe.whitelist(methods=["GET"])
def similar_history(description: str, deposit: int = 0, company: str | None = None) -> dict:
	"""How the payee named in a bank description has been posted before: accounts, uses, typical amounts.

	Read from the payee index, which every submitted journal entry updates. Payees whose every word
	is in the description win; one shared word ("GAS") alone doesn't count. `company` may be left out
	when the caller sees only one.
	"""
	need("Journal Entry")
	h = payees.history(scope.one(company), description, "In" if cint(deposit) else "Out")
	for a in h["accounts"]:
		amounts = a.pop("amounts")
		a["amount_range"] = [min(amounts), max(amounts)] if amounts else None
	return h


@frappe.whitelist(methods=["GET"])
def match_candidates(bank_transaction: str, days: int = 45) -> list[dict]:
	"""Existing vouchers for exactly this amount, posted within `days` of it (ERPNext's own matching,
	permission-filtered). Higher rank means the reference number or party also matches."""
	need("Bank Transaction")
	scope.require_line(bank_transaction)
	keep = ("rank", "doctype", "name", "paid_amount", "reference_no", "reference_date", "party", "party_type",
			"posting_date", "currency")
	return [{k: v for k, v in c.items() if k in keep} for c in exact_candidates(bank_transaction, days)][:20]


def exact_candidates(bank_transaction: str, days: int = 45) -> list[dict]:
	"""Payments, invoices and journal entries for exactly this amount. Transfers have their own detector."""
	from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import get_linked_payments

	# Scoring one line asks for its candidates several times; ask ERPNext once per line and batch.
	key = ("agent_tools_candidates", bank_transaction, cint(days))
	if key not in frappe.local.cache:
		types = ["exact_match", "payment_entry", "journal_entry", "sales_invoice", "purchase_invoice"]
		when = getdate(frappe.db.get_value("Bank Transaction", bank_transaction, "date"))
		frappe.local.cache[key] = get_linked_payments(bank_transaction, types, add_days(when, -cint(days)), add_days(when, cint(days)))
	return [dict(c) for c in frappe.local.cache[key]]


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
	scope.require(company)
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


def prune(value):
	"""No nulls, empty strings or empty lists: what an agent reads should be only what's there."""
	if isinstance(value, dict):
		return {k: prune(v) for k, v in value.items() if v not in (None, "", [], {})}
	if isinstance(value, list):
		return [prune(v) for v in value]
	return value


def proposal_cursor(after: str | None, *fields):
	if not after:
		return None
	row = frappe.db.get_value("Agent Proposal", after, list(fields), as_dict=True)
	if not row:
		frappe.throw(_("Unknown Agent Proposal {0} in `after`").format(after))
	return row


@frappe.whitelist(methods=["GET"])
def list_proposals(status: str | None = None, after: str | None = None, limit: int = 50) -> dict:
	"""Your proposals, and the rules engine's, newest first, with tier, flags, concerns and how they were
	reviewed, so rejections can inform the next attempt. Pass `next` as `after` for the next page."""
	from agent_tools.bank_queue import ENGINE_USER

	need("Agent Proposal")
	limit = min(max(cint(limit) or 50, 1), 200)
	# Proposals with no company (a new customer or supplier) are shared, as those records are.
	cond = " AND (company IN %(cos)s OR IFNULL(company, '') = '')"
	params = {"users": (frappe.session.user, ENGINE_USER), "limit": limit + 1, "cos": scope.sql_list()}
	if status:
		cond += " AND status = %(status)s"
		params["status"] = status
	cur = proposal_cursor(after, "creation")
	if cur:
		cond += " AND (creation < %(c)s OR (creation = %(c)s AND name < %(n)s))"
		params.update(c=cur.creation, n=after)
	rows = frappe.db.sql(
		f"""SELECT name, proposal_type, transaction_date, description, amount, decision, status, tier, confidence,
				bank_transaction, evidence, agent_concerns, agent_concern, review_note, result_doctype, result_name, error
			FROM `tabAgent Proposal` WHERE proposed_by IN %(users)s {cond}
			ORDER BY creation DESC, name DESC LIMIT %(limit)s""", params, as_dict=True)
	more = len(rows) > limit
	out = []
	for r in rows[:limit]:
		flags = (json.loads(r.pop("evidence") or "{}")).get("flags") or []
		r.transaction_date = str(r.transaction_date) if r.transaction_date else None
		out.append(prune({**r, "flags": flags, "agent_concerns": r.agent_concerns or None}))
	return {"proposals": out, "next": out[-1]["name"] if more and out else None}


ACTIONS = {"Categorize Bank Transaction": "categorize", "Match Bank Transaction": "match", "Internal Transfer": "transfer"}


def why_not_bulk(r, ev: dict) -> list[str]:
	"""What keeps a proposal out of Bulk, in the evidence's own words, plus the tier rule's."""
	why = list(ev.get("reasons") or [])
	why += [f"flag: {f}" for f in ev.get("flags") or []]
	uses = sum(h.get("uses") or 0 for h in ev.get("history") or [])
	if (r.confidence or 0) >= 90 and not ev.get("flags") and r.proposal_type == "Categorize Bank Transaction" and uses < 10:
		why.append("fewer than 10 past uses")
	return why


@frappe.whitelist(methods=["GET"])
def review_queue(tier: str | None = None, bank_account: str | None = None, after: str | None = None,
				 limit: int = 50) -> dict:
	"""The rules engine's open proposals in the Review or Hold tier (both by default), oldest bank line
	first, each with what's needed to judge it in one read: the line, the action, the score, and why it
	isn't Bulk. Pass `next` as `after` for the next page; `total` counts every row."""
	from agent_tools import logic
	from agent_tools.executors import label

	need("Agent Proposal")
	tiers = [tier] if tier else ["Review", "Hold"]
	if not set(tiers) <= {"Review", "Hold"}:
		frappe.throw(_("tier is Review or Hold"))
	limit = min(max(cint(limit) or 50, 1), 200)
	cond, params = " AND p.company IN %(cos)s", {"tiers": tuple(tiers), "limit": limit + 1, "cos": scope.sql_list()}
	if bank_account:
		cond += " AND bt.bank_account = %(ba)s"
		params["ba"] = bank_account
	base = f"""FROM `tabAgent Proposal` p LEFT JOIN `tabBank Transaction` bt ON bt.name = p.bank_transaction
		WHERE p.status = 'Pending' AND p.source = 'rules engine' AND p.tier IN %(tiers)s {cond}"""
	total = frappe.db.sql(f"SELECT COUNT(*) {base}", params)[0][0]
	cur = proposal_cursor(after, "transaction_date")
	if cur:
		cond += " AND (p.transaction_date > %(d)s OR (p.transaction_date = %(d)s AND p.name > %(n)s))"
		params.update(d=cur.transaction_date, n=after)
		base = f"""FROM `tabAgent Proposal` p LEFT JOIN `tabBank Transaction` bt ON bt.name = p.bank_transaction
			WHERE p.status = 'Pending' AND p.source = 'rules engine' AND p.tier IN %(tiers)s {cond}"""
	rows = frappe.db.sql(
		f"""SELECT p.name, p.proposal_type, p.transaction_date, p.description, p.amount, p.decision, p.account,
				p.confidence, p.tier, p.evidence, p.bank_transaction, p.other_bank_transaction, p.agent_concerns,
				bt.bank_account {base} ORDER BY p.transaction_date, p.name LIMIT %(limit)s""", params, as_dict=True)
	more = len(rows) > limit
	ledgers = {}
	out = []
	for r in rows[:limit]:
		ev = json.loads(r.evidence or "{}")
		if r.bank_account not in ledgers:
			gl = frappe.db.get_value("Bank Account", r.bank_account, "account") if r.bank_account else None
			ledgers[r.bank_account] = label(gl) if gl else None
		history = [f"{label(h['account'])} {h.get('uses')} of {sum(x.get('uses') or 0 for x in ev.get('history') or [])}"
				   + (f", median {h['amount_median']:,.2f}" if h.get("amount_median") is not None else "")
				   for h in (ev.get("history") or [])[:3]]
		payees = ev.get("payees") or []
		out.append(prune({
			"proposal": r.name, "line": r.bank_transaction, "date": str(r.transaction_date) if r.transaction_date else None,
			"description": r.description, "amount": r.amount, "bank": ledgers[r.bank_account],
			"action": ACTIONS.get(r.proposal_type, r.proposal_type), "target": r.decision, "account": r.account,
			"other_line": r.other_bank_transaction, "score": r.confidence, "tier": r.tier,
			"why_not_bulk": why_not_bulk(r, ev), "payee": ", ".join(payees),
			"words_not_in_payee": logic.words_not_in_payee(r.description, payees) if payees else None,
			"history": history, "concerns": r.agent_concerns or None,
		}))
	return {"rows": out, "next": out[-1]["proposal"] if more and out else None, "total": total}


@frappe.whitelist(methods=["GET"])
def owner_activity(from_date: str | None = None, to_date: str | None = None, show: str | None = None) -> dict:
	"""The Owner Activity report, for an agent: the owner's personal lines the accountant sees (income,
	tax items, money between owner and business), never the rest of Money. `show`: Income, Tax or
	Business. Any agent may read it, the accountant's as well as the owner's."""
	from agent_tools.agent_tools.report.owner_activity import owner_activity as report

	frappe.only_for("Agent")
	_columns, rows, message, _chart, summary = report.execute({"from_date": from_date, "to_date": to_date, "show": show})
	lines = [r.business_line for r in rows if r.business_line]
	theirs = {b.name for b in frappe.get_all("Bank Transaction", {"name": ("in", lines), "company": ("not in", scope.sql_list())},
											 ["name"])} if lines else set()
	for r in rows:
		if r.business_line in theirs:  # a business line of a company this agent doesn't see
			r.business_line = r.business_account = None
	return {"lines": rows, "summary": {s["label"]: s["value"] for s in summary}, "note": message}
