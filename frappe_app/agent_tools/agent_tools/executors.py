"""What each proposal type checks when proposed, and does when approved.

`prepare` runs as the agent, when the proposal is created: it validates the payload and returns
the preview a person approves. `apply` runs as the approver, through ERPNext's own APIs and with
the approver's permissions, so approval can never do more than that person could do by hand.
"""

import json

import frappe
from frappe import _

from agent_tools import logic, payees

EXECUTORS = {}


def executor(proposal_type):
	def register(cls):
		EXECUTORS[proposal_type] = cls()
		return cls

	return register


def get(proposal_type):
	if proposal_type not in EXECUTORS:
		frappe.throw(_("Unknown proposal type {0}").format(proposal_type))
	return EXECUTORS[proposal_type]


def fail(message):
	frappe.throw(message, title=_("Invalid proposal"))


def bank_transaction(doc, name):
	txn = frappe.db.get_value(
		"Bank Transaction", name,
		["name", "docstatus", "date", "deposit", "withdrawal", "unallocated_amount", "bank_account",
		 "description", "reference_number", "company"],
		as_dict=True,
	)
	if not txn or txn.docstatus != 1:
		fail(_("Bank Transaction {0} doesn't exist or isn't submitted").format(name))
	bank = frappe.db.get_value("Bank Account", txn.bank_account, ["account", "is_credit_card"], as_dict=True)
	if not bank or not bank.account:
		fail(_("Bank Account {0} has no ledger account").format(txn.bank_account))
	doc.bank_transaction, doc.company = txn.name, txn.company
	return txn, bank


def check_account(account, company):
	acc = frappe.db.get_value("Account", account, ["company", "is_group", "disabled"], as_dict=True)
	if not acc or acc.company != company:
		fail(_("Account {0} doesn't exist in {1}").format(account, company))
	if acc.is_group or acc.disabled:
		fail(_("Account {0} is a group or disabled; post to a leaf account").format(account))


def check_party(row):
	if row.get("party") and not frappe.db.exists(row["party_type"], row["party"]):
		fail(_("{0} {1} doesn't exist").format(row["party_type"], row["party"]))


def label(account):
	"""An account the way a bookkeeper reads it: "64000 - Advertising", without the company suffix."""
	acc = frappe.db.get_value("Account", account, ["account_name", "account_number"], as_dict=True)
	if not acc:
		return account
	return f"{acc.account_number} - {acc.account_name}" if acc.account_number else acc.account_name


def show(doc, decision, txn=None, account=None, description=None, amount=None, date=None):
	"""The columns a reviewer scans: when, what, how much, and what the agent decided."""
	if txn:
		withdrawal = logic.money(txn.withdrawal) > 0
		date, description = txn.date, txn.description
		amount = -logic.money(txn.withdrawal) if withdrawal else logic.money(txn.deposit)
	doc.transaction_date, doc.description, doc.amount = date, (description or "")[:140] or None, amount or 0
	doc.decision, doc.account = decision[:140], account


def rate(doc, score, reasons, uses_total=None, **evidence):
	"""The server's confidence: same evidence, same score. The agent's flags can only lower the tier."""
	flags = getattr(doc, "agent_flags", []) or []
	doc.confidence = score
	doc.tier = logic.tier(score, flags, uses_total)
	doc.evidence = json.dumps({"version": logic.SCORE_VERSION, "score": score, "reasons": reasons, "flags": flags,
							   **evidence}, indent=1, default=str)


def direction(txn):
	return "Out" if logic.money(txn.withdrawal) > 0 else "In"


def find_mirrors(txn, days=5):
	"""The other side of a transfer: the opposite amount in another of the company's accounts, within `days`."""
	from frappe.utils import add_days

	out = logic.money(txn.withdrawal) > 0
	amount = logic.money(txn.unallocated_amount)
	return frappe.get_all("Bank Transaction", filters={
		"company": txn.company, "docstatus": 1, "status": "Unreconciled",
		"bank_account": ["!=", txn.bank_account],
		"deposit" if out else "withdrawal": amount,
		"date": ["between", [add_days(txn.date, -days), add_days(txn.date, days)]],
	}, fields=["name", "bank_account", "date", "description"])


