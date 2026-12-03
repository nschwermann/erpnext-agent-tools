"""Whitelisted methods: propose (agents), approve and reject (approvers), provision an agent user (admins)."""

import json

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from agent_tools import executors

AGENT_ROLES = ("Agent", "Auditor")
OWNER_AGENT = "Owner Agent"  # the owner's own agent also works Money (money/api.py)


def names_from(names) -> list[str]:
	if isinstance(names, str):
		names = json.loads(names) if names.startswith("[") else [names]
	return [str(n) for n in names]


@frappe.whitelist(methods=["POST"])
def propose(proposal_type: str, summary: str, payload, rationale: str | None = None,
			confidence: float | None = None, warning_flags: list | None = None) -> dict:
	"""Create an Agent Proposal. Needs create permission on Agent Proposal (the Agent role).

	The server scores it; `confidence` is kept as the agent's own estimate, for reference.
	`warning_flags` (e.g. possible_duplicate) can only lower its tier. (Frappe reserves `flags`.)
	"""
	payload = json.loads(payload) if isinstance(payload, str) else dict(payload)
	if warning_flags:
		payload["flags"] = json.loads(warning_flags) if isinstance(warning_flags, str) else list(warning_flags)
	doc = frappe.get_doc({
		"doctype": "Agent Proposal",
		"proposal_type": proposal_type,
		"summary": summary,
		"payload": json.dumps(payload),
		"rationale": rationale,
		"agent_confidence": confidence,
	}).insert()
	return {"name": doc.name, "status": doc.status, "preview": doc.preview, "bank_transaction": doc.bank_transaction,
			"confidence": doc.confidence, "tier": doc.tier, "evidence": json.loads(doc.evidence or "{}")}


@frappe.whitelist(methods=["POST"])
def flag_proposal(proposal: str, concern: str, suggested_action: str | None = None, flag: str | None = None) -> dict:
	"""Raise a concern about an open proposal (the Agent role). The proposal stays exactly as filed:
	the concern is its own record, shown to the reviewer, and it can only lower the proposal's tier.
	Only a person approves or rejects."""
	doc = frappe.get_doc({"doctype": "Agent Proposal Concern", "proposal": proposal, "concern": concern,
						  "suggested_action": suggested_action, "flag": flag or None}).insert()
	return {"name": doc.proposal, "concern": doc.name, "tier_before": doc.tier_before, "tier": doc.tier_after}


def require_approver():
	user = frappe.session.user
	roles = frappe.get_roles(user)
	if "Agent Approver" not in roles:
		frappe.throw(_("Only an Agent Approver can review proposals."), frappe.PermissionError)
	if user != "Administrator" and "Agent" in roles:
		frappe.throw(_("A user with the Agent role can't review proposals."), frappe.PermissionError)


def review(name: str, note: str | None):
	doc = frappe.get_doc("Agent Proposal", name, for_update=True)
	if doc.status not in ("Pending", "Failed"):
		return doc, _("already {0}").format(doc.status.lower())
	if doc.proposed_by == frappe.session.user:
		frappe.throw(_("You can't review your own proposal."), frappe.PermissionError)
	doc.flags.agent_review = True
	doc.reviewed_by, doc.reviewed_on, doc.review_note = frappe.session.user, now_datetime(), note
	return doc, None


@frappe.whitelist(methods=["POST"])
def approve(names, note: str | None = None) -> list[dict]:
	"""Approve and apply proposals, as the approver. A failure is recorded on the proposal and rolled back.

	Each proposal commits on its own, so a long batch that stops partway keeps what it applied. A
	deadlock makes the database roll back the whole transaction, savepoint included, so it is
	retried once from scratch; if it deadlocks again the proposal stays Pending to approve later."""
	require_approver()
	results = []
	for name in names_from(names):
		for attempt in (1, 2):
			try:
				result = approve_one(name, note)
				frappe.db.commit()
				break
			except frappe.QueryDeadlockError:
				frappe.db.rollback()
				result = {"name": name, "status": "Pending",
						  "error": _("The database was busy (deadlock). Nothing was applied; approve it again.")}
		results.append(result)
	return results


