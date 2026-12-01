"""The rules engine: suggest a decision for every unreconciled bank line, with no model involved.

For each line it tries, in order: your bank rules, an existing voucher for the same amount, a
transfer between your own accounts (or a credit card payment), the payment of one open invoice
whose party the description names, then the payee's history. Each
suggestion is filed as an Agent Proposal and scored like any other, so a person still approves
it. What it can't decide is labelled Needs Person, with the reason, for the agent or a person.
Which lines it examines, and when, is the bank queue's job (bank_queue.py).

It runs with the caller's permissions: an agent user can only file proposals.
"""

import frappe
from frappe.utils import cint

from agent_tools import bank_queue, executors, logic, payees, scope
from agent_tools.logic import NEEDS_PERSON, NOT_EXAMINED, PROPOSED, RECONCILED
from agent_tools.tools import exact_candidates, need


def rules_for(company):
	names = frappe.get_all("Bank Transaction Rule", filters={"company": company}, pluck="name", order_by="priority asc")
	return [frappe.get_doc("Bank Transaction Rule", n) for n in names]


def own_accounts(company) -> dict[str, str]:
	return dict(frappe.get_all("Account", filters={"company": company, "account_type": ["in", ["Bank", "Cash"]], "is_group": 0},
							   fields=["name", "account_name"], as_list=True))


def best_candidate(txn, bank_gl, candidates):
	"""The candidate the match score likes best; the closest in date breaks a tie."""
	from frappe.utils import date_diff

	def key(c):
		proposal = frappe._dict(agent_flags=[])
		voucher = {"payment_doctype": c["doctype"], "payment_name": c["name"], "amount": logic.money(txn.unallocated_amount)}
		executors.Match().score(proposal, txn, [voucher], bank_gl)
		return (-proposal.confidence, abs(date_diff(txn.date, c.get("posting_date") or txn.date)))

	return min(candidates, key=key)


def claimed(txn, candidate) -> bool:
	"""Whether an open Match proposal for another line in the same bank account already takes this
	voucher. A monthly subscription has a voucher a month; without this, two months' lines both claim
	the one nearest. (The two sides of a transfer each match their own account's half of one entry.)"""
	return bool(frappe.db.sql(
		"""SELECT 1 FROM `tabAgent Proposal` p JOIN `tabBank Transaction` b ON b.name = p.bank_transaction
			WHERE p.status = 'Pending' AND p.proposal_type = 'Match Bank Transaction' AND p.bank_transaction != %s
			AND b.bank_account = %s AND p.payload LIKE %s LIMIT 1""",
		(txn.name, txn.bank_account, f'%"{candidate["name"]}"%')))


def matchable(txn, bank_gl, candidate) -> bool:
	"""Whether a candidate passes the same ledger check a Match proposal gets when it's filed, and no open
	proposal for another line has taken it."""
	if claimed(txn, candidate):
		return False
	try:
		return executors.voucher_allocable(txn, bank_gl, candidate["doctype"], candidate["name"]) > 0
	except frappe.ValidationError:
		del frappe.local.message_log[-1:]
		return False


def invoice_paid(txn) -> tuple[str, str, str] | None:
	"""(invoice doctype, invoice, party) when the line pays one open invoice and nothing else fits: its
	outstanding amount is exactly the line's, and the description names its party in full. A
	customer's deposit pays a Sales Invoice; a withdrawal pays a Purchase Invoice."""
	doctype = "Sales Invoice" if executors.direction(txn) == "In" else "Purchase Invoice"
	field = executors.INVOICE_PARTY[doctype][1]
	words = logic.tokens(txn.description)
	named = [i for i in executors.open_invoices(doctype, txn.company, logic.money(txn.unallocated_amount))
			 if logic.payee_strength(logic.payee_key(i[field]), words) == 1.0]
	return (doctype, named[0].name, named[0][field]) if len(named) == 1 else None


