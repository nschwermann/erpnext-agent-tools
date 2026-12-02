"""Once: holdings in personal (Money) accounts were stored with the default company, which Frappe
filled in for the empty one on insert, so the Money page's Investments view found none. Clear it."""


def execute():
	import frappe

	frappe.db.sql("""UPDATE `tabBank Holding` h JOIN `tabBank Connection Account` a
		ON a.plaid_account_id=h.plaid_account_id AND a.parenttype='Bank Connection' AND a.parent=h.connection
		SET h.company=NULL WHERE a.status='Money' AND IFNULL(h.company, '')!=''""")
