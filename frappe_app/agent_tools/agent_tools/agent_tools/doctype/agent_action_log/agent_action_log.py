import frappe
from frappe import _
from frappe.model.document import Document


class AgentActionLog(Document):
	def validate(self):
		if not self.is_new():
			frappe.throw(_("The Agent Action Log is append-only."), frappe.PermissionError)

	def on_trash(self):
		frappe.throw(_("The Agent Action Log is append-only."), frappe.PermissionError)
