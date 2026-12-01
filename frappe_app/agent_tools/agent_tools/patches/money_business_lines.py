"""Once: link the personal lines already in Money to the business bank lines on their other side
(the matcher used to suggest Paid by Business without keeping the link)."""


def execute():
	import frappe

	from agent_tools.money import api

	if not frappe.db.table_exists("Money Transaction"):
		return
	api.seed_categories()  # the business categories the matcher needs; patches run before after_migrate
	api.after_sync()
