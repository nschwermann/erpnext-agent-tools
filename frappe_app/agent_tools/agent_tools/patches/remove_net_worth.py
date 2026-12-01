"""Once: the Net Worth report is gone (Money shows cash, investments and what's owed instead).
Frappe keeps a standard report's record after its files are removed, so delete it."""


def execute():
	import frappe

	if frappe.db.exists("Report", "Net Worth"):
		frappe.delete_doc("Report", "Net Worth", ignore_permissions=True, force=True)
	if frappe.db.has_column("Bank Connection", "needs_consent"):  # flag the logins already waiting on the person's OK
		frappe.db.sql("""UPDATE `tabBank Connection` SET needs_consent=1
			WHERE details_error LIKE %s""", ("%Allow loans and investments%",))
