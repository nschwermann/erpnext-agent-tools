"""Install-time setup: the QBO reference field, and the Agent and Agent Approver roles."""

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


ROLES = {
	"Agent": "Reads the books and files Agent Proposals. Pair it with Auditor; never with a role that writes.",
	"Agent Approver": "Approves or rejects Agent Proposals. Approval runs with this person's own permissions.",
}

# Read access the Agent role adds on top of Auditor, which already covers the ledgers and reports.
AGENT_READS = [
	"Bank", "Bank Account", "Bank Transaction", "Bank Transaction Rule", "Sales Invoice", "Payment Entry",
	"Customer", "Supplier", "Customer Group", "Supplier Group", "Item", "Mode of Payment",
]


def roles():
	for name, description in ROLES.items():
		if not frappe.db.exists("Role", name):
			frappe.get_doc({"doctype": "Role", "role_name": name, "desk_access": 1, "description": description}).insert()


def agent_reads():
	from frappe.permissions import add_permission

	for doctype in AGENT_READS:
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": "Agent", "permlevel": 0}):
			add_permission(doctype, "Agent")  # read-only by default


# What a reviewer scans first: when, what, how much, and what the agent decided.
PROPOSAL_COLUMNS = [
	{"fieldname": "transaction_date", "label": "Date", "width": 105},
	{"fieldname": "amount", "label": "Amount", "width": 110},
	{"fieldname": "decision", "label": "Decision", "width": 300},
	{"fieldname": "confidence", "label": "Confidence"},
	{"fieldname": "status_field", "label": "Status"},
	{"fieldname": "name", "label": "Review", "width": 170},
]


def list_columns():
	"""Set the proposal list's columns, unless someone has already chosen columns that include the decision."""
	import json

	if frappe.db.exists("List View Settings", "Agent Proposal"):
		settings = frappe.get_doc("List View Settings", "Agent Proposal")
		if '"Review"' in (settings.fields or ""):
			return
	else:
		settings = frappe.new_doc("List View Settings")
		settings.name = "Agent Proposal"
	settings.fields = json.dumps(PROPOSAL_COLUMNS)
	settings.disable_comment_count = 1
	settings.save(ignore_permissions=True)


def setup():
	create_custom_fields(custom_fields(), update=True)
	roles()
	agent_reads()
	list_columns()
	frappe.db.commit()


def after_install():
	setup()


def after_migrate():
	setup()
