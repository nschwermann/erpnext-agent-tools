"""Install-time setup: the custom fields the QBO migrator stamps on what it creates."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# Every doctype the migrator creates. `qbo_ref` is "<QBO entity>:<Id>", e.g. "Invoice:130".
QBO_DOCTYPES = [
	"Account", "Customer", "Supplier", "Item", "Fiscal Year",
	"Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry",
	"Period Closing Voucher", "Mode of Payment", "Payment Terms Template",
]


def custom_fields():
	field = {
		"fieldname": "qbo_ref",
		"label": "QBO Reference",
		"fieldtype": "Data",
		"read_only": 1,
		"no_copy": 1,
		"search_index": 1,
		"allow_on_submit": 1,
		"description": "QuickBooks Online entity and Id this record was migrated from",
	}
	return {dt: [field] for dt in QBO_DOCTYPES}


def after_install():
	create_custom_fields(custom_fields(), update=True)


def after_migrate():
	create_custom_fields(custom_fields(), update=True)
	frappe.db.commit()
