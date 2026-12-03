app_name = "agent_tools"
app_title = "Agent Tools"
app_publisher = "Anumatech"
app_description = "Approval-gated, audited agent access to ERPNext"
app_license = "mit"
required_apps = ["erpnext"]

after_install = "agent_tools.setup.after_install"
after_migrate = "agent_tools.setup.after_migrate"

before_request = ["agent_tools.audit.before_request", "agent_tools.tick.on_request"]
after_request = ["agent_tools.audit.after_request"]
# The owner's agent's personal-money calls are in the Agent Action Log for the owner alone (audit.py).
permission_query_conditions = {"Agent Action Log": "agent_tools.audit.query_conditions"}
has_permission = {"Agent Action Log": "agent_tools.audit.has_permission"}
# The owner lands on Money (money/api.py); Money and the business books are two apps on the apps screen.
boot_session = "agent_tools.money.api.boot"
# Two homes: Money (the owner's personal finance) and Business (the books). Each is on the apps screen
# for whoever may open it; the owner switches between them at the top of either page.
add_to_apps_screen = [
	{"name": "agent_tools", "logo": "/assets/agent_tools/images/money.svg", "title": "Money",
	 "route": "/desk/money", "has_permission": "agent_tools.money.api.has_app_permission", "sequence_id": 0},
	{"name": "agent_tools_business", "logo": "/assets/agent_tools/images/business.svg", "title": "Business",
	 "route": "/desk/business", "has_permission": "agent_tools.business.has_app_permission", "sequence_id": 1},
]

# frappe.client.get_password also checks read permission on the document (overrides.py).
override_whitelisted_methods = {"frappe.client.get_password": "agent_tools.overrides.get_password"}

app_include_js = ["/assets/agent_tools/js/review.js", "/assets/agent_tools/js/bank_connect.js", "/assets/agent_tools/js/home.js",
				  "/assets/agent_tools/js/banking.js"]
app_include_css = ["/assets/agent_tools/css/agent_tools.css"]

# The payee index learns from every submitted or cancelled journal entry.
# Every submitted bank line joins the bank queue, and a reconciliation updates its state.
doc_events = {
	"Journal Entry": {
		"on_submit": "agent_tools.payees.on_submit",
		"on_cancel": "agent_tools.payees.on_cancel",
	},
	"Bank Transaction": {
		"on_submit": "agent_tools.bank_queue.on_bank_transaction_submit",
		"on_update_after_submit": "agent_tools.bank_queue.on_bank_transaction_update",
	},
	# On a slimmed site (slim.py), new users get the module profile that hides unused modules.
	"User": {"before_insert": "agent_tools.slim.user_before_insert"},
}

# The backstop: every 15 minutes, examine any bank line still waiting (bank_queue.py).
scheduler_events = {
	"cron": {
		"*/15 * * * *": ["agent_tools.bank_queue.scheduled"],
	},
	# Bank feeds: sync every Plaid connection while the site is awake (plaid.py).
	"hourly_long": ["agent_tools.plaid.scheduled"],
	# Off-site backup to S3/R2, when BACKUP_S3_* is set (backup.py).
	"daily_long": ["agent_tools.backup.daily", "agent_tools.plaid.scheduled_details"],
}
