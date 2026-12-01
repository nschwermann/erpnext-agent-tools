import json

import frappe
from frappe import _
from frappe.model.document import Document

from agent_tools import executors, logic, scope

# Set by the server, never by the proposer.
SERVER_FIELDS = ("status", "proposed_by", "source", "preview", "reviewed_by", "reviewed_on", "review_note",
				 "result_doctype", "result_name", "error", "transaction_date", "description", "amount", "decision", "account",
				 "confidence", "tier", "evidence", "other_bank_transaction", "agent_concerns", "agent_concern")


class AgentProposal(Document):
	def before_insert(self):
		for field in SERVER_FIELDS:
			self.set(field, 0 if field in ("amount", "confidence", "agent_concerns") else None)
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
			# Checked after prepare, which is what sets the company and the lines from the payload.
			scope.require(self.company)
			scope.require_line(self.bank_transaction)
			scope.require_line(self.other_bank_transaction)
			self.one_open_proposal_per_line()
		elif not self.flags.agent_review:
			# Only approve() and reject() may change a proposal, and only its review fields.
			frappe.throw(_("Agent Proposals can't be edited. Reject it, and the agent can propose again."),
						 frappe.PermissionError)

	def one_open_proposal_per_line(self):
		"""A bank line (or a transfer's other side) has at most one open proposal, whoever files it:
		the agent, the rules engine, or anyone else. The line is locked first, so two filers can't both pass."""
		lines = tuple(n for n in (self.bank_transaction, self.other_bank_transaction) if n)
		if not lines:
			return
		frappe.db.sql("SELECT name FROM `tabBank Transaction` WHERE name IN %s FOR UPDATE", (lines,))
		# Locking reads: they see what another filer committed while this one was preparing, which a
		# plain read in this transaction's snapshot wouldn't.
		for field in ("bank_transaction", "other_bank_transaction"):
			found = frappe.db.sql(f"""SELECT `{field}`, name FROM `tabAgent Proposal`
				WHERE status = 'Pending' AND `{field}` IN %s LIMIT 1 FOR UPDATE""", (lines,))
			if not found:
				continue
			line, proposal = found[0]
			frappe.throw(_("line {0} already has open proposal {1}; use flag_proposal to raise a concern").format(
				line, proposal), title=_("Invalid proposal"))

	def on_update(self):
		# Filed, rejected, failed or applied: the bank queue recomputes its lines' states.
		from agent_tools import bank_queue

		bank_queue.on_proposal_change(self)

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
