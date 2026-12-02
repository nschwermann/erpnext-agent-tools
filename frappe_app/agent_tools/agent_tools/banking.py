"""Banking: the business's bank and card accounts the way QuickBooks shows them (page/bank_register),
and any transaction read the way QuickBooks shows it (page/transaction). Read only, for whoever keeps
the books (business.ROLES), within the companies they may see (scope.py).

- `accounts`: a company's bank and card accounts, each with the balance the bank reports next to the
  books' balance, and the bank lines still to work.
- `register_rows`: one account's register. Every entry the books post to it, with its category (the
  other side), memo, spent or received, the running balance and where it stands against the bank;
  and every bank line nothing in the books accounts for yet, with the agent's proposal if it filed one.
- `transaction`: one voucher, or one bank line, as a transaction: its type, payee, payment account,
  category lines, total, attachments, bank lines and the proposal that posted it.

These are people's screens. The agent's tools are in tools.py and never reach these: an agent key
holds Agent and Auditor only, and every call here requires a bookkeeping role.
"""

from __future__ import annotations

from collections import Counter

import frappe
from frappe import _
from frappe.utils import cint, flt

from agent_tools import bank_queue, business, feeds, register, scope

CHUNK = 500     # names per IN (...) list
PAGE = 200      # register rows per page
MAX_PAGE = 1000

# What a voucher's own document adds to its ledger rows: payee, number, memo, cleared date.
HEADER_FIELDS = {
	"Journal Entry": ["name", "user_remark", "cheque_no", "clearance_date"],
	"Payment Entry": ["name", "party_type", "party", "party_name", "payment_type", "reference_no", "clearance_date",
					  "remarks"],
	"Sales Invoice": ["name", "customer_name", "is_return", "remarks"],
	"Purchase Invoice": ["name", "supplier_name", "is_return", "remarks", "bill_no"],
}
NO_REMARKS = ("No Remarks", "")


def _gate(company: str | None):
	"""A bookkeeping role, and a company the caller may see."""
	frappe.only_for(business.ROLES)
	if not company:
		frappe.throw(_("No company"), frappe.PermissionError)
	scope.require(company)
	frappe.has_permission("Company", "read", company, throw=True)


def _chunks(names, size: int = CHUNK):
	names = list(dict.fromkeys(n for n in names if n))
	for i in range(0, len(names), size):
		yield tuple(names[i:i + size])


def _company(company: str | None) -> str | None:
	"""`company` if given (`_gate` refuses one out of scope), else the caller's default if they may
	see it, else the first they may see."""
	if company:
		return company
	mine = scope.companies()
	company = business.default_company()
	return company if company in mine or not mine else mine[0]


# -- the accounts ---------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def accounts(company: str | None = None) -> dict:
	"""The company's bank and card accounts, for the tabs across the top of the register."""
	frappe.only_for(business.ROLES)
	company = _company(company)
	_gate(company)
	return {"company": company, "companies": list(scope.companies()),
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"accounts": ledgers(company)}