def suggest(txn, bank_gl, rules, own) -> tuple[str, dict, str] | str:
	"""(proposal type, payload, summary) for a bank line, or the reason there's no suggestion."""
	words = (txn.description or "").strip()

	for rule in rules:
		if rule.classify_as == "Bank Entry" and rule.account and rule.evaluate_rule(txn):
			return ("Categorize Bank Transaction", {"bank_transaction": txn.name, "account": rule.account, "rule": rule.name},
					f"{words} to {rule.account} (bank rule)")

	# A voucher already in the books comes before a transfer: books migrated with their payments have a
	# journal entry for each card payment, and each side of it matches that entry. Proposing a transfer
	# there would book the payment a second time.
	candidates = [c for c in exact_candidates(txn.name) if matchable(txn, bank_gl, c)]
	if candidates:
		best = best_candidate(txn, bank_gl, candidates)
		voucher = {"payment_doctype": best["doctype"], "payment_name": best["name"], "amount": logic.money(txn.unallocated_amount)}
		return ("Match Bank Transaction", {"bank_transaction": txn.name, "vouchers": [voucher]},
				f"{words} matches {best['name']}")

	mirrors = executors.find_mirrors(txn)
	if mirrors:  # an other side an open proposal already covers is spoken for
		taken = bank_queue.pending_for([m.name for m in mirrors])
		mirrors = [m for m in mirrors if m.name not in taken]
	if len(mirrors) == 1:
		other = frappe.db.get_value("Bank Account", mirrors[0].bank_account, "account")
		return ("Internal Transfer", {"bank_transaction": txn.name, "other_account": other, "mirror_transaction": mirrors[0].name},
				f"{words}: transfer with {other}")
	kind = logic.looks_like_transfer(words)
	if kind:
		named = [a for a in logic.named_accounts(words, own) if a != bank_gl]
		if len(named) == 1:
			return ("Internal Transfer", {"bank_transaction": txn.name, "other_account": named[0]},
					f"{words}: {kind} with {named[0]}")
		if len(mirrors) > 1:
			return f"looks like a {kind}; {len(mirrors)} possible other sides"
		return f"looks like a {kind}, but no account of yours is named and the other side isn't imported"

	paid = invoice_paid(txn)
	if paid:
		doctype, inv, party = paid
		return ("Record Payment", {"bank_transaction": txn.name, "invoice_doctype": doctype, "invoice": inv, "party": party},
				f"{words}: {party} paying {inv}")

	h = payees.history(txn.company, words, executors.direction(txn), as_of=str(txn.date))
	if h["accounts"]:
		top = h["accounts"][0]
		return ("Categorize Bank Transaction", {"bank_transaction": txn.name, "account": top["account"]},
				f"{words} to {top['account']} ({top['uses']} of {h['uses_total']} past uses)")
	return "no history for this payee and no matching voucher"


class Context:
	"""What every line in a batch shares: each company's rules and accounts, each bank account's ledger.
	reset() between batches, so a long sweep sees new rules, approvals and payee history."""

	def __init__(self):
		self.last = None
		self.reset()

	def reset(self):
		self.companies, self.ledgers = {}, {}
		for key in [k for k in frappe.local.cache if isinstance(k, tuple) and str(k[0]).startswith("agent_tools_")]:
			del frappe.local.cache[key]
		del frappe.local.message_log[:]

	def company(self, company):
		if company not in self.companies:
			self.companies[company] = (rules_for(company), own_accounts(company))
		return self.companies[company]

	def ledger(self, bank_account):
		if bank_account not in self.ledgers:
			self.ledgers[bank_account] = frappe.db.get_value("Bank Account", bank_account, "account")
		return self.ledgers[bank_account]


LINE_FIELDS = ("name", "docstatus", "status", "date", "description", "reference_number", "deposit", "withdrawal",
			   "unallocated_amount", "bank_account", "company")


def examine(name: str, ctx: Context) -> str:
	"""Decide one Not Examined line and commit it: file a proposal, or hand it to a person with the reason.

	The line is locked first (SELECT ... FOR UPDATE), so whoever examines it second waits, then finds it
	already decided and leaves it. Returns what happened: filed, needs_person, proposed (an open proposal
	already covered it), reconciled, skipped (already decided by someone else), retry (a deadlock with
	another examiner; still Not Examined) or error (labelled Needs Person with the error).
	"""
	frappe.db.savepoint("agent_tools_line")
	try:
		outcome, info = decide(name, ctx)
	except Exception as e:
		if frappe.db.is_deadlocked(e) or frappe.db.is_timedout(e):
			# Two examiners crossed (a transfer locks both its lines). The database rolled this one back:
			# the line is still Not Examined, and the next pass or run picks it up.
			frappe.db.rollback()
			del frappe.local.message_log[:]
			ctx.last = None
			return "retry"
		frappe.db.rollback(save_point="agent_tools_line")
		del frappe.local.message_log[:]
		bank_queue.set_state([name], NEEDS_PERSON, f"Rules engine error: {(str(e) or type(e).__name__)[:500]}")
		outcome, info = "error", None
	frappe.db.commit()
	ctx.last = info
	return outcome


