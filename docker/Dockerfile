# ERPNext v16 with the agent_tools app baked in.
FROM frappe/erpnext:v16.60.0

WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:frappe frappe_app/agent_tools apps/agent_tools
RUN env/bin/pip install --no-cache-dir -e apps/agent_tools \
 && ln -s /home/frappe/frappe-bench/apps/agent_tools/agent_tools/public assets/agent_tools \
 && printf 'frappe\nerpnext\nagent_tools\n' > sites/apps.txt
