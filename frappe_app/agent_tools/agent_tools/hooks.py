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