def possible_duplicate(txn, bank_gl, days=7):
	"""A payment already booked for this payee and amount, through another of the company's bank or card
	accounts, within `days`: the bank line may be the same purchase, paid a different way."""
	from frappe.utils import add_days

	words = logic.tokens(txn.description)
	amount = logic.money(txn.unallocated_amount)
	out = logic.money(txn.withdrawal) > 0
	rows = frappe.db.sql(
		f"""SELECT jea.parent, jea.account, jea.user_remark, je.posting_date
			FROM `tabJournal Entry Account` jea JOIN `tabJournal Entry` je ON je.name = jea.parent
			JOIN `tabAccount` acc ON acc.name = jea.account
			WHERE je.docstatus = 1 AND je.company = %(company)s AND acc.account_type IN ('Bank', 'Cash')
			AND jea.account != %(bank)s AND jea.{'credit' if out else 'debit'} = %(amount)s
			AND je.posting_date BETWEEN %(start)s AND %(end)s""",
		{"company": txn.company, "bank": bank_gl, "amount": amount,
		 "start": add_days(txn.date, -days), "end": add_days(txn.date, days)}, as_dict=True)
	for r in rows:
		if logic.payee_strength(logic.payee_key(r.user_remark or ""), words) >= 0.66:
			return f"{r.parent} already books {amount:,.2f} to this payee through {label(r.account)} on {r.posting_date}"
	return None


def guard(fn):
	"""Turn bookkeeping errors from logic.py into Frappe validation errors."""
	try:
		return fn()
	except logic.ProposalError as e:
		fail(str(e))


@executor("Categorize Bank Transaction")
class Categorize:
	"""payload: {bank_transaction, account, party_type?, party?, user_remark?} or {bank_transaction, splits: [...]}"""

	def rows(self, doc, payload):
		txn, bank = bank_transaction(doc, payload.get("bank_transaction"))
		rows = guard(lambda: logic.bank_entry_rows(txn, bank.account, logic.splits_from(payload)))
		for row in rows[1:]:
			check_account(row["account"], txn.company)
			check_party(row)
		return txn, bank, rows

	def score(self, doc, txn, lines, payload):
		dup = possible_duplicate(txn, frappe.db.get_value("Bank Account", txn.bank_account, "account"))
		if dup and "possible_duplicate" not in (doc.agent_flags or []):
			doc.agent_flags = list(doc.agent_flags or []) + ["possible_duplicate"]
		self._duplicate = dup
		if payload.get("rule"):
			rule = frappe.get_doc("Bank Transaction Rule", payload["rule"])
			if not rule.evaluate_rule(txn) or rule.account != lines[0]["account"]:
				fail(_("Bank rule {0} doesn't apply to this transaction and account").format(rule.name))
			return rate(doc, 95, [f"your bank rule \"{rule.rule_name}\""] + ([dup] if dup else []), rule=rule.name)
		h = payees.history(txn.company, txn.description, direction(txn), as_of=str(txn.date))
		used = {a["account"]: a for a in h["accounts"]}
		scores = []
		for line in lines:
			a = used.get(line["account"], {})
			scores.append(logic.score_categorization(
				a.get("uses", 0), h["uses_total"], h["strength"], logic.money(line.get("debit") or line.get("credit")),
				a.get("amounts", []), a.get("days_since_last")))
		score, reasons = min(scores, key=lambda s: s[0])
		if len(lines) > 1:
			score, reasons = min(score, 85), reasons + ["split across accounts"]
		if dup:
			reasons = reasons + [dup]
		history = [{k: a[k] for k in ("account", "uses", "share", "amount_median", "last_used")} for a in h["accounts"][:5]]
		rate(doc, score, reasons, h["uses_total"], payees=h["payees"], history=history)
		return h

	def prepare(self, doc, payload):
		txn, _bank, rows = self.rows(doc, payload)
		lines = rows[1:]
		self.score(doc, txn, lines, payload)
		if len(lines) == 1:
			party = f" · {lines[0]['party']}" if lines[0].get("party") else ""
			show(doc, f"{label(lines[0]['account'])}{party}", txn, account=lines[0]["account"])
		else:
			split = ", ".join(f"{label(r['account'])} {logic.money(r.get('debit') or r.get('credit')):,.2f}" for r in lines)
			show(doc, f"Split: {split}", txn)
		return (f"Create a bank entry and reconcile it.\n{logic.describe_bank_transaction(txn)}\n\n"
				f"{logic.describe_rows(rows)}")

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			create_bank_entry_and_reconcile,
		)

		txn, bank, rows = self.rows(doc, payload)
		# Name the payee on the bank line, so the payee index learns from this approval.
		h = payees.history(txn.company, txn.description, direction(txn))
		rows[0]["user_remark"] = (h["payees"][0] if len(h["payees"]) == 1 else txn.description)[:140]
		result = create_bank_entry_and_reconcile(
			bank_transaction_name=txn.name,
			cheque_date=txn.date,
			posting_date=txn.date,
			cheque_no=(txn.reference_number or txn.description or txn.name)[:140],
			entries=rows,
			user_remark=payload.get("user_remark") or txn.description,
			voucher_type="Credit Card Entry" if bank.is_credit_card else "Bank Entry",
		)
		return "Journal Entry", result["journal_entry"].name


