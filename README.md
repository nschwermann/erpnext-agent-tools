# erpnext-agent-tools

Move a QuickBooks Online company to [ERPNext](https://erpnext.com) with its **full history**, proven correct against QuickBooks' own numbers. Then let AI agents work the books, **read-only by default, writing only through proposals a person approves inside ERPNext, with every call audited**.

[![Demo: QuickBooks trial balance and ERPNext trial balance, both $51,090.83](docs/media/migration-demo-poster.jpg)](docs/media/migration-demo.mp4)

▶ **[Watch the two-minute narrated demo](docs/media/migration-demo.mp4)**: a QuickBooks sandbox company with three fiscal years of history, migrated into an empty ERPNext, then checked account by account.

## What it does today

```
eat migrate extract   # read-only snapshot of QuickBooks: every record, monthly trial balances, the journal
eat migrate plan      # the dry run: every document to be created, in order, for review
eat migrate apply     # write it to ERPNext: idempotent, resumable, every document stamped with its QBO id
eat migrate verify    # QuickBooks' trial balance vs ERPNext's, account by account, at every month-end
```

On the demo company: 512 documents in about 25 seconds, and a **0.00 difference on every account at all 35 month-ends** from January 2024 to November 2026, including Retained Earnings across two year-ends. Every customer and vendor balance matches too.

## What QuickBooks' API hides

A naive migration doesn't balance. The parts that took work:

- **Transactions the API can't read.** Sales tax payments and inventory adjustments don't exist as API entities. They're rebuilt from QuickBooks' journal report.
- **Postings behind a document.** Selling inventory makes QuickBooks post cost of goods sold that isn't on the invoice. A residual journal entry adds exactly what the journal shows.
- **Incomplete records.** Some API bodies come back without their line items. They're rebuilt from the journal.
- **Structural differences.** QuickBooks lets a parent account carry its own postings and lets names repeat under different parents; ERPNext allows neither. Parents become a group plus an "(Other)" account, and duplicate names get their path.
- **Year-end.** QuickBooks rolls each year into Retained Earnings implicitly. The migrator closes each finished year with a Period Closing Voucher, and verification compares on QuickBooks' basis.
- **The bank-feed review queue.** It isn't in QuickBooks' public API at all. In ERPNext, bank transactions are ordinary API documents, which is what the agent tools build on.

Anything that can't be mapped exactly lands in `unmapped.csv` for a person to decide. Nothing is guessed.

## Agent tools on ERPNext

An MCP server (`eat mcp`) plus the `agent_tools` Frappe app, so any MCP client can work the books safely:

- **Read-only, enforced by the server.** The agent's ERPNext user can read ledgers and create *Agent Proposals*, and nothing else. A direct write with its API key gets a 403.
- **Approval in ERPNext.** A person with the Agent Approver role approves proposals in ERPNext's own UI, one at a time or in bulk.
- **Audited inside your own ERP.** Every request the agent makes, allowed or denied, is logged server-side in an append-only Agent Action Log.
- **What you approve is what runs.** The server writes each proposal's preview from its payload, and nobody, Administrator included, can edit a proposal after it's filed.
- **Domain tools, not CRUD.** `list_bank_transactions`, `match_candidates`, `similar_history` (how this payee was posted before), `trial_balance`, `general_ledger`, and `propose_categorization`, `propose_match`, `propose_transfer`, `propose_bank_rule`, `propose_journal_entry`, `propose_party`. The calling agent does the reasoning; the server needs no LLM key.

On the demo company, Claude Code with only these tools worked a 14-line bank statement in one pass: it matched four lines to existing payments, categorized five from payee history (30 of 31 past Chin's Gas charges went to Fuel), proposed a transfer and three bank rules, and left four for a person with the question that would settle each. Nothing posted until approved in ERPNext.

```sh
uv run eat agent provision                                   # read-only agent user; key saved to $EAT_DATA_DIR
uv run eat bank import demo/bank/checking-2026-11.csv --account "Checking - SCU3"
claude --mcp-config demo/agent/mcp.json "$(cat demo/agent/work-the-bank-queue.md)"
```

Then review at http://localhost:8080/desk/agent-proposal: approve one, or select several and approve in bulk.

The design is in [`docs/plan.md`](docs/plan.md).

## Quick start

Requires Docker, [uv](https://docs.astral.sh/uv/), a QuickBooks Online company (an Intuit developer sandbox works), and the 1Password CLI for its credentials.

```sh
docker compose -f docker/compose.yml up -d --build      # ERPNext v16 at http://localhost:8080
uv sync
uv run eat qbo auth-url                                 # then `eat qbo exchange ...` after consent
export EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin
uv run eat migrate extract && uv run eat migrate plan    # review the plan before applying
uv run eat migrate apply && uv run eat migrate verify
```

Or run the whole demo with `demo/migrate-demo.sh` (see [`demo/README.md`](demo/README.md)). Snapshots, plans and reports are written to `$EAT_DATA_DIR` (default `~/.local/share/eat`), never into the repo.

## Tests

```sh
uv run pytest                    # 63 unit tests, under a second, no network
uv run pytest -m integration     # against the local ERPNext: the agent safety model, then both migrations, verified
```

The unit tests run on a small synthetic company built to contain every edge case above, with an in-memory fake of ERPNext for the apply step.

## Layout

| Path | What |
|---|---|
| `src/eat/qbo/` | Read-only QuickBooks client and snapshot extractor |
| `src/eat/migrate/` | Mapping, plan, apply, verify |
| `src/eat/erp/` | ERPNext REST client |
| `src/eat/mcp/` | MCP server for agents (stdio), as the read-only agent user |
| `src/eat/bank.py` | Bank statement CSV import |
| `frappe_app/agent_tools/` | Frappe app installed into ERPNext |
| `docker/` | Local ERPNext v16 with the app |
| `scripts/seed_sandbox.py` | Posts multi-year history into an Intuit *sandbox* (the only code that writes to QuickBooks) |
| `demo/` | Demo script, runbook, the video's sources, a synthetic bank statement and the agent's MCP config |
