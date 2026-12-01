import frappe
from frappe import _
from frappe.model.document import Document

from agent_tools import logic, scope


class AgentProposalConcern(Document):
	"""An agent's concern about an open proposal. The proposal itself stays as filed: the concern
	is its own record, and the only thing it changes on the proposal is to lower its tier."""

	def before_insert(self):
		p = frappe.db.sql("SELECT name, status, tier, bank_transaction, company FROM `tabAgent Proposal` WHERE name = %s FOR UPDATE",
						  self.proposal, as_dict=True)
		if not p:
			frappe.throw(_("Agent Proposal {0} doesn't exist").format(self.proposal))
		p = p[0]
		scope.require(p.company)
		if p.status != "Pending":
			frappe.throw(_("{0} is already {1}; concerns are for open proposals").format(p.name, p.status.lower()))
		if self.flag and self.flag not in logic.FLAGS:
			frappe.throw(_("Unknown flag {0}; use {1}").format(self.flag, ", ".join(logic.FLAGS)))
		if not (self.concern or "").strip():
			frappe.throw(_("Say what the concern is"))
		self.raised_by = frappe.session.user
		self.bank_transaction = p.bank_transaction
		self.tier_before = p.tier
		self.tier_after = logic.concern_tier(p.tier, self.flag)

	def after_insert(self):
		count = frappe.db.count("Agent Proposal Concern", {"proposal": self.proposal})
		# Raw update: the proposal can't be edited, and this touches only the server's own review fields.
		frappe.db.set_value("Agent Proposal", self.proposal, {
			"tier": self.tier_after, "agent_concerns": count, "agent_concern": (self.concern or "")[:1000],
		}, update_modified=False)

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Agent Proposal Concerns are part of the audit trail and can't be edited."), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(_("Agent Proposal Concerns are part of the audit trail and can't be deleted."), frappe.PermissionError)