def matched_as(voucher, bank_gl):
	"""What an existing voucher already says: a payment's party, or the other side of a journal entry."""
	if voucher["payment_doctype"] == "Payment Entry":
		return frappe.db.get_value("Payment Entry", voucher["payment_name"], "party")
	if voucher["payment_doctype"] == "Journal Entry":
		other = frappe.get_all("Journal Entry Account", filters={"parent": voucher["payment_name"], "account": ["!=", bank_gl]},
							   pluck="account", limit=1)
		return label(other[0]) if other else None
	return None


INVOICE_HINT = {
	"Sales Invoice": "To record a customer payment against it, use propose_payment.",
	"Purchase Invoice": "To record paying it, use propose_payment.",
}


def voucher_allocable(txn, bank_gl: str, doctype: str, name: str) -> float:
	"""How much of a voucher can still be matched to this bank line, from the ledger, the way ERPNext's
	own reconciliation computes it (bank_transaction.get_clearance_details): the voucher's live GL entries
	on this line's bank account, less what other bank lines already have allocated against it. Refuses,
	with what to do instead, when ERPNext would refuse at approval, or when the money moves the other way."""
	from erpnext.accounts.doctype.bank_transaction.bank_transaction import get_total_allocated_amount

	if doctype == "Bank Transaction":
		other = frappe.db.get_value("Bank Transaction", name, ["bank_account", "unallocated_amount", "deposit", "docstatus"],
									as_dict=True)
		if not other or other.docstatus != 1:
			fail(_("Bank Transaction {0} doesn't exist or isn't submitted").format(name))
		if frappe.db.get_value("Bank Account", other.bank_account, "account") != bank_gl:
			fail(_("Bank Transaction {0} is in another bank account than {1}").format(name, label(bank_gl)))
		if logic.money(other.unallocated_amount) <= 0:
			fail(_("Bank Transaction {0} is already fully reconciled").format(name))
		return logic.money(other.unallocated_amount)

	net = frappe.db.sql(
		"""SELECT SUM(debit_in_account_currency - credit_in_account_currency), COUNT(*) FROM `tabGL Entry`
			WHERE voucher_type = %s AND voucher_no = %s AND account = %s AND is_cancelled = 0""",
		(doctype, name, bank_gl))[0]
	if not net[1]:
		fail(_("{0} {1} doesn't post to {2}, so it can't be matched to this bank line. {3}").format(
			doctype, name, label(bank_gl), INVOICE_HINT.get(doctype, "")).strip())
	signed = logic.money(net[0])
	deposit = logic.money(txn.deposit) > 0
	if signed == 0:
		fail(_("{0} {1} nets to zero on {2}").format(doctype, name, label(bank_gl)))
	if (signed > 0) != deposit:
		fail(_("{0} {1} moves money {2} {3}, but this bank line is a {4}").format(
			doctype, name, "into" if signed > 0 else "out of", label(bank_gl), "deposit" if deposit else "withdrawal"))
	taken = (get_total_allocated_amount([(doctype, name)]).get((doctype, name)) or {}).get(bank_gl) or {}
	allocable = logic.money(abs(signed) - logic.money(taken.get("total")))
	if allocable <= 0:
		lines = frappe.get_all("Bank Transaction Payments", filters={"payment_document": doctype, "payment_entry": name,
																	 "parenttype": "Bank Transaction"}, pluck="parent")
		fail(_("{0} {1} is already reconciled against {2}").format(doctype, name, ", ".join(sorted(set(lines))) or _("other bank lines")))
	return allocable


