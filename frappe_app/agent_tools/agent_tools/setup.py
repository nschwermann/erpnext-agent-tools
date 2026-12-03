"""Install-time setup: the QBO reference field, the bank queue's fields and indexes, the roles, and the rules engine's user."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# Every doctype the migrator creates. `qbo_ref` is "<QBO entity>:<Id>", e.g. "Invoice:130".
QBO_DOCTYPES = [
	"Account", "Customer", "Supplier", "Item", "Fiscal Year",
	"Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry",
	"Period Closing Voucher", "Mode of Payment", "Payment Terms Template",
]


QUEUE_FIELDS = [
	{
		"fieldname": "agent_queue_state",
		"label": "Agent Queue",
		"fieldtype": "Select",
		"options": "Not Examined\nProposed\nNeeds Person\nReconciled",
		"default": "Not Examined",
		"insert_after": "status",
		"read_only": 1,
		"allow_on_submit": 1,
		"no_copy": 1,
		"in_standard_filter": 1,
		"in_list_view": 1,
		"description": "Where this line is in the bank queue. Set by the rules engine and by proposal reviews, never by hand.",
	},
	{
		"fieldname": "agent_queue_reason",
		"label": "Agent Queue Reason",
		"fieldtype": "Small Text",
		"insert_after": "agent_queue_state",
		"read_only": 1,
		"allow_on_submit": 1,
		"no_copy": 1,
		"depends_on": "eval:doc.agent_queue_state=='Needs Person'",
		"description": "Why the line needs a person: what the rules engine couldn't decide, or the rejected proposal",
	},
]

# Composite indexes the queue reads by. Frappe only declares single-column indexes, so they're added here.
INDEXES = {
	"Bank Transaction": [
		["agent_queue_state", "date", "name"],   # the sweep and the needs-person list: keyset by (date, name)
		["status", "agent_queue_state"],         # the health check
		["status", "date", "name"],              # list_bank_transactions
		["deposit", "date"],                     # transfer mirrors: the opposite amount within 5 days
		["withdrawal", "date"],
		["transaction_id"],                      # bank feeds: a line already imported is never imported twice
	],
	"Sales Invoice": [["outstanding_amount", "docstatus"]],     # the engine's invoice-payment check, per line
	"Purchase Invoice": [["outstanding_amount", "docstatus"]],
	"Agent Proposal": [
		["bank_transaction", "status"],          # open and rejected proposals per line
		["other_bank_transaction", "status"],
		["status", "tier", "transaction_date", "name"],   # review_queue: open proposals by tier, oldest first
	],
}


def indexes():
	for doctype, sets in INDEXES.items():
		for fields in sets:
			frappe.db.add_index(doctype, fields, "agent_" + "_".join(fields) + "_index")


def engine_user():
	"""The user the background sweep files proposals as: Agent and Auditor, no password, no keys.

	Not the reviewer, so whoever reviews can approve what it files."""
	from agent_tools.bank_queue import ENGINE_USER

	if frappe.db.exists("User", ENGINE_USER):
		user = frappe.get_doc("User", ENGINE_USER)
	else:
		user = frappe.get_doc({"doctype": "User", "email": ENGINE_USER, "first_name": "Rules Engine",
							   "user_type": "System User", "send_welcome_email": 0})
		user.flags.ignore_password_policy = True
		user.insert(ignore_permissions=True)
	user.add_roles("Agent", "Auditor")


def number_card():
	if frappe.db.exists("Number Card", "Bank lines in no state"):
		return
	frappe.get_doc({"doctype": "Number Card", "name": "Bank lines in no state", "label": "Bank lines in no state",
					"type": "Custom", "method": "agent_tools.bank_queue.number_card", "document_type": "Bank Transaction",
					"is_public": 1, "show_full_number": 1, "color": "#E24C4C"}).insert(ignore_permissions=True)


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
	fields = {dt: [field] for dt in QBO_DOCTYPES}
	fields["Bank Transaction"] = QUEUE_FIELDS
	return fields


ROLES = {
	"Agent": "Reads the books and files Agent Proposals. Pair it with Auditor; never with a role that writes.",
	"Agent Approver": "Approves or rejects Agent Proposals. Approval runs with this person's own permissions.",
	"Personal Finance": "The owner's personal money: the Money page, balances, holdings and payments due. Never give it "
						"to an accountant or an agent; they read the Owner Activity report.",
	"Owner Agent": "The owner's own agent, on top of Agent and Auditor: reads Money and categorizes, splits and budgets "
				   "there as the owner would. Not bank logins, not what the accountant sees. Never give it to the "
				   "accountant's agent.",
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
	{"fieldname": "agent_concerns", "label": "Concerns", "width": 90},
	{"fieldname": "name", "label": "Review", "width": 170},
]


def list_columns():
	"""Set the proposal list's columns, unless someone has already chosen columns that include the decision."""
	import json

	if frappe.db.exists("List View Settings", "Agent Proposal"):
		settings = frappe.get_doc("List View Settings", "Agent Proposal")
		if '"Review"' in (settings.fields or "") and '"agent_concerns"' in (settings.fields or ""):
			return
	else:
		settings = frappe.new_doc("List View Settings")
		settings.name = "Agent Proposal"
	settings.fields = json.dumps(PROPOSAL_COLUMNS)
	settings.disable_comment_count = 1
	settings.save(ignore_permissions=True)


def setup():
	create_custom_fields(custom_fields(), update=True)
	indexes()
	roles()
	agent_reads()
	engine_user()
	list_columns()
	number_card()
	from agent_tools.money import api as money

	money.seed_categories()
	frappe.db.commit()
	from agent_tools import slim

	slim.apply()  # only where site config has agent_tools_slim


def after_install():
	setup()


def after_migrate():
	setup()
