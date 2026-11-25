"""Score proposals filed before the server computed confidence; keep the agent's number as its own."""

import json

import frappe

from agent_tools import executors

FIELDS = ("confidence", "tier", "evidence", "agent_confidence", "other_bank_transaction")


def execute():
	for name in frappe.get_all("Agent Proposal", filters={"tier": ["is", "not set"]}, pluck="name"):
		doc = frappe.get_doc("Agent Proposal", name)
		doc.agent_confidence = doc.confidence
		payload = json.loads(doc.payload)
		doc.agent_flags = payload.get("flags") or []
		try:
			executors.get(doc.proposal_type).prepare(doc, payload)
		except Exception:
			continue  # its bank transaction may be reconciled by now; leave it unscored
		frappe.db.set_value("Agent Proposal", name, {f: doc.get(f) for f in FIELDS}, update_modified=False)