@executor("Match Bank Transaction")
class Match:
	"""payload: {bank_transaction, vouchers: [{payment_doctype, payment_name, amount}]}"""

	def check(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			get_reconcilable_doctypes,
		)

		txn, _bank = bank_transaction(doc, payload.get("bank_transaction"))
		vouchers = payload.get("vouchers") or []
		if not vouchers:
			fail(_("Name at least one voucher to match"))
		allowed = get_reconcilable_doctypes()
		bank_gl = frappe.db.get_value("Bank Account", txn.bank_account, "account")
		remaining = logic.money(txn.unallocated_amount)
		seen = set()
		for v in vouchers:
			if v.get("payment_doctype") not in allowed:
				fail(_("{0} can't be matched to a bank transaction").format(v.get("payment_doctype")))
			if frappe.db.get_value(v["payment_doctype"], v.get("payment_name"), "docstatus") != 1:
				fail(_("{0} {1} doesn't exist or isn't submitted").format(v["payment_doctype"], v.get("payment_name")))
			if (v["payment_doctype"], v["payment_name"]) in seen:
				fail(_("{0} {1} is named twice").format(v["payment_doctype"], v["payment_name"]))
			seen.add((v["payment_doctype"], v["payment_name"]))
			if remaining <= 0:
				fail(_("The vouchers before {0} already cover this bank line").format(v["payment_name"]))
			# The amount is the ledger's, not the payload's: what ERPNext will allocate on approval.
			v["amount"] = min(voucher_allocable(txn, bank_gl, v["payment_doctype"], v["payment_name"]), remaining)
			remaining = logic.money(remaining - v["amount"])
		return txn, vouchers

	def score(self, doc, txn, vouchers, bank):
		from frappe.utils import date_diff

		from agent_tools.tools import exact_candidates

		words = logic.tokens(txn.description)
		same_amount = len(exact_candidates(txn.name))
		scores = []
		for v in vouchers:
			if v["payment_doctype"] == "Payment Entry":
				pe = frappe.db.get_value("Payment Entry", v["payment_name"], ["reference_no", "party", "posting_date"], as_dict=True)
				ref, payee, posted = pe.reference_no, pe.party, pe.posting_date
			elif v["payment_doctype"] == "Journal Entry":
				je = frappe.db.get_value("Journal Entry", v["payment_name"], ["cheque_no", "posting_date"], as_dict=True)
				remark = frappe.db.get_value("Journal Entry Account", {"parent": v["payment_name"], "account": bank}, "user_remark")
				ref, payee, posted = je.cheque_no, remark, je.posting_date
			else:
				ref, payee, posted = None, None, txn.date
			named = logic.payee_strength(logic.payee_key(payee or ""), words) >= 0.66
			scores.append(logic.score_match(txn.get("reference_number"), ref, named, max(1, same_amount),
											abs(date_diff(txn.date, posted))))
		score, reasons = min(scores, key=lambda s: s[0])
		dup = possible_duplicate(txn, bank)
		if dup:
			doc.agent_flags = list(getattr(doc, "agent_flags", None) or []) + ["possible_duplicate"]
			reasons = reasons + [dup]
		rate(doc, score, reasons, candidates=same_amount)

	def prepare(self, doc, payload):
		txn, vouchers = self.check(doc, payload)
		doc.payload = json.dumps(payload, indent=1, sort_keys=True)  # with the ledger's amounts
		bank = frappe.db.get_value("Bank Account", txn.bank_account, "account")
		self.score(doc, txn, vouchers, bank)
		names = []
		for v in vouchers:
			names.append(f"{v['payment_name']}{f' · {matched_as(v, bank)}' if matched_as(v, bank) else ''}")
		show(doc, "Match " + ", ".join(names), txn)
		lines = "\n".join(f"  {v['payment_doctype']} {v['payment_name']}  {logic.money(v['amount']):,.2f}" for v in vouchers)
		return f"Reconcile against existing vouchers.\n{logic.describe_bank_transaction(txn)}\n\n{lines}"

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers

		txn, vouchers = self.check(doc, payload)
		reconcile_vouchers(txn.name, json.dumps(vouchers))
		return "Bank Transaction", txn.name


