"""The rules engine: suggest a decision for every unreconciled bank line, with no model involved.

For each line it tries, in order: your bank rules, a transfer between your own accounts (or a
credit card payment), an existing voucher for the same amount, then the payee's history. Each
suggestion is filed as an Agent Proposal and scored like any other, so a person still approves
it. What it can't decide is returned with the reason, for the agent or a person.

It runs with the caller's permissions: an agent user can only file proposals.
"""

import frappe
from frappe.utils import cint

from agent_tools import executors, logic, payees
from agent_tools.tools import exact_candidates, need, open_proposals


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


def suggest(txn, bank_gl, rules, own) -> tuple[str, dict, str] | str:
	"""(proposal type, payload, summary) for a bank line, or the reason there's no suggestion."""
	words = (txn.description or "").strip()

	for rule in rules:
		if rule.classify_as == "Bank Entry" and rule.account and rule.evaluate_rule(txn):
			return ("Categorize Bank Transaction", {"bank_transaction": txn.name, "account": rule.account, "rule": rule.name},
					f"{words} to {rule.account} (bank rule)")

	mirrors = executors.find_mirrors(txn)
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

	candidates = exact_candidates(txn.name)
	if candidates:
		best = best_candidate(txn, bank_gl, candidates)
		voucher = {"payment_doctype": best["doctype"], "payment_name": best["name"], "amount": logic.money(txn.unallocated_amount)}
		return ("Match Bank Transaction", {"bank_transaction": txn.name, "vouchers": [voucher]},
				f"{words} matches {best['name']}")

	h = payees.history(txn.company, words, executors.direction(txn), as_of=str(txn.date))
	if h["accounts"]:
		top = h["accounts"][0]
		return ("Categorize Bank Transaction", {"bank_transaction": txn.name, "account": top["account"]},
				f"{words} to {top['account']} ({top['uses']} of {h['uses_total']} past uses)")
	return "no history for this payee and no matching voucher"


@frappe.whitelist(methods=["POST"])
def run(bank_account: str | None = None, limit: int = 500) -> dict:
	"""File a scored proposal for every unreconciled bank line the rules can decide; list the rest."""
	need("Bank Transaction")
	need("Agent Proposal", "create")
	filters = {"docstatus": 1, "status": "Unreconciled"}
	if bank_account:
		filters["bank_account"] = bank_account
	lines = frappe.get_list("Bank Transaction", filters=filters, order_by="date asc, name asc", limit_page_length=cint(limit),
							fields=["name", "date", "description", "reference_number", "deposit", "withdrawal",
									"unallocated_amount", "bank_account", "company"])
	taken = set(open_proposals([t.name for t in lines]))
	# A line a person already rejected stays with people: the engine doesn't propose it again.
	taken |= set(frappe.get_all("Agent Proposal", filters={"status": "Rejected", "bank_transaction": ["in", [t.name for t in lines] or [""]]},
								pluck="bank_transaction"))
	cache, filed, left = {}, [], []
	for txn in lines:
		if txn.name in taken or not logic.money(txn.unallocated_amount):
			continue
		if txn.company not in cache:
			cache[txn.company] = (rules_for(txn.company), own_accounts(txn.company))
		rules, own = cache[txn.company]
		bank_gl = frappe.db.get_value("Bank Account", txn.bank_account, "account")
		found = suggest(txn, bank_gl, rules, own)
		if isinstance(found, str):
			left.append({"bank_transaction": txn.name, "date": str(txn.date), "description": txn.description,
						 "amount": -logic.money(txn.withdrawal) or logic.money(txn.deposit), "reason": found})
			continue
		proposal_type, payload, summary = found
		doc = frappe.get_doc({"doctype": "Agent Proposal", "proposal_type": proposal_type, "summary": summary[:240],
							  "payload": frappe.as_json(payload), "rationale": "Rules engine: " + summary})
		doc.flags.rules_engine = True
		doc.insert()
		filed.append({"name": doc.name, "bank_transaction": txn.name, "decision": doc.decision,
					  "confidence": doc.confidence, "tier": doc.tier})
		taken.add(txn.name)
		if payload.get("mirror_transaction"):
			taken.add(payload["mirror_transaction"])
	tiers = {t: sum(f["tier"] == t for f in filed) for t in logic.TIERS}
	return {"filed": filed, "by_tier": tiers, "left": left}