def ledgers(company: str) -> list[dict]:
	"""Every ledger account a company Bank Account points at, then any other bank or cash ledger
	with postings (Undeposited Funds, petty cash). The books' balance is held for cash, owed for a
	card; the bank's balance is the feed's (Plaid), when the account has one."""
	banks = frappe.get_all("Bank Account", {"company": company, "is_company_account": 1, "disabled": 0,
											"account": ("is", "set")},
						   ["name", "account", "account_name", "bank", "mask", "is_credit_card"], order_by="account_name")
	by_ledger: dict[str, list] = {}
	for b in banks:
		by_ledger.setdefault(b.account, []).append(b)
	others = frappe.db.sql("""SELECT a.name FROM `tabAccount` a WHERE a.company=%s AND a.is_group=0 AND a.disabled=0
		AND a.account_type IN ('Bank', 'Cash')
		AND EXISTS (SELECT 1 FROM `tabGL Entry` g WHERE g.account=a.name AND g.is_cancelled=0)
		ORDER BY a.account_name""", company)
	names = list(by_ledger) + [n for (n,) in others if n not in by_ledger]
	if not names:
		return []
	info = {a.name: a for a in frappe.get_all("Account", {"name": ("in", names)},
											  ["name", "account_name", "root_type", "account_type", "account_currency"])}
	books = dict(frappe.db.sql("""SELECT account, SUM(debit) - SUM(credit) FROM `tabGL Entry`
		WHERE is_cancelled=0 AND account IN %s GROUP BY account""", (tuple(names),)))
	waiting = dict(frappe.db.sql("""SELECT bank_account, COUNT(*) FROM `tabBank Transaction`
		WHERE docstatus=1 AND status='Unreconciled' AND bank_account IN %s GROUP BY bank_account""",
								 (tuple(b.name for b in banks) or scope.NONE,)))
	feed = {}
	for r in frappe.get_all("Bank Connection Account", {"parenttype": "Bank Connection", "company": company,
														"status": feeds.ASSIGNED, "bank_account": ("is", "set")},
							["parent", "bank_account", "mask", "account_type", "balance", "balance_as_of"]):
		r.category = feeds.category({"type": r.account_type})
		r.institution = frappe.db.get_value("Bank Connection", r.parent, "institution_name")
		feed[r.bank_account] = r

	out = []
	for name in names:
		a = info.get(name)
		if not a:
			continue
		owned = by_ledger.get(name, [])
		liability = a.root_type == "Liability"
		held = round(flt(books.get(name)) * (-1 if liability else 1), 2)
		fed = [feed[b.name] for b in owned if b.name in feed]
		bank = round(sum(abs(flt(f.balance)) if f.category == "Credit Card" else flt(f.balance) for f in fed), 2) \
			if fed else None
		kind = ("Credit Card" if liability or any(b.is_credit_card for b in owned)
				else "Cash" if a.account_type == "Cash" else "Bank")
		out.append({
			"ledger": name, "label": a.account_name, "kind": kind, "currency": a.account_currency,
			"books": held, "bank": bank, "difference": round(held - bank, 2) if bank is not None else None,
			"bank_as_of": max((f.balance_as_of for f in fed if f.balance_as_of), default=None),
			"institution": (fed[0].institution if fed else None) or (owned[0].bank if owned else None),
			"mask": (fed[0].mask if fed else None) or (owned[0].mask if owned else None),
			"to_review": sum(waiting.get(b.name, 0) for b in owned),
			"bank_accounts": [b.name for b in owned],
		})
	rank = {"Bank": 0, "Credit Card": 1, "Cash": 2}
	out.sort(key=lambda r: (not r["bank_accounts"], rank.get(r["kind"], 3)))
	return out


# -- the register ---------------------------------------------------------------------------


def _range(column: str, from_date, to_date) -> str:
	sql = ""
	if from_date:
		sql += f" AND {column} >= %(from_date)s"
	if to_date:
		sql += f" AND {column} <= %(to_date)s"
	return sql


def _headers(keys) -> dict[tuple, dict]:
	"""{(voucher type, name): the fields of its document that say who, what number and what for}."""
	by_type: dict[str, list] = {}
	for voucher_type, name in keys:
		by_type.setdefault(voucher_type, []).append(name)
	out = {}
	for voucher_type, names in by_type.items():
		fields = HEADER_FIELDS.get(voucher_type)
		if not fields:
			continue
		if frappe.db.has_column(voucher_type, "qbo_ref"):
			fields = fields + ["qbo_ref"]
		for chunk in _chunks(names):
			for h in frappe.get_all(voucher_type, {"name": ("in", chunk)}, fields):
				out[(voucher_type, h.name)] = h
	return out


def describe(voucher_type: str, head: dict, others: list[dict], own_remarks: str | None = None) -> dict:
	"""{payee, number, memo} for a voucher, from its document and its ledger rows."""
	said = _describe(voucher_type, head, others, own_remarks)
	said["number"] = register.doc_number(said["number"])
	return said


