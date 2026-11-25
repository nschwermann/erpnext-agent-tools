# agent_tools (Frappe app)

Installed into an ERPNext v16 bench. Adds:

- **Agent Proposal**: a change an agent wants made. Nothing posts until a person with the Agent Approver role approves it, and approval runs with that person's permissions.
- **Agent Action Log**: every API request made by an agent user, written server-side. Append-only.
- The **Agent** and **Agent Approver** roles. An agent user is Auditor plus Agent: read-only, except for filing proposals.
- The `qbo_ref` custom field the QuickBooks migrator stamps on every document it creates.

API (`agent_tools.api`): `propose`, `approve`, `reject`, `provision_agent`. Design: `../../docs/plan.md`.
