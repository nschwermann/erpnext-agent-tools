# erpnext-agent-tools

Move a QuickBooks Online company to [ERPNext](https://erpnext.com) with its **full history**, proven correct against QuickBooks' own numbers. Then let AI agents work the books, **read-only by default, writing only through proposals a person approves inside ERPNext, with every call audited**.

Businesses are leaving QuickBooks for ERPNext, an open-source ERP they can run themselves: their data stays theirs, and AI agents aren't boxed in by a walled garden. This project does both halves of that move. Each section below follows a chapter of the video.

[![The video: a verified QuickBooks to ERPNext migration and a safe AI bookkeeping agent](https://img.youtube.com/vi/cfwKiii5rdk/maxresdefault.jpg)](https://youtu.be/cfwKiii5rdk)

▶ **[Watch the video](https://youtu.be/cfwKiii5rdk)** (6:27). Narrated, and everything on screen comes from real runs on an Intuit sandbox company and synthetic bank statements.

| Chapter | Section |
|---|---|
| [0:22 The migration](https://youtu.be/cfwKiii5rdk?t=22) | [The migration](#the-migration) |
| [2:25 Rules first, AI for the rest](https://youtu.be/cfwKiii5rdk?t=145) | [Rules first, AI for the rest](#rules-first-ai-for-the-rest) |
| [3:19 The safety model](https://youtu.be/cfwKiii5rdk?t=199) | [The safety model](#the-safety-model) |
| [4:14 Choosing the model](https://youtu.be/cfwKiii5rdk?t=254) | [Choosing the model](#choosing-the-model) |
| [5:18 Scale and cost](https://youtu.be/cfwKiii5rdk?t=318) | [Scale and cost](#scale-and-cost) |

## The migration

▶ [Watch this chapter](https://youtu.be/cfwKiii5rdk?t=22) (0:22)

```
eat migrate extract   # read-only snapshot of QuickBooks: every record, monthly trial balances, the journal
eat migrate plan      # the dry run: every document to be created, in order, for review
eat migrate apply     # write it to ERPNext: idempotent, resumable, every document stamped with its QBO id
eat migrate verify    # QuickBooks' trial balance vs ERPNext's, account by account, at every month-end
```

On the demo company: 512 documents in about 25 seconds, and a **0.00 difference on every account at all 35 month-ends** from January 2024 to November 2026, including Retained Earnings across two year-ends. Every customer and vendor balance matches too.

### What QuickBooks' API hides

A naive migration doesn't balance. The parts that took work:

- **Transactions the API can't read.** Sales tax payments and inventory adjustments don't exist as API entities. They're rebuilt from QuickBooks' journal report.
- **Postings behind a document.** Selling inventory makes QuickBooks post cost of goods sold that isn't on the invoice. A residual journal entry adds exactly what the journal shows.
- **Incomplete records.** Some API bodies come back without their line items. They're rebuilt from the journal.
- **Structural differences.** QuickBooks lets a parent account carry its own postings and lets names repeat under different parents; ERPNext allows neither. Parents become a group plus an "(Other)" account, and duplicate names get their path.
- **Year-end.** QuickBooks rolls each year into Retained Earnings implicitly. The migrator closes each finished year with a Period Closing Voucher, and verification compares on QuickBooks' basis.
- **The bank-feed review queue.** It isn't in QuickBooks' public API at all. In ERPNext, bank transactions are ordinary API documents, which is what the agent tools build on.

Anything that can't be mapped exactly lands in `unmapped.csv` for a person to decide. Nothing is guessed.

## Rules first, AI for the rest

▶ [Watch this chapter](https://youtu.be/cfwKiii5rdk?t=145) (2:25)

An MCP server (`eat mcp`) plus the `agent_tools` Frappe app, so any MCP client can work the books safely.

- **The rules engine goes first, with no model.** It runs inside ERPNext and decides the repeat work: your bank rules, transfers and card payments, matches to existing payments, and each payee's history. Every proposal gets a score computed by the server from the evidence, so the same evidence always gets the same score, and a tier: Bulk, Review or Hold.
- **The agent works only what the rules leave**, and reviews the rules engine's uncertain work. It can flag a proposal for a person; it can't change one.
- **Domain tools, not CRUD.** `run_rules`, `list_needs_person`, `queue_health`, `review_queue`, `flag_proposal`, `list_bank_transactions`, `match_candidates`, `similar_history` (how this payee was posted before), `trial_balance`, `general_ledger`, and `propose_categorization`, `propose_match`, `propose_payment`, `propose_transfer`, `propose_bank_rule`, `propose_journal_entry`, `propose_party`. The calling agent does the reasoning; the server needs no LLM key.

On the demo company (a 13-line checking statement and a 3-line Mastercard statement), the rules engine filed 14 scored proposals with no model at all: 7 Bulk, 4 Review, 3 Hold. That includes four matches to existing payments, the card payment paired across both statements, and Chin's Gas to Fuel from 30 of 31 past uses. It held a check whose number didn't match the payment, and a car-wash charge already booked on the card. It left one line, a never-seen payee, for Claude, which declined to guess and asked the question that settles it. Nothing posted until approved in ERPNext.

```sh
uv run eat agent provision                                   # read-only agent user; key saved to $EAT_DATA_DIR
                                                             # (--company <name> limits it to one company)
uv run eat bank import demo/bank/checking-2026-11.csv --account "Checking - SCU3"
uv run eat agent rules                                       # the rules engine: no model, every proposal scored
uv run eat agent queue-health                                # bank lines in no state: must be 0
claude --mcp-config demo/agent/mcp.json "$(cat demo/agent/work-the-bank-queue.md)"
```

Then review at http://localhost:8080/desk/agent-proposal: approve one, or select several and approve in bulk.

**No bank line is missed.** Every bank line is in exactly one state: Not Examined, Proposed, Needs Person (with the reason) or Reconciled. On a site that opts in (`bench --site <site> set-config agent_tools_queue_enabled 1`), importing a statement queues the rules engine in the background, and a sweep every 15 minutes is the backstop. `eat agent rules` runs it now, a batch at a time, until nothing is left. The lines that need a person are listed a page at a time (`eat agent needs-person`, MCP `list_needs_person`). `eat agent queue-health` (and the Bank Queue Health report in Desk) counts unreconciled lines in no state, which must be 0. How it works is in [`docs/plan.md`](docs/plan.md#the-bank-queue-no-line-is-missed).

## The safety model

▶ [Watch this chapter](https://youtu.be/cfwKiii5rdk?t=199) (3:19)

- **Read-only, enforced by the server.** The agent's ERPNext user can read ledgers and create *Agent Proposals*, and nothing else. A direct write with its API key gets a 403.
- **Approval in ERPNext.** A person with the Agent Approver role approves proposals in ERPNext's own UI, one at a time or in bulk. Approving posts through ERPNext's own bank reconciliation, as the person who approved it.
- **Audited inside your own ERP.** Every request the agent makes, allowed or denied, is logged server-side in an append-only Agent Action Log.
- **What you approve is what runs.** The server writes each proposal's preview from its payload, and nobody, Administrator included, can edit a proposal after it's filed.

**How the agent connects.** The MCP client (Claude Code, here) starts `eat mcp` and talks to it over stdio. `eat mcp` is a thin adapter: each tool is one call to the `agent_tools` app's API, made with the agent user's key. It holds no authority of its own; the roles, the 403, approval and the audit log are all enforced inside ERPNext. Today the key is a static Frappe API key, saved by `eat agent provision`, which is fine for local development. **Before production it will be replaced with OAuth** (expiring, revocable tokens, with the MCP server hosted next to ERPNext). The reasoning is in [`docs/plan.md`](docs/plan.md#agent-tools-mcp).

### Compared with Frappe's built-in Flow

Frappe v16.60 added [Flow](https://docs.frappe.io/framework/flow/introduction), an AI assistant in Desk (in beta). It's documented under the Frappe Framework, not ERPNext. You connect a model provider, chat with an agent, and the agent reads and writes records with the permissions of the person chatting, asking them to confirm each write. Custom agents can run on a schedule or when a document changes. It's a good general assistant. The bookkeeping agent here makes different choices:

| | Frappe Flow | erpnext-agent-tools |
|---|---|---|
| Who the agent is | The person chatting, with all their permissions | Its own user, read-only; a direct write gets a 403 |
| How a write gets approved | The same person clicks confirm in the chat | A Proposal that can't be changed once filed, approved in Desk by someone with the Agent Approver role |
| Audit | Run and session history | An append-only Action Log of every call, including the denied ones |
| Routine bank lines | The model handles each one | The rules engine files most with no model, and the server scores each proposal from the evidence |
| Where the LLM key lives | In ERPNext, on the server | With the agent's client; ERPNext holds none |

**Why the last row matters.** AI keys are a prime target right now: in October 2026, a breach at a hosting platform exposed customers' environment variables, and the platform believes the attackers were after AI keys to run model-distillation attacks ([the platform's incident report](https://blog.railway.com/p/incident-report-october-security-incident)). Flow stores a provider key the way Frappe stores every password field: encrypted with Fernet in the `__Auth` table, and shown as asterisks in the UI and API. The encryption key sits in the same site's `site_config.json`, next to the database password, and `bench backup` saves a copy of that file with each backup. So the key is safe in a leaked database dump on its own. It isn't safe from anyone with access to the server's files or a full backup set: we stored a dummy key through Flow's provider doctype and decrypted it with the key from `site_config.json` alone. That's how most web apps hold secrets; the point is where the key sits. For that reason this project's off-site backup encrypts every file to the owner's age public key before upload, and the server never holds the private key ([deploy/railway/README.md](deploy/railway/README.md#backups)).

Here, the model runs in the MCP client, on each person's own machine, and `eat mcp` reaches ERPNext with the agent user's Frappe key, which can only read and file proposals. Someone who breaches the ERP server finds no LLM key to steal. The client can hold no static LLM key either: Claude Code signs in with OAuth, and on macOS it keeps the expiring, revocable token in the Keychain. On a machine behind a firewall with nothing exposed to the internet, there is no single store of keys to raid; an attacker has to compromise each person's machine. A subscription sign-in is also rate-limited, which makes it a poor source for distillation at scale. Signing in with OAuth rather than pasting a raw API key is a setup rule for each person, not something the server can enforce. (The agent's Frappe key moves to OAuth before production too, as "How the agent connects" above says.)

## Choosing the model

▶ [Watch this chapter](https://youtu.be/cfwKiii5rdk?t=254) (4:14)

The rules engine settles most bank lines alone. Four questions it can't settle are handed to a model:

| Judgment | The question |
|---|---|
| `same_payee` | Is this bank line from the payee in the history row? A wrong yes merges two payees' histories, so this is a veto. |
| `account_for_new_payee` | Which account fits a payee with no rule and no history? |
| `is_transfer` | Is this a transfer between the company's own accounts, or a payment to one of its cards? |
| `voucher_match` | Code found a voucher with the same amount and date. Is it the same transaction? |

`eval/` measures which model, if any, should answer each: TypeSafe Jev and Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5, on **1,196 synthetic cases**, every case asked 3 times. The method and the pass bar (accuracy, precision on yes, and consistency of 95% or more; 90% for the account choice) were [written down before any model ran](eval/v2/PREREGISTRATION.md). Every score carries a 95% confidence interval, and model differences are tested with a paired bootstrap.

On the held-out test set:

- **Sonnet 5.5 answers three of the four.** Same payee 99.7% [97.7, 100.0]; the account choice 99.8% [97.0, 100.0]; transfers 100.0% [97.7, 100.0].
- **Voucher matches go to a person.** No model reached 95% precision (the best, Sonnet, 92.8%), and a wrong match posts to the books.
- **Ruled out.** Jev's precision on yes is too low for a veto or a match. Opus was never significantly more accurate than Sonnet, at about 2.1 times the cost. Haiku first with escalation to Sonnet scored below Sonnet alone, to save about $2 a year.
- **Cost:** about **$2.25 a year** for the three judgments, at 3,600 bank lines a year.

The full report, with every interval and what is still provisional, is [`eval/v2/report.md`](eval/v2/report.md). How the cases and labels were built is in [`eval/README.md`](eval/README.md); read it before trusting a number. The cases are synthetic, so the real test is labels from real books.

## Scale and cost

▶ [Watch this chapter](https://youtu.be/cfwKiii5rdk?t=318) (5:18)

`bench/` runs synthetic December statements for the sandbox company through the whole pipeline: the rules engine, then Claude on the leftovers through `eat mcp`. Every line was generated with its answer, so each run is scored.

- **The rules engine files 86% to 88% of the lines**, with no model. Its Bulk tier was 99% to 100% right.
- **The agent works the rest.** At 300 lines a month, Sonnet 5.5 costs about **$0.27 a month**, about $3 a year, with the review step. No wrong proposal went in unheld.

The benchmark also found real bugs. Each one was fixed, and measured again:

- **Impossible matches.** Matches that ERPNext couldn't reconcile at approval are now refused when they're filed, with `propose_payment` to record the customer payment instead.
- **Missed lines.** The rules engine read at most 500 lines, so at 1,000 lines a month the agent saw half its queue. Now every bank line has a stored state. At 200,000 lines, not one was missed.
- **The review step.** The agent couldn't see most of the engine's proposals to review them. With `review_queue` and `flag_proposal`, it flagged all 6 planted word-collision traps, against 0 of 12 before.

Before the review and match fixes, all three models were measured (mean cost per month; the 300-line Sonnet figure is $0.27 after them, and the 1,000-line row already has the 500-line fix):

| Lines a month | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 |
|---|---|---|---|
| 300 | $0.02 | $0.19 | $0.83 ($0.33 at low effort) |
| 1,000 | $0.08 | $0.31 | $1.23 |

The cost doesn't decide which model to use; accuracy does. Accuracy by model, what drives the cost, and the after-fix runs are in [`bench/results/report.md`](bench/results/report.md).

## Setup

Everything runs locally. You need:

- **Docker** (the stack uses about 2 GB of memory), **[uv](https://docs.astral.sh/uv/)**, and Python 3.11 or newer.
- **An [Intuit developer](https://developer.intuit.com) account**, with a sandbox company. Intuit creates a US sample company for you.
- **The [1Password CLI](https://developer.1password.com/docs/cli/)** (`op`), which holds the QuickBooks app keys and tokens.
- For the agent: **[Claude Code](https://docs.claude.com/en/docs/claude-code)**, signed in.
- For the eval and the benchmark only: an **Anthropic API key**, and a **TypeSafe API key** for the eval's Jev runs.

### 1. ERPNext

```sh
docker compose -f docker/compose.yml up -d --build      # ERPNext v16 with the agent_tools app, at http://localhost:8080
uv sync
```

The first build takes a while. It creates the site `demo.localhost` with Administrator / `admin`. Those defaults are for a local machine only; the port is bound to 127.0.0.1.

### 2. A QuickBooks app

In the Intuit developer portal, create an app with the **Accounting** scope. Under its development keys, copy the **Client ID** and **Client Secret**, and add a **Redirect URI**. It has to be an `https` URL on a public domain: the dashboard won't accept `http://localhost` or an IP address ([Intuit's rules](https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/set-redirect-uri)). `eat` runs no server for it: after consent you copy the code from the address bar, so any `https` page on a domain you control works, even one that returns a 404. [`oauth-callback/`](oauth-callback/) is a small stateless page for this that you can deploy in a few minutes.

```sh
export EAT_QBO_REDIRECT_URI=https://<your-callback>    # exactly as registered on the app
```

### 3. The 1Password item

`eat` reads one item, `op://<vault>/<item>`. Create it with two fields, `client id` and `client secret`; the OAuth step adds the rest (`access_token`, `refresh_token`, `expires_at`, `realm_id`, `environment`). Tell `eat` where it is:

```sh
export EAT_QBO_OP_VAULT=<vault> EAT_QBO_OP_ITEM=<item>
```

Optional: `EAT_QBO_APP_ITEM` names a separate item to read the client id and secret from, and `QBO_CRED_FILE` is a local cache file (mode 600) that is read first and written before 1Password on every token refresh.

### 4. Connect to the sandbox company

```sh
uv run eat qbo auth-url      # prints a consent URL and a state
```

Open the URL, sign in and pick the sandbox company. The browser lands on your redirect URL with `code`, `state` and `realmId` in the address bar:

```sh
uv run eat qbo exchange --code <code> --realm-id <realmId> --state <state from auth-url> --returned-state <state from the address bar>
uv run eat qbo check         # the company name, read-only
```

### 5. Seed history (optional)

Intuit's sample company only covers the last few months, so it never crosses a year-end. To test year-end closing the way the demo does, post two backdated years (2024 and 2025). This is the only code in the repo that writes to QuickBooks, and it refuses to run against anything but a sandbox company:

```sh
uv run python scripts/seed_sandbox.py --dry-run    # what it would post
uv run python scripts/seed_sandbox.py
```

### 6. Migrate

```sh
export EAT_ERP_USER=Administrator EAT_ERP_PASSWORD=admin
uv run eat migrate extract && uv run eat migrate plan    # review the plan before applying
uv run eat migrate apply && uv run eat migrate verify
```

Or run the whole demo with `demo/migrate-demo.sh`, which resets the site first (see [`demo/README.md`](demo/README.md)). Snapshots, plans and reports are written to `$EAT_DATA_DIR` (default `~/.local/share/eat`), never into the repo.

### 7. The agent

Run the commands in [Rules first, AI for the rest](#rules-first-ai-for-the-rest), or `demo/agent-demo.sh`. `eat agent provision` needs the admin login from step 6; after that, `eat mcp` uses only the agent's own key. The agent runs in Claude Code with your own sign-in, so ERPNext needs no AI key.

### 8. The eval and the benchmark

Both use API keys from the environment, never from a file. They're optional: the results are committed.

- **The eval:** `TYPESAFE_API_KEY` and `ANTHROPIC_API_KEY`. The full v2 run costs about $13 at list prices; `eval/run.py --dry-run` quotes it first. Steps in [`eval/README.md`](eval/README.md#run).
- **The benchmark:** `ANTHROPIC_API_KEY`. It runs on its own site on port 8082 and never touches `demo.localhost`. Steps in [`bench/README.md`](bench/README.md):

```sh
bench/site.sh && python3 bench/generate.py && bench/site.sh seed   # once: the site, the data, a year of history
bench/run_all.sh                                                    # every trial
```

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
| `src/eat/qbo/` | Read-only QuickBooks client, OAuth setup and snapshot extractor |
| `src/eat/migrate/` | Mapping, plan, apply, verify |
| `src/eat/erp/` | ERPNext REST client |
| `src/eat/mcp/` | MCP server for agents (stdio), as the read-only agent user |
| `src/eat/bank.py` | Bank statement CSV import |
| `frappe_app/agent_tools/` | Frappe app installed into ERPNext: proposals, approval, the action log, the rules engine and the bank queue |
| `docker/` | Local ERPNext v16 with the app |
| `oauth-callback/` | A stateless https landing page to register as the Intuit redirect URI |
| `scripts/seed_sandbox.py` | Posts multi-year history into an Intuit *sandbox* (the only code that writes to QuickBooks) |
| `demo/` | Demo scripts, runbook, the video's sources, synthetic bank statements and the agent's MCP config |
| `eval/` | The judgment eval: cases, runner, raw answers, reports |
| `bench/` | The agent-loop benchmark: synthetic statements with answers, the trial pipeline, raw runs and the report |
| `docs/plan.md` | The design |

## License

[MIT](LICENSE). ERPNext itself is GPL-3.0; the `agent_tools` app runs inside it and imports its code, so a distributed copy of ERPNext with the app installed falls under ERPNext's license as a whole.
