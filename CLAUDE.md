# erpnext-agent-tools

Migrates QuickBooks Online books to ERPNext (full history, verified to the cent), then gives agents tools on ERPNext that are read-only by default, write only through human-approved proposals, and log every call inside ERPNext.

Project status, the commercial context and the owner's checklist live in the Brain note `[[ERPNext Agent Tools]]` (Obsidian vault; resolve per `~/.claude/CLAUDE.md`). This repo owns the code and the technical docs. The design is in `docs/plan.md`.

## Rules for this repo
- **This repo will be public.** Never commit credentials, real company data, or anything from a real QBO snapshot. Snapshots, plans and run journals go to `$EAT_DATA_DIR` (default `~/.local/share/eat`). Tests and demos use synthetic data or the Intuit sandbox company only.
- **QBO is read-only here.** The migrator only reads from QuickBooks. It never writes back.
- **The agent never writes ledgers directly.** Agent tools create `Agent Proposal` documents; a human with the `Agent Approver` role applies them. Don't add a tool that bypasses this.
- **Every write is idempotent.** Each migrated document carries `qbo_ref` (`<QBO entity>:<Id>`); a rerun skips what exists.
- QBO credentials come from 1Password (`op read`), item from `EAT_QBO_OP_ITEM` (default `claude_code_assist_sandbox`) in vault `EAT_QBO_OP_VAULT` (default `claude_code`, readable by the service account without a prompt). Set `QBO_CRED_FILE` to a 0600 JSON file to avoid a 1Password prompt per run.
- Python 3.11+, `uv`. Run tests with `uv run pytest`.
- After changing the Frappe app: `docker compose -f docker/compose.yml restart backend`; after changing a doctype JSON, also `bench --site demo.localhost migrate` in the backend container (bump the JSON's `modified`).
- Agent loop: `eat agent provision` (admin login) saves the agent's key to `$EAT_DATA_DIR/agent.json`; `eat bank import <csv> --account <ledger>`; the agent connects with `demo/agent/mcp.json`. The MCP server refuses any key holding more than Agent and Auditor, except the owner's own agent (`eat agent provision --owner`, role Owner Agent), which also gets the Money tools. The accountant's agent never gets Owner Agent; it reads `owner_activity`.
- Local ERPNext: `docker compose -f docker/compose.yml up -d` (http://localhost:8080, Administrator / admin); `docker/reset-site.sh` rebuilds the site empty. Migration loop: `eat migrate extract`, `plan`, `apply`, `verify` with `EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin`.
- Don't commit or push unless asked. The GitHub repo doesn't exist yet; it gets created when the owner says it's ready.
