"""Once: delete the cancelled bank lines that accounts moved to personal Money left in a business
company. Moving to Money used to cancel them only, so the accountant and the agent could still read
them; it now deletes them too (plaid.cancel_lines). A moved account's old Bank Account still carries
its Plaid account id. Lines someone has worked on are left alone."""


def execute():
	import frappe

	if not frappe.db.table_exists("Bank Connection Account"):
		return
	ids = [i for i in frappe.get_all("Bank Connection Account", {"parenttype": "Bank Connection", "status": "Money"},
									 pluck="plaid_account_id") if i]
	accounts = frappe.get_all("Bank Account", {"integration_id": ("in", ids)}, pluck="name") if ids else []
	if not accounts:
		return
	from agent_tools.plaid import cancel_lines

	left = frappe.get_all("Bank Transaction", {"bank_account": ("in", accounts), "docstatus": 2}, pluck="name")
	# and any the background job never reached (a queued job is lost when the container sleeps)
	left += frappe.get_all("Bank Transaction", {"bank_account": ("in", accounts), "docstatus": 1, "status": "Unreconciled",
												"allocated_amount": 0}, pluck="name")
	cancel_lines(left)
