"""Fill the decision columns on proposals filed before they existed."""

import json

import frappe

from agent_tools import executors

FIELDS = ("transaction_date", "description", "amount", "decision", "account")


def execute():
	for name in frappe.get_all("Agent Proposal", filters={"decision": ["is", "not set"]}, pluck="name"):
		doc = frappe.get_doc("Agent Proposal", name)
		try:
			executors.get(doc.proposal_type).prepare(doc, json.loads(doc.payload))
		except Exception:
			continue  # e.g. its bank transaction is already reconciled; leave the columns blank
		frappe.db.set_value("Agent Proposal", name, {f: doc.get(f) for f in FIELDS}, update_modified=False)