def _describe(voucher_type: str, head: dict, others: list[dict], own_remarks: str | None = None) -> dict:
	"""See `describe`.

	`others`: its rows on the other accounts; `own_remarks`: the remarks of its row on the account
	being read (a journal entry's line memo there is usually the payee or the bank's description)."""
	party = next((r.get("party") for r in others if r.get("party")), None)
	if voucher_type == "Payment Entry":
		parsed = register.parse_remark(head.get("remarks"))
		memo = parsed["memo"] if parsed["kind"] else None
		if not parsed["kind"] and not str(head.get("remarks") or "").startswith("Amount "):
			memo = head.get("remarks") or None
		return {"payee": head.get("party_name") or head.get("party") or party,
				"number": head.get("reference_no") or parsed["number"], "memo": memo}
	if voucher_type in ("Sales Invoice", "Purchase Invoice"):
		remarks = head.get("remarks") if head.get("remarks") not in NO_REMARKS else None
		parsed = register.parse_remark(remarks)
		return {"payee": head.get("customer_name") or head.get("supplier_name") or party,
				"number": head.get("bill_no") or parsed["number"], "memo": parsed["memo"]}
	parsed = register.parse_remark(head.get("user_remark"))
	own = register.clean_memo(own_remarks)
	payee = party or parsed["payee"] or own
	memo = parsed["memo"]
	if memo and memo == payee:
		memo = None
	memo = memo or register.clean_memo(*(r.get("remarks") for r in others))
	cheque = register.doc_number(head.get("cheque_no"))
	return {"payee": payee, "number": cheque or parsed["number"], "memo": memo if memo != cheque else None}


def _category(others: list[dict]) -> tuple[str | None, list[str]]:
	"""The other side: one account's name, or "Split" when it is several."""
	names = list(dict.fromkeys(r["account_name"] for r in others if flt(r.get("amount"))))
	if not names:
		names = list(dict.fromkeys(r["account_name"] for r in others))
	if len(names) > 1:
		return _("Split"), names
	return (names[0] if names else None), names


def _proposals(names) -> dict[str, dict]:
	"""{bank line: its pending proposal}, with what the proposal would post where the caller may read
	proposals (Accounts Manager); an Accounts User sees only that one is waiting."""
	from agent_tools.tools import open_proposals

	pending: dict[str, str] = {}
	for chunk in _chunks(names):
		pending.update(open_proposals(list(chunk)))
	if not pending:
		return {}
	detail = {}
	if frappe.has_permission("Agent Proposal", "read"):
		for chunk in _chunks(pending.values()):
			for p in frappe.db.sql("""SELECT p.name, p.summary, p.proposal_type, p.account, a.account_name
				FROM `tabAgent Proposal` p LEFT JOIN `tabAccount` a ON a.name=p.account WHERE p.name IN %s""",
								   (chunk,), as_dict=True):
				detail[p.name] = p
	return {line: detail.get(name) or {"name": name} for line, name in pending.items()}