INVOICE_PARTY = {"Sales Invoice": ("Customer", "customer", "In"), "Purchase Invoice": ("Supplier", "supplier", "Out")}


def open_invoices(doctype: str, company: str, amount: float) -> list[dict]:
	"""Submitted, unpaid (or part-paid) invoices with exactly this much outstanding."""
	party_type, field, _dir = INVOICE_PARTY[doctype]
	return frappe.get_all(doctype, filters={"company": company, "docstatus": 1, "is_return": 0, "outstanding_amount": amount},
						  fields=["name", field, "posting_date", "outstanding_amount"])


@executor("Record Payment")
class Payment:
	"""payload: {bank_transaction, invoice_doctype: Sales Invoice | Purchase Invoice, invoice, party?, amount?}

	A Payment Entry against the open invoice (Receive for a Sales Invoice, Pay for a Purchase Invoice),
	reconciled to the bank line. `amount` defaults to the smaller of the invoice's outstanding amount and
	the line's unreconciled amount; a part payment is allowed, more than either is not."""

	def check(self, doc, payload):
		txn, bank = bank_transaction(doc, payload.get("bank_transaction"))
		doctype, name = payload.get("invoice_doctype"), payload.get("invoice")
		if doctype not in INVOICE_PARTY:
			fail(_("invoice_doctype is Sales Invoice or Purchase Invoice"))
		party_type, field, direction_needed = INVOICE_PARTY[doctype]
		inv = frappe.db.get_value(doctype, name, ["name", "docstatus", "company", field, "outstanding_amount", "is_return",
												  "posting_date", "currency"], as_dict=True)
		if not inv or inv.docstatus != 1:
			fail(_("{0} {1} doesn't exist or isn't submitted").format(doctype, name))
		if inv.company != txn.company:
			fail(_("{0} {1} belongs to another company").format(doctype, name))
		if inv.is_return or logic.money(inv.outstanding_amount) <= 0:
			fail(_("{0} {1} has nothing outstanding").format(doctype, name))
		if direction(txn) != direction_needed:
			fail(_("A payment of a {0} is money {1}, but this bank line is a {2}").format(
				doctype, "in" if direction_needed == "In" else "out", "deposit" if direction(txn) == "In" else "withdrawal"))
		if payload.get("party") and payload["party"] != inv[field]:
			fail(_("{0} {1} is {2}'s, not {3}'s").format(doctype, name, inv[field], payload["party"]))
		outstanding, open_amount = logic.money(inv.outstanding_amount), logic.money(txn.unallocated_amount)
		amount = logic.money(payload.get("amount")) or min(outstanding, open_amount)
		if amount <= 0:
			fail(_("The amount must be more than zero"))
		if amount > outstanding:
			fail(_("{0:,.2f} is more than the {1:,.2f} outstanding on {2}").format(amount, outstanding, name))
		if amount > open_amount:
			fail(_("{0:,.2f} is more than the {1:,.2f} unreconciled on this bank line").format(amount, open_amount))
		return txn, bank, inv, party_type, inv[field], amount

	def prepare(self, doc, payload):
		from frappe.utils import date_diff

		txn, bank, inv, party_type, party, amount = self.check(doc, payload)
		payload.update(party=party, amount=amount)
		doc.payload = json.dumps(payload, indent=1, sort_keys=True)
		named = logic.payee_strength(logic.payee_key(party), logic.tokens(txn.description)) >= 0.66
		same = len(open_invoices(payload["invoice_doctype"], txn.company, amount))
		score, reasons = logic.score_payment(named, amount == logic.money(inv.outstanding_amount), same,
											 max(0, date_diff(txn.date, inv.posting_date)))
		rate(doc, score, reasons, invoice=inv.name, outstanding=inv.outstanding_amount)
		if doc.tier == "Bulk":
			doc.tier = "Review"  # a payment allocates the party's balance: always one at a time
		kind = "Receive from" if party_type == "Customer" else "Pay"
		show(doc, f"{kind} {party} · {inv.name}", txn)
		part = "" if amount == logic.money(inv.outstanding_amount) else f" (part payment; {inv.outstanding_amount:,.2f} outstanding)"
		return (f"Record a payment and reconcile it.\n{logic.describe_bank_transaction(txn)}\n\n"
				f"  Payment Entry: {'Receive' if party_type == 'Customer' else 'Pay'} {amount:,.2f}, {party_type} {party}, "
				f"{'into' if party_type == 'Customer' else 'out of'} {bank.account}\n"
				f"  against {payload['invoice_doctype']} {inv.name}{part}")

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		txn, bank, inv, _party_type, _party, amount = self.check(doc, payload)
		pe = get_payment_entry(payload["invoice_doctype"], inv.name, party_amount=amount, bank_account=bank.account,
							   reference_date=txn.date)
		pe.posting_date = txn.date
		pe.reference_no = (txn.reference_number or txn.description or txn.name)[:140]
		pe.bank_account = txn.bank_account
		pe.insert()
		pe.submit()
		reconcile_vouchers(txn.name, json.dumps([{"payment_doctype": "Payment Entry", "payment_name": pe.name,
												  "amount": amount}]))
		return "Payment Entry", pe.name