def decide(name: str, ctx: Context) -> tuple[str, dict | None]:
	rows = frappe.db.sql(f"SELECT {', '.join(LINE_FIELDS)}, `{bank_queue.FIELD}` AS state FROM `tabBank Transaction` "
						 "WHERE name = %s FOR UPDATE", name, as_dict=True)
	if not rows or rows[0].docstatus != 1 or rows[0].state != NOT_EXAMINED:
		return "skipped", None
	txn = rows[0]
	if txn.status != "Unreconciled" or not logic.money(txn.unallocated_amount):
		bank_queue.set_state([name], RECONCILED)
		return "reconciled", None
	if bank_queue.pending_for([name]):
		bank_queue.set_state([name], PROPOSED)
		return "proposed", None
	# A line a person already rejected stays with people: the engine doesn't propose it again.
	review = bank_queue.last_review(name)
	if review and review.status in ("Rejected", "Failed"):
		bank_queue.set_state([name], NEEDS_PERSON, bank_queue.review_reason(review))
		return "needs_person", {"bank_transaction": name, "reason": bank_queue.review_reason(review)}

	rules, own = ctx.company(txn.company)
	found = suggest(txn, ctx.ledger(txn.bank_account), rules, own)
	if isinstance(found, str):
		bank_queue.set_state([name], NEEDS_PERSON, f"Rules engine: {found}")
		return "needs_person", {"bank_transaction": name, "date": str(txn.date), "description": txn.description,
								"amount": -logic.money(txn.withdrawal) or logic.money(txn.deposit), "reason": found}
	proposal_type, payload, summary = found
	doc = frappe.get_doc({"doctype": "Agent Proposal", "proposal_type": proposal_type, "summary": summary[:240],
						  "payload": frappe.as_json(payload), "rationale": "Rules engine: " + summary})
	doc.flags.rules_engine = True
	doc.insert()  # Agent Proposal.on_update labels the line (and a transfer's other side) Proposed
	return "filed", {"name": doc.name, "bank_transaction": name, "decision": doc.decision,
					 "confidence": doc.confidence, "tier": doc.tier}


@frappe.whitelist(methods=["POST"])
def run(bank_account: str | None = None, limit: int = 500, recheck: int = 0) -> dict:
	"""Examine one batch of Not Examined bank lines, oldest first: file a scored proposal for each line the
	rules can decide, and hand the rest to a person with the reason.

	One call examines at most `limit` lines (500 by default, 5,000 at most), so it returns in seconds
	however large the queue. `remaining` says exactly how many lines are still to examine: call again
	until it is 0. A background sweep is queued too, so a large backlog drains without anyone calling.
	`recheck` first sends the lines the engine left (not ones a person rejected) back to it.
	"""
	need("Bank Transaction")
	need("Agent Proposal", "create")
	bank_queue.require_installed()
	limit = min(max(cint(limit) or 500, 1), bank_queue.MAX_BATCH)
	mine = scope.sql_list()  # only the caller's companies' lines
	requeued = bank_queue.requeue_left(bank_account, mine) if cint(recheck) else 0
	# Labels the facts contradict (an ERPNext save on a site without the background queue, say) are
	# corrected first, so this path heals on its own as the sweep does.
	bank_queue.refresh([r.name for r in bank_queue.mislabeled(bank_account, limit=limit, companies=mine)])
	frappe.db.commit()
	ctx = Context()
	filed, left, outcomes = [], [], {}
	for _key, name in bank_queue.fetch_page(None, limit, bank_account, mine):
		outcome = examine(name, ctx)
		outcomes[outcome] = outcomes.get(outcome, 0) + 1
		if outcome == "filed":
			filed.append(ctx.last)
		elif outcome == "needs_person" and ctx.last:
			left.append(ctx.last)
	remaining = bank_queue.remaining(bank_account, mine)
	if remaining:
		bank_queue.enqueue_sweep()
	tiers = {t: sum(f["tier"] == t for f in filed) for t in logic.TIERS}
	return {"examined": sum(outcomes.values()), "outcomes": outcomes, "filed": filed, "by_tier": tiers, "left": left,
			"requeued": requeued, "remaining": remaining,
			"needs_person": bank_queue.counts(bank_account, mine).get(NEEDS_PERSON, frappe._dict(n=0)).n}
