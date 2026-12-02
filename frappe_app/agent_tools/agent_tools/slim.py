"""Trim a site down to bookkeeping: hide the ERPNext and Frappe modules it never opens, shut off
Frappe's Flow assistant, and stop the scheduled jobs that only serve what's hidden.

Opt-in: runs only when site config has `agent_tools_slim: 1` (the Railway image sets it), on
install and after every migrate, so an upgrade that brings a module or job back is trimmed again.

- **Modules** are hidden through a Module Profile given to every system user. In Frappe v16 that
  is navigation only (`frappe.utils.modules.is_module_visible`): documents in a hidden module,
  such as the Customers and Items the migration creates, still open from links and search.
- **Flow** is shut off by permission. One Custom DocPerm per Flow doctype replaces the standard
  ones and grants nothing, so only Administrator keeps access: the assistant launcher, its pages
  and its API refuse everyone else. Its server process never starts either, because start.sh sets
  `flow_server_manager` to `supervisor` and nothing supervises it.
- **Jobs**: each one stopped is a job the 6-hourly tick no longer runs.
- **Onboarding**: every "Getting started" checklist is marked done (they cover hidden modules).
- **Landing page**: Accounting, with ERPNext's Home hidden; its widgets read orders and stock.
- **Business sidebar**: the Accounts sidebar drops payment entries, purchase invoices and budgeting,
  and gains the Business and Banking pages (`business_sidebar`).
"""

import frappe

PROFILE = "Bookkeeping"

# Everything not listed here stays visible: Accounts, Setup (Home), Agent Tools, ERPNext
# Integrations (bank feeds), and Frappe's Core, Custom, Desk, Integrations, Users and System.
HIDDEN_MODULES = [
	# ERPNext
	"Assets", "Bulk Transaction", "Buying", "CRM", "Communication", "EDI", "Maintenance",
	"Manufacturing", "Portal", "Projects", "Quality Management", "Regional", "Selling", "Stock",
	"Subcontracting", "Support", "Telephony", "Utilities",
	# Frappe
	"Automation", "Build", "Contacts", "Data", "Email", "Flow", "Geo", "Printing", "Studio",
	"Website", "Workflow",
]

# Where people land, and the workspaces whose widgets read doctypes a bookkeeping user can't:
# ERPNext's Home has cards for sales and purchase orders, deliveries and stock value ("Bin").
LANDING = "Accounting"
HIDDEN_WORKSPACES = ["Home"]
DROPPED_BLOCKS = {"ERPNext Settings": [("chart", "Top Customers")]}  # from Delivery Notes

# The business side (the Accounts sidebar, where the books open): what an owner coming from QuickBooks
# doesn't use is hidden (payment entries, purchase invoices, budgeting), and the Business and Banking
# pages are added under Home. Navigation only: the doctypes still open from links and search, and the
# agent's Record Payment proposals still create Payment Entries.
HIDDEN_WORKSPACES += ["Payments"]  # payment entry totals and charts
DROPPED_BLOCKS.update({
	"Accounting": [("number_card", "Total Incoming Bills"), ("number_card", "Total Incoming Payment")],
	"Financial Reports": [("chart", "Budget Variance")],
})
BUSINESS_SIDEBAR = "Accounts"
BUSINESS_HIDDEN = {
	("DocType", "Purchase Invoice"), ("DocType", "Payment Entry"), ("DocType", "Budget"),
	("DocType", "Cost Center Allocation"), ("DocType", "Monthly Distribution"), ("Report", "Budget Variance Report"),
}
BUSINESS_HIDDEN_SECTIONS = {"Budgeting"}
BUSINESS_PAGES = [("Business", "business", "briefcase"), ("Banking", "bank-register", "bank")]  # label, page, icon

# Scheduled jobs for hidden features, by method prefix.
STOPPED_JOBS = (
	"erpnext.assets.", "erpnext.buying.", "erpnext.crm.", "erpnext.manufacturing.",
	"erpnext.projects.", "erpnext.quality_management.", "erpnext.selling.", "erpnext.stock.",
	"erpnext.support.", "erpnext.utilities.doctype.video.",
	"erpnext.setup.doctype.company.company.cache_companies_monthly_sales_history",
	"erpnext.setup.doctype.email_digest.",
	"frappe.flow.",
	"frappe.integrations.doctype.google_calendar.",
	"frappe.email.doctype.email_account.email_account.",  # pulling mail; no inbound accounts here
	"frappe.website.",
	"frappe.utils.telemetry.",
	"frappe.utils.change_log.check_for_update",
)


def enabled() -> bool:
	return bool(frappe.conf.get("agent_tools_slim"))


def apply():
	if not enabled():
		return
	module_profile()
	for user in frappe.get_all("User", {"user_type": "System User", "name": ("!=", "Guest")}, pluck="name"):
		assign_profile(frappe.get_doc("User", user))
	close_flow()
	stop_jobs()
	finish_onboarding()
	workspaces()
	business_sidebar()
	frappe.db.set_single_value("System Settings", "enable_telemetry", 0)
	frappe.db.commit()
	frappe.clear_cache()