@executor("Internal Transfer")
class Transfer:
	"""payload: {bank_transaction, other_account, mirror_transaction?}"""

	def check(self, doc, payload):
		txn, bank = bank_transaction(doc, payload.get("bank_transaction"))
		other = payload.get("other_account")
		check_account(other or "", txn.company)
		if other == bank.account:
			fail(_("A transfer needs two different accounts"))
		return txn, bank, other

	def prepare(self, doc, payload):
		txn, bank, other = self.check(doc, payload)
		mirrors = [m for m in find_mirrors(txn) if frappe.db.get_value("Bank Account", m.bank_account, "account") == other]
		if payload.get("mirror_transaction") and payload["mirror_transaction"] not in {m.name for m in mirrors}:
			fail(_("{0} isn't the other side of this transfer").format(payload["mirror_transaction"]))
		doc.other_bank_transaction = payload.get("mirror_transaction")
		own = {a: n for a, n in frappe.get_all("Account", filters={"company": txn.company, "account_type": ["in", ["Bank", "Cash"]]},
											   fields=["name", "account_name"], as_list=True)}
		named = other in logic.named_accounts(txn.description, own)
		mirrored = 1 if payload.get("mirror_transaction") else len(mirrors)
		rate(doc, *logic.score_transfer(mirrored, named), kind=logic.looks_like_transfer(txn.description))
		withdrawal = logic.money(txn.withdrawal) > 0
		src, dst = (bank.account, other) if withdrawal else (other, bank.account)
		show(doc, f"Transfer {'to' if withdrawal else 'from'} {label(other)}", txn, account=other)
		mirror = f"\nAlso reconciles {payload['mirror_transaction']}." if payload.get("mirror_transaction") else ""
		return (f"Internal transfer of {logic.money(txn.unallocated_amount):,.2f} from {src} to {dst}.\n"
				f"{logic.describe_bank_transaction(txn)}{mirror}")

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			create_internal_transfer,
		)

		txn, _bank, other = self.check(doc, payload)
		result = create_internal_transfer(
			bank_transaction_name=txn.name,
			posting_date=txn.date,
			reference_date=txn.date,
			reference_no=(txn.reference_number or txn.description or txn.name)[:140],
			paid_from=other,
			paid_to=other,
			mirror_transaction_name=payload.get("mirror_transaction"),
		)
		return "Payment Entry", result["payment_entry"].name


