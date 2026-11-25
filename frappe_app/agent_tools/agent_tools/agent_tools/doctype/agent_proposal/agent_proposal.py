import json

import frappe
from frappe import _
from frappe.model.document import Document

from agent_tools import executors, logic

# Set by the server, never by the proposer.
SERVER_FIELDS = ("status", "proposed_by", "source", "preview", "reviewed_by", "reviewed_on", "review_note",
				 "result_doctype", "result_name", "error", "transaction_date", "description", "amount", "decision", "account",
				 "confidence", "tier", "evidence", "other_bank_transaction")


class AgentProposal(Document):
	def before_insert(self):
		for field in SERVER_FIELDS:
			self.set(field, 0 if field in ("amount", "confidence") else None)
		self.status = "Pending"
		self.proposed_by = frappe.session.user
		if self.flags.rules_engine:
			self.source = "rules engine"
		elif getattr(frappe.local, "request", None):
			self.source = (frappe.get_request_header("X-Agent-Client") or "")[:140] or None

	def validate(self):
		if self.is_new():
			payload = self.parsed_payload()
			self.payload = json.dumps(payload, indent=1, sort_keys=True)
			self.agent_flags = payload.get("flags") or []
			unknown = set(self.agent_flags) - set(logic.FLAGS)
			if unknown:
				frappe.throw(_("Unknown flags {0}; use {1}").format(", ".join(sorted(unknown)), ", ".join(logic.FLAGS)))
			self.preview = executors.get(self.proposal_type).prepare(self, payload)
		elif not self.flags.agent_review:
			# Only approve() and reject() may change a proposal, and only its review fields.
			frappe.throw(_("Agent Proposals can't be edited. Reject it, and the agent can propose again."),
						 frappe.PermissionError)

	def on_trash(self):
		frappe.throw(_("Agent Proposals are part of the audit trail and can't be deleted."), frappe.PermissionError)

	def parsed_payload(self) -> dict:
		payload = self.payload
		if isinstance(payload, str):
			try:
				payload = json.loads(payload)
			except ValueError:
				frappe.throw(_("Payload must be JSON"))
		if not isinstance(payload, dict):
			frappe.throw(_("Payload must be a JSON object"))
		return payload
