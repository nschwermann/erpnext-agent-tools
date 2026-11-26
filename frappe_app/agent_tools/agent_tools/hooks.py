app_name = "agent_tools"
app_title = "Agent Tools"
app_publisher = "Anumatech"
app_description = "Approval-gated, audited agent access to ERPNext"
app_license = "mit"
required_apps = ["erpnext"]

after_install = "agent_tools.setup.after_install"
after_migrate = "agent_tools.setup.after_migrate"

before_request = ["agent_tools.audit.before_request"]
after_request = ["agent_tools.audit.after_request"]
app_include_js = ["/assets/agent_tools/js/review.js"]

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
}

# The backstop: every 15 minutes, examine any bank line still waiting (bank_queue.py).
scheduler_events = {
	"cron": {
		"*/15 * * * *": ["agent_tools.bank_queue.scheduled"],
	},
}