@executor("Journal Entry")
class Journal:
	"""payload: {company, posting_date, user_remark?, accounts: [{account, debit|credit, party_type?, party?}]}"""

	def check(self, doc, payload):
		company = payload.get("company") or doc.company
		if not company or not payload.get("posting_date"):
			fail(_("A journal entry needs a company and a posting_date"))
		rows = [dict(r) for r in payload.get("accounts") or []]
		guard(lambda: logic.check_balanced(rows))
		for r in rows:
			check_account(r["account"], company)
			check_party(r)
		doc.company = company
		return company, rows

	def prepare(self, doc, payload):
		_company, rows = self.check(doc, payload)
		rate(doc, 0, ["a manual journal entry: no history to score"])
		doc.tier = "Review"
		dr = [label(r["account"]) for r in rows if logic.money(r.get("debit"))]
		cr = [label(r["account"]) for r in rows if logic.money(r.get("credit"))]
		show(doc, f"Dr {', '.join(dr)} / Cr {', '.join(cr)}", description=payload.get("user_remark") or doc.summary,
			 amount=logic.money(sum(logic.money(r.get("debit")) for r in rows)), date=payload["posting_date"])
		remark = f"\n{payload['user_remark']}" if payload.get("user_remark") else ""
		return f"Journal entry on {payload['posting_date']}.{remark}\n\n{logic.describe_rows(rows)}"

	def apply(self, doc, payload):
		from erpnext.accounts.utils import get_company_default

		company, rows = self.check(doc, payload)
		cost_center = get_company_default(company, "cost_center")
		je = frappe.get_doc({
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": company,
			"posting_date": payload["posting_date"],
			"user_remark": payload.get("user_remark"),
			"accounts": [
				{
					"account": r["account"],
					"debit_in_account_currency": logic.money(r.get("debit")),
					"credit_in_account_currency": logic.money(r.get("credit")),
					"party_type": r.get("party_type"),
					"party": r.get("party"),
					"cost_center": r.get("cost_center") or cost_center,
				}
				for r in rows
			],
		})
		je.insert()
		je.submit()
		return "Journal Entry", je.name


RULE_FIELDS = ("rule_name", "transaction_type", "min_amount", "max_amount", "rule_description", "classify_as",
			   "account", "party_type", "party", "priority", "company", "bank_entry_type")


