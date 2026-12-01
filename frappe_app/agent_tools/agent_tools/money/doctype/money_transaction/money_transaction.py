import frappe
from frappe.model.document import Document

from agent_tools.money import logic as money_logic


class MoneyTransaction(Document):
	def validate(self):
		self.payee_key = money_logic.payee_key(self.payee)
		splits = [{"category": s.category, "amount": s.amount} for s in self.splits]
		problem = money_logic.check_splits(self.amount, splits)
		if problem:
			frappe.throw(problem)
		if splits:
			self.category = None  # the parts carry the categories
		if self.reviewed and not self.category and not splits:
			frappe.throw(frappe._("Choose a category, or split it, before marking it reviewed"))
