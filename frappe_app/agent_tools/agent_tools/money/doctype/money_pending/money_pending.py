from frappe.model.document import Document


class MoneyPending(Document):
	"""A card or bank line the bank hasn't settled yet. Shown under Recent transactions and counted
	nowhere: Plaid removes it when it settles and sends the posted line, a Money Transaction."""