def approve_one(name: str, note: str | None) -> dict:
	doc, skipped = review(name, note)
	if skipped:
		return {"name": name, "status": doc.status, "skipped": skipped}
	frappe.db.savepoint("agent_proposal")
	messages = len(frappe.local.message_log)
	try:
		doc.result_doctype, doc.result_name = executors.get(doc.proposal_type).apply(doc, json.loads(doc.payload))
		doc.status, doc.error = "Applied", None
	except frappe.QueryDeadlockError:
		raise  # the transaction is gone, savepoint and all: approve() retries from scratch
	except Exception as e:
		frappe.db.rollback(save_point="agent_proposal")
		del frappe.local.message_log[messages:]
		doc.status, doc.error = "Failed", (str(e) or type(e).__name__)[:2000]
	doc.save(ignore_permissions=True)
	return {"name": name, "status": doc.status, "result": doc.result_name, "error": doc.error}


@frappe.whitelist(methods=["POST"])
def reject(names, note: str | None = None) -> list[dict]:
	require_approver()
	results = []
	for name in names_from(names):
		doc, skipped = review(name, note)
		if not skipped:
			doc.status = "Rejected"
			doc.save(ignore_permissions=True)
		results.append({"name": name, "status": doc.status, **({"skipped": skipped} if skipped else {})})
	return results


@frappe.whitelist(methods=["GET"])
def whoami() -> dict:
	"""The caller, their roles (so a client can refuse to run an agent with a key that can write) and the
	companies they see."""
	from agent_tools import scope

	return {"user": frappe.session.user, "roles": sorted(set(frappe.get_roles()) - {"All", "Guest", "Desk User"}),
			"companies": list(scope.companies()), "site": frappe.local.site}


def limit_to_company(user: str, company: str):
	"""Make `company` the only one `user` sees: one Company User Permission, applied to every doctype."""
	if not frappe.db.exists("Company", company):
		frappe.throw(_("No company named {0}").format(company))
	for name in frappe.get_all("User Permission", filters={"user": user, "allow": "Company", "for_value": ["!=", company]},
							   pluck="name"):
		frappe.delete_doc("User Permission", name, ignore_permissions=True)
	if not frappe.db.exists("User Permission", {"user": user, "allow": "Company", "for_value": company}):
		frappe.get_doc({"doctype": "User Permission", "user": user, "allow": "Company", "for_value": company,
						"apply_to_all_doctypes": 1, "is_default": 1}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def provision_agent(email: str, full_name: str = "Agent", company: str | None = None, owner: int = 0) -> dict:
	"""Create (or reset the keys of) an agent user: read-only Auditor plus Agent, nothing else.
	With `owner`, the owner's own agent: Owner Agent as well, so it also works the owner's Money
	(money/api.py). Never the accountant's agent: its key must stay Agent and Auditor.
	With `company`, the agent sees only that company (a site holding business and personal books, say).
	Without it, an existing user keeps whatever company limit it has; otherwise `company` is required
	when the site holds more than one company, so an agent never gets every company by default."""
	frappe.only_for("System Manager")
	owner = cint(owner)
	if owner:
		frappe.only_for("Personal Finance")  # only the owner hands out a key to their own money
	roles = AGENT_ROLES + ((OWNER_AGENT,) if owner else ())
	exists = frappe.db.exists("User", email)
	limited = exists and frappe.db.exists("User Permission", {"user": email, "allow": "Company"})
	if not company and not limited and frappe.db.count("Company") > 1:
		frappe.throw(_("This site holds {0} companies: pass company, the one the agent works on.")
					 .format(frappe.db.count("Company")))
	if exists:
		user = frappe.get_doc("User", email)
		extra = {r.role for r in user.roles} - set(roles)
		if extra:
			frappe.throw(_("{0} has other roles ({1}); use a dedicated agent user.").format(email, ", ".join(sorted(extra))))
	else:
		user = frappe.get_doc({"doctype": "User", "email": email, "first_name": full_name,
							   "user_type": "System User", "send_welcome_email": 0}).insert()
	user.add_roles(*roles)
	if company:
		limit_to_company(email, company)
	from frappe.core.doctype.user.user import generate_keys

	frappe.local.cache.pop(("agent_tools_scope", email), None)
	visible = frappe.get_all("User Permission", filters={"user": email, "allow": "Company"}, pluck="for_value")
	return {"user": email, "roles": list(roles), "companies": visible or "all", **generate_keys(email)}