def module_profile():
	modules = [m for m in HIDDEN_MODULES if frappe.db.exists("Module Def", m)]
	profile = (frappe.get_doc("Module Profile", PROFILE) if frappe.db.exists("Module Profile", PROFILE)
			   else frappe.get_doc({"doctype": "Module Profile", "module_profile_name": PROFILE}))
	if sorted(d.module for d in profile.block_modules) != sorted(modules):
		profile.set("block_modules", [{"module": m} for m in modules])
		profile.save(ignore_permissions=True)


def assign_profile(user):
	"""Give `user` the profile unless they already have another one."""
	if user.module_profile and user.module_profile != PROFILE:
		return
	user.module_profile = PROFILE
	user.default_workspace = user.default_workspace or LANDING
	user.flags.ignore_password_policy = True
	user.save(ignore_permissions=True)  # User.validate copies the profile's blocked modules


def user_before_insert(doc, method=None):
	"""New system users start with the profile too."""
	if enabled() and doc.user_type == "System User" and not doc.module_profile:
		doc.module_profile = PROFILE
		doc.default_workspace = doc.default_workspace or LANDING


def workspaces():
	"""Hide ERPNext's generic Home and drop widgets that read hidden doctypes. Done as site
	customizations (Custom Workspace), which upgrades leave alone. A Workspace Manager, such as
	Administrator, still sees a hidden workspace, marked hidden."""
	import json

	for name in HIDDEN_WORKSPACES:
		_customize(name, visibility="Hidden")
	for name, blocks in DROPPED_BLOCKS.items():
		content = json.loads(frappe.db.get_value("Workspace", name, "content") or "[]")
		kept = [b for b in content if (b.get("type"), (b.get("data") or {}).get(f"{b.get('type')}_name")) not in blocks]
		if len(kept) != len(content):
			_customize(name, content=json.dumps(kept))


def business_sidebar():
	"""Arrange the Accounts sidebar for the business, in the site's layer (Custom Sidebar), which
	upgrades leave alone: hide BUSINESS_HIDDEN and the budgeting section, and add BUSINESS_PAGES after
	Home. Starts from the layer as it stands, so whatever else the site arranged is kept; saves only
	when something changes. A person's own arrangement, if they made one, still wins for them."""
	try:
		from frappe.desk.doctype.custom_sidebar.custom_sidebar import layer_arrangement, save_site_sidebar
	except ImportError:  # a Frappe without module sidebars
		return
	if not frappe.db.exists("Module Def", BUSINESS_SIDEBAR):
		return
	rows = layer_arrangement(BUSINESS_SIDEBAR, None)
	if not rows:
		return
	changed = False
	for row in rows:
		hide = ((row.get("link_type"), row.get("link_to")) in BUSINESS_HIDDEN if row.get("type") == "Link"
				else row.get("type") == "Section Break" and row.get("label") in BUSINESS_HIDDEN_SECTIONS)
		if hide and not row.get("hidden"):
			row["hidden"], changed = 1, True
	at = next((i + 1 for i, r in enumerate(rows) if r.get("link_type") == "Workspace" and r.get("link_to") == LANDING), 0)
	for label, page, icon in BUSINESS_PAGES:
		if not frappe.db.exists("Page", page) or any(r.get("link_type") == "Page" and r.get("link_to") == page for r in rows):
			continue
		rows.insert(at, {"type": "Link", "label": label, "link_type": "Page", "link_to": page, "icon": icon,
						 "added": 1, "child": 0, "hidden": 0})
		at, changed = at + 1, True
	if changed:
		save_site_sidebar(BUSINESS_SIDEBAR, rows)


def _customize(workspace, **values):
	if not frappe.db.exists("Workspace", workspace):
		return
	doc = (frappe.get_doc("Custom Workspace", workspace) if frappe.db.exists("Custom Workspace", workspace)
		   else frappe.get_doc({"doctype": "Custom Workspace", "workspace": workspace}))
	if all(doc.get(k) == v for k, v in values.items()) and not doc.is_new():
		return
	doc.update(values)
	doc.save(ignore_permissions=True)


def close_flow():
	for doctype in frappe.get_all("DocType", {"module": "Flow", "istable": 0}, pluck="name"):
		rows = frappe.get_all("Custom DocPerm", {"parent": doctype}, ["name", "role", "read"])
		if len(rows) == 1 and rows[0].role == "System Manager" and not rows[0].read:
			continue
		for row in rows:
			frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
		frappe.get_doc({"doctype": "Custom DocPerm", "parent": doctype, "parenttype": "DocType",
						"parentfield": "permissions", "role": "System Manager", "permlevel": 0,
						"read": 0}).db_insert()
		frappe.clear_cache(doctype=doctype)


def finish_onboarding():
	"""Mark every "Getting started" checklist done. They walk through buying, selling, stock and the
	rest, and checking a step reads its doctype: the home page's checklist asks for Purchase Orders,
	which a bookkeeping user can't read, and shows a permission error."""
	for name in frappe.get_all("Module Onboarding", {"is_complete": 0}, pluck="name"):
		frappe.db.set_value("Module Onboarding", name, "is_complete", 1)


def stop_jobs():
	for job in frappe.get_all("Scheduled Job Type", {"stopped": 0}, ["name", "method"]):
		if job.method.startswith(STOPPED_JOBS):
			frappe.db.set_value("Scheduled Job Type", job.name, "stopped", 1)
