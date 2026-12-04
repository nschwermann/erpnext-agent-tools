"""Once: read again from the start every connection with a personal (Money) account, so the lines
already pending at the bank show in Money. The sync used to skip pending lines, and Plaid lists a
pending line only once (when it's added). A rerun imports nothing twice: each line is known by its
Plaid id. The next hourly sync does the reading."""


def execute():
	import frappe

	if not frappe.db.table_exists("Bank Connection Account"):
		return
	names = set(frappe.get_all("Bank Connection Account", {"parenttype": "Bank Connection", "money": 1}, pluck="parent"))
	for name in names:
		frappe.db.set_value("Bank Connection", name, "sync_cursor", "", update_modified=False)
