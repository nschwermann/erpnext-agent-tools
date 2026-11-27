# erpnext-agent-tools

Move a QuickBooks Online company to [ERPNext](https://erpnext.com) with its **full history**, proven correct against QuickBooks' own numbers. Then let AI agents work the books, **read-only by default, writing only through proposals a person approves inside ERPNext, with every call audited**.

## Videos

Each one is narrated, and what's on screen comes from real runs.

[![The migration: QuickBooks trial balance and ERPNext trial balance, both $51,090.83](docs/media/migration-demo-poster.jpg)](docs/media/migration-demo.mp4)

▶ **[The migration](docs/media/migration-demo.mp4)** (2:03): a QuickBooks sandbox company with three fiscal years of history, migrated into an empty ERPNext, then checked account by account.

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
- **Rules first, AI for the rest.** A rules engine inside ERPNext decides the repeat work with no model at all: your bank rules, transfers and card payments, matches to existing payments, and each payee's history. Every proposal gets a score computed by the server from the evidence, so the same evidence always gets the same score, and a tier: Bulk, Review or Hold. The agent works only what the rules leave.
- **Domain tools, not CRUD.** `run_rules`, `list_needs_person`, `queue_health`, `review_queue`, `flag_proposal`, `list_bank_transactions`, `match_candidates`, `similar_history` (how this payee was posted before), `trial_balance`, `general_ledger`, and `propose_categorization`, `propose_match`, `propose_payment`, `propose_transfer`, `propose_bank_rule`, `propose_journal_entry`, `propose_party`. The calling agent does the reasoning; the server needs no LLM key.

On the demo company (a 13-line checking statement and a 3-line Mastercard statement), the rules engine filed 14 scored proposals with no model at all: 7 Bulk, 4 Review, 3 Hold. That includes four matches to existing payments, the card payment paired across both statements, and Chin's Gas to Fuel from 30 of 31 past uses. It held a check whose number didn't match the payment, and a car-wash charge already booked on the card. It left one line, a never-seen payee, for Claude, which declined to guess and asked the question that settles it. Nothing posted until approved in ERPNext.

```sh
uv run eat agent provision                                   # read-only agent user; key saved to $EAT_DATA_DIR
uv run eat bank import demo/bank/checking-2026-11.csv --account "Checking - SCU3"
uv run eat agent rules                                       # the rules engine: no model, every proposal scored
uv run eat agent queue-health                                # bank lines in no state: must be 0
claude --mcp-config demo/agent/mcp.json "$(cat demo/agent/work-the-bank-queue.md)"
```

**No bank line is missed.** Every bank line is in exactly one state: Not Examined, Proposed, Needs Person (with the reason) or Reconciled. On a site that opts in (`bench --site <site> set-config agent_tools_queue_enabled 1`), importing a statement queues the rules engine in the background, and a sweep every 15 minutes is the backstop. `eat agent rules` runs it now, a batch at a time, until nothing is left. The lines that need a person are listed a page at a time (`eat agent needs-person`, MCP `list_needs_person`). `eat agent queue-health` (and the Bank Queue Health report in Desk) counts unreconciled lines in no state, which must be 0. How it works is in [`docs/plan.md`](docs/plan.md#the-bank-queue-no-line-is-missed).

Then review at http://localhost:8080/desk/agent-proposal: approve one, or select several and approve in bulk.

**How the agent connects.** The MCP client (Claude Code, here) starts `eat mcp` and talks to it over stdio. `eat mcp` is a thin adapter: each tool is one call to the `agent_tools` app's API, made with the agent user's key. It holds no authority of its own; the roles, the 403, approval and the audit log are all enforced inside ERPNext. Today the key is a static Frappe API key, saved by `eat agent provision`, which is fine for local development. **Before production it will be replaced with OAuth** (expiring, revocable tokens, with the MCP server hosted next to ERPNext). The reasoning is in [`docs/plan.md`](docs/plan.md#agent-tools-mcp).

The design is in [`docs/plan.md`](docs/plan.md).

**What the agent loop costs.** `bench/` runs synthetic December statements for the sandbox company through the whole pipeline: the rules engine, then Claude on the leftovers through `eat mcp`. There are 300- and 1,000-line months, and every line has its answer.

| Lines a month | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 |
|---|---|---|---|
| 300 | $0.02 | $0.19 | $0.83 ($0.33 at low effort) |
| 1,000 | $0.08 | $0.31 | $1.23 |

The rules engine filed about 87% of the lines. Accuracy and what drives the cost are in [`bench/results/report.md`](bench/results/report.md). To reproduce on the benchmark's own site (port 8082; it never touches `demo.localhost`), see [`bench/README.md`](bench/README.md):

```sh
bench/site.sh && python3 bench/generate.py && bench/site.sh seed   # once: the site, the data, a year of history
bench/run_all.sh                                                    # every trial; needs ANTHROPIC_API_KEY
```

## Compared with Frappe's built-in Flow

Frappe v16.60 added [Flow](https://docs.frappe.io/framework/flow/introduction), an AI assistant in Desk (in beta). It's documented under the Frappe Framework, not ERPNext. You connect a model provider, chat with an agent, and the agent reads and writes records with the permissions of the person chatting, asking them to confirm each write. Custom agents can run on a schedule or when a document changes. It's a good general assistant. The bookkeeping agent here makes different choices:

| | Frappe Flow | erpnext-agent-tools |
|---|---|---|
| Who the agent is | The person chatting, with all their permissions | Its own user, read-only; a direct write gets a 403 |
| How a write gets approved | The same person clicks confirm in the chat | A Proposal that can't be changed once filed, approved in Desk by someone with the Agent Approver role |
| Audit | Run and session history | An append-only Action Log of every call, including the denied ones |
| Routine bank lines | The model handles each one | The rules engine files most with no model, and the server scores each proposal from the evidence |
| Where the LLM key lives | In ERPNext, on the server | With the agent's client; ERPNext holds none |

**Why the last row matters.** AI keys are a prime target right now: in October 2026, a breach at a hosting platform exposed customers' environment variables, and the platform believes the attackers were after AI keys to run model-distillation attacks ([the platform's incident report](https://blog.railway.com/p/incident-report-october-security-incident)). Flow stores a provider key the way Frappe stores every password field: encrypted with Fernet in the `__Auth` table, and shown as asterisks in the UI and API. The encryption key sits in the same site's `site_config.json`, next to the database password, and `bench backup` saves a copy of that file with each backup. So the key is safe in a leaked database dump on its own. It isn't safe from anyone with access to the server's files or a full backup set: we stored a dummy key through Flow's provider doctype and decrypted it with the key from `site_config.json` alone. That's how most web apps hold secrets; the point is where the key sits.

Here, the model runs in the MCP client, on each person's own machine, and `eat mcp` reaches ERPNext with the agent user's Frappe key, which can only read and file proposals. Someone who breaches the ERP server finds no LLM key to steal. The client can hold no static LLM key either: Claude Code signs in with OAuth, and on macOS it keeps the expiring, revocable token in the Keychain. On a machine behind a firewall with nothing exposed to the internet, there is no single store of keys to raid; an attacker has to compromise each person's machine. A subscription sign-in is also rate-limited, which makes it a poor source for distillation at scale. Signing in with OAuth rather than pasting a raw API key is a setup rule for each person, not something the server can enforce. (The agent's Frappe key moves to OAuth before production too, as "How the agent connects" above says.)

## Quick start

Requires Docker, [uv](https://docs.astral.sh/uv/), a QuickBooks Online company (an Intuit developer sandbox works), and the 1Password CLI for its credentials.

```sh
docker compose -f docker/compose.yml up -d --build      # ERPNext v16 at http://localhost:8080
uv sync
export EAT_QBO_REDIRECT_URI=https://<your-callback>      # a redirect URL registered on your Intuit app
uv run eat qbo auth-url                                 # then `eat qbo exchange ...` after consent
export EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin
uv run eat migrate extract && uv run eat migrate plan    # review the plan before applying
uv run eat migrate apply && uv run eat migrate verify
```

Or run the whole demo with `demo/migrate-demo.sh` (see [`demo/README.md`](demo/README.md)). Snapshots, plans and reports are written to `$EAT_DATA_DIR` (default `~/.local/share/eat`), never into the repo.

## Tests

```sh
uv run pytest                    # 124 unit tests, under a second, no network
uv run pytest -m integration     # against the local ERPNext: the agent safety model, then both migrations, verified
EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_bank_queue_live.py   # the bank queue, on a scratch site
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
| `bench/` | The agent-loop benchmark: synthetic statements with answers, the trial pipeline, raw runs and the report |
