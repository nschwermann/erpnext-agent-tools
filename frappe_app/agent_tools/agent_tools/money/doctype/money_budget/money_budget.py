import frappe
from frappe import _
from frappe.model.document import Document

from agent_tools.money import logic as ml


class MoneyBudget(Document):
	"""One category's monthly budget from `month` on: one per month and category, named for both."""

	def autoname(self):
		self.name = f"{self.month} {self.category}"

	def validate(self):
		if not ml.is_month(self.month):
			frappe.throw(_("Month is YYYY-MM, not {0}").format(self.month))
		if (self.amount or 0) < 0:
			frappe.throw(_("A budget isn't negative"))
