"""Frappe's own whitelisted methods, narrowed (hooks.py `override_whitelisted_methods`)."""

import frappe


@frappe.whitelist()
def get_password(doctype: str, name: str | int, fieldname: str):
	"""`frappe.client.get_password`, which hands any System Manager the decrypted password of any
	document, whether or not they may read it. Here they must also be able to read the document: a
	Bank Connection's Plaid token reads personal accounts, so it takes Personal Finance, as the
	doctype does. Administrator reads everything, as before."""
	frappe.only_for("System Manager")
	frappe.has_permission(doctype, "read", doc=name, throw=True)
	return frappe.get_lazy_doc(doctype, name).get_password(fieldname)
