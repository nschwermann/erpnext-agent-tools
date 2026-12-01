from frappe.model.document import Document


class BankConnection(Document):
	"""A bank login linked through Plaid. The logic is in agent_tools/plaid.py."""

	def validate(self):
		from agent_tools import plaid

		plaid.validate_connection(self)

	def on_trash(self):
		from agent_tools import plaid

		plaid.remove_item(self)