@frappe.whitelist(methods=["GET"])
def register_rows(account: str, from_date: str | None = None, to_date: str | None = None, status: str | None = None,
				  search: str | None = None, start: int = 0, limit: int = PAGE) -> dict:
	"""One account's register, newest first: entries in the books with a running balance, and bank
	lines not yet in the books. `status` and `search` narrow what is returned; the balance is always
	the account's, after each entry."""
	frappe.only_for(business.ROLES)
	a = frappe.db.get_value("Account", account, ["name", "company", "root_type", "account_type", "account_name",
												 "account_currency"], as_dict=True)
	if not a:
		frappe.throw(_("No account {0}").format(account), frappe.DoesNotExistError)
	_gate(a.company)
	frappe.has_permission("Account", "read", account, throw=True)
	if status and status not in register.STATUSES + ("all", "books", "bank", "open"):
		frappe.throw(_("Unknown status {0}").format(status))
	args = {"account": account, "from_date": from_date or None, "to_date": to_date or None}
	liability = a.root_type == "Liability"
	banks = frappe.get_all("Bank Account", {"account": account, "company": a.company, "is_company_account": 1},
						   pluck="name")

	opening = flt(frappe.db.sql("""SELECT SUM(debit) - SUM(credit) FROM `tabGL Entry`
		WHERE account=%(account)s AND is_cancelled=0 AND posting_date < %(from_date)s""", args)[0][0]) \
		if args["from_date"] else 0.0
	entries = frappe.db.sql(f"""SELECT voucher_type, voucher_no, posting_date, ROUND(SUM(debit) - SUM(credit), 2) AS amount,
			MIN(creation) AS seq, GROUP_CONCAT(NULLIF(remarks, '') SEPARATOR '\n') AS remarks
		FROM `tabGL Entry` WHERE account=%(account)s AND is_cancelled=0 {_range("posting_date", from_date, to_date)}
		GROUP BY voucher_type, voucher_no, posting_date""", args, as_dict=True)
	keys = [(e.voucher_type, e.voucher_no) for e in entries]

	others: dict[tuple, list] = {}
	for chunk in _chunks(e.voucher_no for e in entries):
		for r in frappe.db.sql("""SELECT g.voucher_type, g.voucher_no, g.account, a.account_name, a.root_type,
				a.account_type, g.party_type, g.party, ROUND(SUM(g.debit) - SUM(g.credit), 2) AS amount,
				GROUP_CONCAT(NULLIF(g.remarks, '') SEPARATOR '\n') AS remarks
			FROM `tabGL Entry` g JOIN `tabAccount` a ON a.name=g.account
			WHERE g.voucher_no IN %(nos)s AND g.is_cancelled=0 AND g.account != %(account)s
			GROUP BY g.voucher_type, g.voucher_no, g.account, g.party_type, g.party""",
							   {"nos": chunk, "account": account}, as_dict=True):
			others.setdefault((r.voucher_type, r.voucher_no), []).append(r)
	heads = _headers(keys)

	tied: dict[tuple, dict] = {}
	lines, feed_start = [], None
	if banks:
		feed_start = frappe.db.sql("""SELECT MIN(date) FROM `tabBank Transaction`
			WHERE bank_account IN %s AND docstatus=1""", (tuple(banks),))[0][0]
		for chunk in _chunks(e.voucher_no for e in entries):
			for p in frappe.db.sql("""SELECT p.payment_document, p.payment_entry, bt.name, bt.status
				FROM `tabBank Transaction Payments` p JOIN `tabBank Transaction` bt ON bt.name=p.parent
				WHERE bt.bank_account IN %(banks)s AND bt.docstatus=1 AND p.payment_entry IN %(nos)s""",
								   {"banks": tuple(banks), "nos": chunk}, as_dict=True):
				tied.setdefault((p.payment_document, p.payment_entry), {})[p.name] = p.status
		state = (f"`{bank_queue.FIELD}` AS queue_state, `{bank_queue.REASON}` AS queue_reason" if bank_queue.installed()
				 else "NULL AS queue_state, NULL AS queue_reason")
		lines = frappe.db.sql(f"""SELECT name, date, deposit, withdrawal, description, bank_party_name, reference_number,
				allocated_amount, unallocated_amount, creation, {state}
			FROM `tabBank Transaction` WHERE bank_account IN %(banks)s AND docstatus=1 AND status='Unreconciled'
				{_range("date", from_date, to_date)}""", {**args, "banks": tuple(banks)}, as_dict=True)

	rows = []
	me = {"account": account, "root_type": a.root_type, "account_type": a.account_type}
	for e in entries:
		key = (e.voucher_type, e.voucher_no)
		head, other = heads.get(key) or {}, others.get(key, [])
		said = describe(e.voucher_type, head, other, e.remarks)
		category, split = _category(other)
		lines_of = tied.get(key, {})
		spent, received = register.spent_received(e.amount)
		rows.append({
			"in_books": 1, "date": e.posting_date, "seq": str(e.seq or ""),
			"kind": register.kind_of(e.voucher_type, head.get("qbo_ref"), head.get("user_remark"),
									 [{**me, "amount": e.amount}] + other, head.get("payment_type"),
									 head.get("party_type"), bool(head.get("is_return"))),
			**said, "category": category, "split": split if len(split) > 1 else None,
			"spent": spent, "received": received, "amount": flt(e.amount),
			"status": register.books_status(lines_of.values(), bool(head.get("clearance_date")), e.posting_date,
											feed_start),
			"voucher_type": e.voucher_type, "voucher_no": e.voucher_no,
			"bank_line": next(iter(lines_of), None),
		})
	proposals = _proposals(l.name for l in lines)
	for l in lines:
		sign = 1 if flt(l.deposit) >= flt(l.withdrawal) else -1
		amount = sign * (flt(l.unallocated_amount) if flt(l.allocated_amount) else abs(flt(l.deposit) - flt(l.withdrawal)))
		spent, received = register.spent_received(amount)
		p = proposals.get(l.name)
		rows.append({
			"in_books": 0, "date": l.date, "seq": str(l.creation or ""), "kind": _("Bank line"),
			"payee": l.bank_party_name or l.description, "description": l.description,
			"memo": l.description if l.bank_party_name else (_("Rest of a partly matched line") if flt(l.allocated_amount) else None),
			"number": l.reference_number,
			"category": (p or {}).get("account_name"), "proposal": (p or {}).get("name"),
			"proposal_summary": (p or {}).get("summary"),
			"spent": spent, "received": received, "amount": amount,
			"status": register.line_status(l.queue_state, bool(p)), "reason": l.queue_reason,
			"voucher_type": "Bank Transaction", "voucher_no": l.name, "bank_line": l.name,
		})

	rows = register.order(rows)
	closing = register.with_balances(rows, opening, liability)
	rows.reverse()
	shown = [r for r in rows if register.wanted(r, status) and register.matches(r, search)]
	start, limit = max(cint(start), 0), min(max(cint(limit) or PAGE, 1), MAX_PAGE)
	return {
		"account": {"ledger": account, "label": a.account_name, "company": a.company, "liability": liability,
					"currency": a.account_currency, "bank_accounts": banks},
		"from_date": args["from_date"], "to_date": args["to_date"], "feed_start": feed_start,
		"opening": round(-opening if liability else opening, 2), "closing": closing,
		"counts": dict(Counter(r["status"] for r in rows)), "total": len(shown), "start": start,
		"rows": shown[start:start + limit],
	}