@executor("Bank Transaction Rule")
class Rule:
	"""payload: Bank Transaction Rule fields, with description_rules: [{check, value}] and optional accounts."""

	def build(self, doc, payload):
		unknown = set(payload) - set(RULE_FIELDS) - {"description_rules", "accounts", "flags"}
		if unknown:
			fail(_("Unknown fields for a bank rule: {0}").format(", ".join(sorted(unknown))))
		rule = {k: payload[k] for k in RULE_FIELDS if payload.get(k) not in (None, "")}
		rule.setdefault("company", doc.company)
		rule.setdefault("priority", 10)
		rule.setdefault("transaction_type", "Any")
		rule.setdefault("classify_as", "Bank Entry")
		for k in ("rule_name", "company"):
			if not rule.get(k):
				fail(_("A bank rule needs {0}").format(k))
		conditions = payload.get("description_rules") or []
		if not conditions:
			fail(_("A bank rule needs at least one description condition"))
		if rule.get("account"):
			check_account(rule["account"], rule["company"])
		doc.company = rule["company"]
		return {"doctype": "Bank Transaction Rule", **rule, "description_rules": conditions,
				"accounts": payload.get("accounts") or []}

	def prepare(self, doc, payload):
		rule = self.build(doc, payload)
		values = " ".join(c["value"] for c in rule["description_rules"])
		out = "In" if rule["transaction_type"] == "Deposit" else "Out"
		h = payees.history(rule["company"], values, out)
		a = next((x for x in h["accounts"] if x["account"] == rule.get("account")), {})
		score, reasons = logic.score_categorization(a.get("uses", 0), h["uses_total"], h["strength"], 0, [], a.get("days_since_last"))
		rate(doc, score, reasons + ["a rule applies to every future match"], h["uses_total"], payees=h["payees"])
		if doc.tier == "Bulk" and (h["uses_total"] < 5 or a.get("share", 0) < 0.95):
			doc.tier = "Review"
		when = " and ".join(f"description {c['check'].lower()} \"{c['value']}\"" for c in rule["description_rules"])
		target = rule.get("account") or ", ".join(a["account"] for a in rule["accounts"]) or "(no account)"
		party = f", party {rule['party_type']}: {rule['party']}" if rule.get("party") else ""
		matches = " and ".join(f"{c['check']} \"{c['value']}\"" for c in rule["description_rules"])
		show(doc, f"Rule: {label(target) if rule.get('account') else target}", description=f"Future: {matches}",
			 account=rule.get("account"))
		return (f"New bank rule \"{rule['rule_name']}\" (priority {rule['priority']}).\n"
				f"When a {rule['transaction_type'].lower()} transaction's {when},\n"
				f"classify it as {rule['classify_as']} to {target}{party}.")

	def apply(self, doc, payload):
		rule = frappe.get_doc(self.build(doc, payload)).insert()
		return "Bank Transaction Rule", rule.name


PARTY_FIELDS = {
	"Customer": ("customer_name", "customer_type", "customer_group", "territory", "email_id", "tax_id"),
	"Supplier": ("supplier_name", "supplier_type", "supplier_group", "email_id", "tax_id"),
}


class Party:
	doctype = None

	def build(self, payload):
		fields = PARTY_FIELDS[self.doctype]
		payload = {k: v for k, v in payload.items() if k != "flags"}
		unknown = set(payload) - set(fields)
		if unknown:
			fail(_("Unknown fields for a {0}: {1}").format(self.doctype, ", ".join(sorted(unknown))))
		name = payload.get(fields[0])
		if not name:
			fail(_("A {0} needs {1}").format(self.doctype, fields[0]))
		if frappe.db.exists(self.doctype, {fields[0]: name}):
			fail(_("{0} {1} already exists").format(self.doctype, name))
		return {"doctype": self.doctype, **payload}

	def prepare(self, doc, payload):
		party = self.build(payload)
		rate(doc, 0, ["a new party: nothing to score"])
		doc.tier = "Review"
		show(doc, f"New {self.doctype}", description=party[PARTY_FIELDS[self.doctype][0]])
		details = ", ".join(f"{k}: {v}" for k, v in party.items() if k != "doctype")
		return f"New {self.doctype}. {details}"

	def apply(self, doc, payload):
		party = frappe.get_doc(self.build(payload)).insert()
		return self.doctype, party.name


@executor("Customer")
class NewCustomer(Party):
	doctype = "Customer"


@executor("Supplier")
class NewSupplier(Party):
	doctype = "Supplier"