# -- one transaction ------------------------------------------------------------------------


def _attachments(pairs) -> list[dict]:
	out = []
	for doctype, name in pairs:
		out += frappe.get_all("File", {"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0},
							  ["name", "file_name", "file_url", "is_private", "creation"], order_by="creation")
	return out


def _ledger_rows(voucher_type: str, voucher_no: str, cancelled: bool) -> list[dict]:
	"""A voucher's ledger rows; for a cancelled one, the rows it had (the reversals left out)."""
	rows = frappe.db.sql("""SELECT g.account, a.account_name, a.root_type, a.account_type, g.party_type, g.party,
			g.debit, g.credit, ROUND(g.debit - g.credit, 2) AS amount, g.remarks
		FROM `tabGL Entry` g JOIN `tabAccount` a ON a.name=g.account
		WHERE g.voucher_type=%s AND g.voucher_no=%s AND g.is_cancelled=%s ORDER BY g.creation, g.name""",
						 (voucher_type, voucher_no, 1 if cancelled else 0), as_dict=True)
	if cancelled:
		rows = [r for r in rows if not str(r.remarks or "").startswith("On cancellation of")]
	return rows


def _tied_lines(voucher_type: str, voucher_no: str) -> list[dict]:
	return frappe.db.sql("""SELECT bt.name, bt.date, bt.description, bt.bank_party_name, bt.deposit, bt.withdrawal,
			bt.status, bt.bank_account, ba.account AS ledger, p.allocated_amount
		FROM `tabBank Transaction Payments` p JOIN `tabBank Transaction` bt ON bt.name=p.parent
		LEFT JOIN `tabBank Account` ba ON ba.name=bt.bank_account
		WHERE p.payment_document=%s AND p.payment_entry=%s AND bt.docstatus=1 ORDER BY bt.date""",
						 (voucher_type, voucher_no), as_dict=True)


@frappe.whitelist(methods=["GET"])
def transaction(voucher_type: str, voucher_no: str) -> dict:
	"""A voucher, or a bank line, read as a transaction (see the module docstring)."""
	frappe.only_for(business.ROLES)
	if voucher_type == "Bank Transaction":
		return bank_line(voucher_no)
	# Something that posts to the ledger: one of the usual vouchers, or anything with ledger rows.
	if voucher_type not in HEADER_FIELDS and not frappe.db.exists("GL Entry", {"voucher_type": voucher_type,
																			   "voucher_no": voucher_no}):
		frappe.throw(_("{0} isn't a transaction").format(voucher_type))
	if not frappe.db.exists(voucher_type, voucher_no):
		frappe.throw(_("{0} {1} not found").format(_(voucher_type), voucher_no), frappe.DoesNotExistError)
	doc = frappe.get_doc(voucher_type, voucher_no)
	_gate(doc.get("company"))
	doc.check_permission("read")

	cancelled = doc.docstatus == 2
	rows = _ledger_rows(voucher_type, voucher_no, cancelled)
	head = {f: doc.get(f) for f in HEADER_FIELDS.get(voucher_type, []) + ["qbo_ref"]}
	kind = register.kind_of(voucher_type, head.get("qbo_ref"), head.get("user_remark"), rows, head.get("payment_type"),
							head.get("party_type"), bool(head.get("is_return")))

	by_account: dict[str, dict] = {}
	for r in rows:
		got = by_account.setdefault(r.account, frappe._dict({**r, "amount": 0.0}))
		got["amount"] = round(got["amount"] + flt(r.amount), 2)
	banks = [r for r in by_account.values() if register.is_bank(r)]
	parties = [r for r in by_account.values() if r.account_type in ("Receivable", "Payable")]
	transfer = kind in ("Transfer", "Credit Card Payment")
	anchor = None
	if not transfer and banks and len(by_account) > 1:
		# The account the money moved through: a bank over a cash account (Undeposited Funds), then the
		# larger amount (a deposit with cash back touches a second bank account).
		anchor = max(banks, key=lambda b: (b.account_type == "Bank", abs(b["amount"])))
	elif not transfer and len(parties) == 1 and not banks:
		anchor = parties[0]

	tied = _tied_lines(voucher_type, voucher_no)
	said = describe(voucher_type, head, [r for r in rows if not anchor or r.account != anchor["account"]],
					"\n".join(r.remarks or "" for r in rows if anchor and r.account == anchor["account"]))
	if not said["payee"] and tied:
		said["payee"] = tied[0].bank_party_name or tied[0].description

	def memo_of(r):  # a payment entry's ledger remarks are ERPNext's own summary, not a memo
		return None if voucher_type == "Payment Entry" else register.clean_memo(r.remarks)

	lines, total = [], 0.0
	if anchor:
		flip = 1 if anchor["amount"] < 0 else -1  # money out: the other side's debits are the amounts
		for r in rows:
			if r.account != anchor["account"]:
				lines.append({"account": r.account, "account_name": r.account_name, "party": r.party,
							  "description": memo_of(r), "amount": round(flt(r.amount) * flip, 2)})
		total = abs(anchor["amount"])
	else:
		for r in rows:
			lines.append({"account": r.account, "account_name": r.account_name, "party": r.party,
						  "description": memo_of(r), "debit": flt(r.debit), "credit": flt(r.credit)})
		total = round(sum(flt(r.debit) for r in rows), 2)

	if tied:
		reconciled = register.RECONCILED if all(t.status == "Reconciled" for t in tied) else register.MATCHED
	else:
		reconciled = register.MATCHED if head.get("clearance_date") else None

	extra = {}
	if voucher_type in ("Sales Invoice", "Purchase Invoice"):
		extra = {"due_date": doc.get("due_date"), "grand_total": flt(doc.get("grand_total")),
				 "outstanding": flt(doc.get("outstanding_amount")), "doc_status": doc.get("status"),
				 "items": [{"item": i.item_name or i.item_code, "description": i.description, "qty": flt(i.qty),
							"rate": flt(i.rate), "amount": flt(i.amount)} for i in doc.get("items") or []]}
	elif voucher_type == "Payment Entry":
		extra = {"applied_to": [{"doctype": r.reference_doctype, "name": r.reference_name,
								 "amount": flt(r.allocated_amount)} for r in doc.get("references") or []]}

	proposals = []
	if frappe.has_permission("Agent Proposal", "read"):
		proposals = frappe.get_all("Agent Proposal", {"result_doctype": voucher_type, "result_name": voucher_no},
								   ["name", "status", "summary", "proposal_type", "proposed_by", "source", "reviewed_by",
									"reviewed_on"], order_by="creation")
	return {
		"voucher_type": voucher_type, "voucher_no": voucher_no, "kind": kind, "company": doc.company,
		"currency": frappe.get_cached_value("Company", doc.company, "default_currency"),
		"date": doc.get("posting_date") or doc.get("transaction_date"), "docstatus": doc.docstatus,
		"qbo_ref": head.get("qbo_ref"), **said,
		"account": anchor and {"account": anchor["account"], "account_name": anchor["account_name"],
							   "kind": "Credit Card" if register.is_card(anchor) else anchor["account_type"],
							   "direction": "out" if anchor["amount"] < 0 else "in"},
		"from": [{"account": b["account"], "account_name": b["account_name"]} for b in banks if b["amount"] < 0] if transfer else [],
		"to": [{"account": b["account"], "account_name": b["account_name"]} for b in banks if b["amount"] > 0] if transfer else [],
		"total": total, "lines": lines, "split": not anchor,
		"bank_lines": [{**t, "amount": flt(t.deposit) - flt(t.withdrawal)} for t in tied], "reconciled": reconciled,
		"clearance_date": head.get("clearance_date"),
		"attachments": _attachments([(voucher_type, voucher_no)] + [("Bank Transaction", t.name) for t in tied]),
		"proposals": proposals, "owner": doc.owner, "creation": doc.creation, **extra,
	}


def bank_line(name: str) -> dict:
	"""A bank line as a transaction: what the bank said, where it stands, what it was matched to and
	what the agent proposes for it."""
	if not frappe.db.exists("Bank Transaction", name):
		frappe.throw(_("Bank line {0} not found").format(name), frappe.DoesNotExistError)
	doc = frappe.get_doc("Bank Transaction", name)
	_gate(doc.company)
	doc.check_permission("read")
	ledger = frappe.db.get_value("Bank Account", doc.bank_account, "account")
	amount = round(flt(doc.deposit) - flt(doc.withdrawal), 2)
	p = _proposals([name]).get(name)
	if p and p.get("summary") is not None:
		p.update(frappe.db.get_value("Agent Proposal", p["name"], ["confidence", "rationale", "tier"], as_dict=True) or {})
	queue = doc.get(bank_queue.FIELD) if bank_queue.installed() else None
	payments = [{"voucher_type": r.payment_document, "voucher_no": r.payment_entry, "amount": flt(r.allocated_amount)}
				for r in doc.get("payment_entries") or []]
	status = (register.RECONCILED if doc.status == "Reconciled" else register.MATCHED if payments
			  else register.line_status(queue, bool(p)))
	return {
		"voucher_type": "Bank Transaction", "voucher_no": name, "kind": _("Bank line"), "is_bank_line": 1,
		"company": doc.company, "currency": doc.currency or frappe.get_cached_value("Company", doc.company, "default_currency"),
		"date": doc.date, "docstatus": doc.docstatus, "payee": doc.bank_party_name, "description": doc.description,
		"number": doc.reference_number, "memo": None,
		"account": ledger and {"account": ledger, "account_name": frappe.get_cached_value("Account", ledger, "account_name"),
							   "kind": "Credit Card" if frappe.get_cached_value("Account", ledger, "root_type") == "Liability" else "Bank",
							   "direction": "in" if amount > 0 else "out"},
		"bank_account": doc.bank_account, "total": abs(amount), "amount": amount, "lines": [], "split": False,
		"status": status, "bank_status": doc.status, "queue_state": queue,
		"queue_reason": doc.get(bank_queue.REASON) if bank_queue.installed() else None,
		"allocated": flt(doc.allocated_amount), "unallocated": flt(doc.unallocated_amount),
		"proposal": p, "payments": payments,
		"attachments": _attachments([("Bank Transaction", name)]), "owner": doc.owner, "creation": doc.creation,
	}
