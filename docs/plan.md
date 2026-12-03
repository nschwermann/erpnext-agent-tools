# Design and plan

## Goal
Move a QuickBooks Online company to ERPNext with its **full history**, proven correct by matching the trial balance at every month-end. Then let LLM agents work the books, starting with bank-transaction categorization, without ever giving them direct write access to the ledger.

## Why not an existing ERPNext MCP server?
Frappe v16 ships a generic MCP endpoint (`/api/v2/mcp`), and several community servers exist. They expose CRUD: an agent can do whatever its API key allows. This project adds:

1. **Read-only enforced by the server.** The agent's ERPNext user has the `Agent` role. That role can read accounting doctypes and create `Agent Proposal` documents, and nothing else. A direct `POST /api/resource/Journal Entry` with the agent's key returns 403.
2. **Human approval inside ERPNext.** A user with `Agent Approver` approves or rejects proposals in Desk, one at a time or in bulk. The approved action runs as that user.
3. **An audit trail inside your own ERP.** Every API request by an agent user, allowed or denied, writes an `Agent Action Log` row from a server-side request hook, so a client can't skip it. No role can edit or delete one. Ledger doctypes already keep field-level history (`track_changes`).
4. **Domain tools, not CRUD.** The tools cover unreconciled bank transactions, how similar transactions were posted before, and proposals to categorize, match, transfer or add a bank rule. The calling agent does the reasoning, so the server needs no LLM key.

## Components
| Path | What |
|---|---|
| `src/eat/qbo/` | Read-only QBO client (OAuth refresh, paging, backoff) and snapshot extractor |
| `src/eat/erp/` | ERPNext REST client (token auth) |
| `src/eat/migrate/` | Mapping, plan (dry run), apply (idempotent, resumable), verify |
| `src/eat/mcp/` | stdio MCP server for agents |
| `frappe_app/agent_tools/` | Frappe app: Agent Proposal, Agent Action Log, roles, the `qbo_ref` custom field |
| `docker/` | Custom ERPNext v16 image with `agent_tools` installed |

## Migration
**Extract** (`eat migrate extract`)
- Entities: Account, Customer, Vendor, Employee, Item, Term, TaxCode, TaxRate, PaymentMethod, Invoice, Payment, SalesReceipt, CreditMemo, RefundReceipt, Bill, BillPayment, VendorCredit, Purchase, Deposit, Transfer, JournalEntry.
- Reports:
  - a trial balance as of every month-end from the first transaction;
  - A/R and A/P aging at the snapshot date.
- QBO's journal report, month by month. It has every posting of every transaction, including ones the API can't read (sales tax payments, inventory adjustments) and postings QBO makes behind a document (cost of goods sold on an inventory sale).
- Output goes to `$EAT_DATA_DIR/snapshots/<realm>/<ts>/`, with a manifest of counts and hashes.

**Map**
| QBO | ERPNext |
|---|---|
| Account | Account. `root_type` and `account_type` come from AccountType and AccountSubType. A parent account with its own postings gets a leaf child, because ERPNext posts only to leaves. |
| Customer / Vendor | Customer / Supplier (`irs_1099` from Vendor1099) |
| Item | Item (non-stock) |
| Invoice / CreditMemo | Sales Invoice / Sales Invoice return |
| Payment | Payment Entry (Receive), with invoice references |
| Bill / VendorCredit | Purchase Invoice / Purchase Invoice return |
| BillPayment | Payment Entry (Pay) |
| Purchase, Deposit, Transfer, JournalEntry, SalesReceipt, RefundReceipt | Journal Entry (Bank Entry, Credit Card Entry or Journal Entry), line for line, with the party on each row |
| (none) | A Fiscal Year for each year, one cost center, and a Period Closing Voucher at each year-end so Retained Earnings matches |

Gaps in the API are filled from the journal report:
- A transaction type the API doesn't expose becomes a Journal Entry from its journal lines.
- A sales document whose API body has no item lines is rebuilt from its journal lines.
- When QBO's journal shows postings the document doesn't make (cost of goods sold), a residual Journal Entry adds them. Differences on A/R or A/P are reported, never auto-corrected.

Anything that can't be mapped goes to `unmapped.csv` for a person to decide. Nothing is guessed, and history is carried over as it is, not cleaned up.

**Plan** (`eat migrate plan`): writes `plan.json` and a readable `plan.md` listing every document to be created, in dependency order, with totals by account.

**Apply** (`eat migrate apply`)
- Refuses to run unless the plan hash matches.
- Creates and submits each document and stamps it with `qbo_ref` (`<QBO entity>:<Id>`), so a rerun finds and skips what already exists.
- Resumes from its journal and throttles itself.

**Verify** (`eat migrate verify`)
- Diffs QBO's trial balance against ERPNext's at every month-end, account by account. The target is 0.00 everywhere.
- Also compares A/R and A/P aging totals and document counts.

## The approval app (`agent_tools`)
**Roles.** An agent user holds exactly `Auditor` (ERPNext's read-only accounting role) and `Agent`. `Agent` adds read access to the banking and party doctypes Auditor lacks, and create on Agent Proposal. Nothing else, so every ledger write with the agent's key is a 403. `eat`'s setup creates the user with `agent_tools.api.provision_agent` (System Manager only), which refuses a user that holds any other role. `Agent Approver` reviews proposals; a user with the `Agent` role can't approve, and nobody can approve their own proposal.

**Agent Proposal.** `agent_tools.api.propose(proposal_type, summary, payload, rationale, confidence)` creates one, Pending. The server validates the payload as the agent and writes the **preview** itself (the exact lines that will post), so the approver reads what will run, not the agent's description of it. After creation a proposal can't be edited or deleted by anyone, Administrator included; only `approve` and `reject` change its review fields.

**Approval.** `agent_tools.api.approve(names)` (form button, or bulk from the list) runs each proposal through ERPNext's own APIs **as the approver**, with the approver's permissions. Each runs in a savepoint: a failure rolls back, the proposal becomes Failed with the error, and it can be approved again after the cause is fixed. Applied proposals link to what they created.

| Type | Payload | On approval |
|---|---|---|
| Categorize Bank Transaction | `bank_transaction`, `account` (or `splits`), optional party | `create_bank_entry_and_reconcile` (a Credit Card Entry for card accounts) |
| Match Bank Transaction | `bank_transaction`, `vouchers` | `reconcile_vouchers` |
| Record Payment | `bank_transaction`, `invoice_doctype` (Sales or Purchase Invoice), `invoice`, optional `party` and `amount` | a Payment Entry against the invoice (`get_payment_entry`, Receive or Pay), then `reconcile_vouchers` with the line |
| Internal Transfer | `bank_transaction`, `other_account`, optional `mirror_transaction` | `create_internal_transfer` |
| Journal Entry | `company`, `posting_date`, balanced `accounts` | inserts and submits the journal entry |
| Bank Transaction Rule | the rule's fields and `description_rules` | inserts the rule |
| Customer, Supplier | name and a few allowed fields | inserts the party |

**Agent Action Log.** `before_request`/`after_request` hooks record user, tool (from an `X-Agent-Tool` header, or the method or resource path), arguments, HTTP status, outcome (OK, Denied, Error), duration, and the proposal touched. Administrator's and approvers' own requests aren't logged here; ERPNext's version history covers what they change.

## The rules engine and the score (phase 1)
Most bank lines repeat what the books already show, so a deterministic pass decides them; the LLM only sees what's left.

**Payee index** (`Agent Payee Account`, `payees.py`). For each payee and account: uses, last use, recent amounts. A journal entry with one bank or cash line is a payee's transaction; the payee is that line's remark (migrated QBO purchases put the payee there, and approved bank entries do too), else a party, else the entry's remark. `doc_events` update it on submit and cancel; `payees.rebuild` rebuilds it. A bank description matches a payee when it contains every payee word; two of three words is a partial match; one shared word ("GAS") is not a match.

**Engine** (`engine.run`, MCP `run_rules`, CLI `eat agent rules`). For each unreconciled line, in order:
1. your Bank Transaction Rules (ERPNext's own);
2. a transfer: the opposite amount in another of your accounts within 5 days (both lines reconcile together), or a transfer or card-payment description naming one of your accounts ("MASTERCARD ONLINE PMT");
3. a match: ERPNext's matching, exact amount within 45 days, kept only if the voucher passes the same ledger check a Match proposal gets (below);
4. a payment of one open invoice: a deposit for exactly a Sales Invoice's outstanding amount whose customer the description names in full, or a withdrawal for a Purchase Invoice the same way. Exactly one invoice has to fit. It's filed as Record Payment, always at Review or below;
5. the payee's history: its most-used account.
It files each as an Agent Proposal and labels the rest Needs Person, with the reason. A line a person rejected isn't proposed again. Which lines it examines, and when, is the bank queue's job (below).

## The bank queue: no line is missed
**The requirement.** Every bank line is examined, in any situation: a full statement history of tens of thousands of lines imported at once, then monthly statements. Nothing is skipped silently.

**The bug this replaces.** `engine.run` read the 500 oldest unreconciled lines and skipped the ones with an open proposal. A line with a Pending proposal stays unreconciled, and so does a line the engine left for a person. Once 500 such lines existed, every run read the same 500 and skipped them all, so line 501 and later were never examined, and nothing said so. The benchmark's 1,000-line months hit it (`bench/results/report.md`). The list of what the engine left existed only in its return value.

**Every line is in exactly one state** (`bank_queue.py`, `logic.next_state`):

| State | Meaning |
|---|---|
| Not Examined | New, or sent back to the engine (an approval only partly reconciled it, or its label was wrong) |
| Proposed | An open (Pending) Agent Proposal covers it, as the line or as a transfer's other side |
| Needs Person | The engine couldn't decide, or a reviewer rejected its proposal, or approving it failed. `agent_queue_reason` says which |
| Reconciled | ERPNext reconciled it |

**Where the state lives: a custom field on Bank Transaction.** `agent_queue_state` (Select, default Not Examined) and `agent_queue_reason`, created by `setup.py` like `qbo_ref`, read-only and allowed on submit. Why not a separate doctype:
- the state sits on the line itself, so a bookkeeper filters ERPNext's own Bank Transaction list by it, and sees the reason on the form;
- every line has a state from the moment it's inserted (the column's default), so "no row yet" can't be a state;
- the queries are single-table, and composite indexes serve them: (`agent_queue_state`, `date`, `name`) for the sweep and the needs-person list, (`status`, `agent_queue_state`) for the check;
- claiming a line is a row lock on the line itself (below), with nothing to keep in step.

The cost is two columns on an ERPNext table. The label is never trusted on its own: `refresh` recomputes it from the facts (the line's status, its open proposals, its last reviewed proposal), and the check below counts labels the facts contradict.

**How lines move.**
- **On import.** A `doc_events` hook on Bank Transaction submit queues a sweep in the background (`frappe.enqueue`, after the commit). It's one job per site, not one per line (`job_id` with `deduplicate`), so a 50,000-line import is one job, not 50,000.
- **On review.** Agent Proposal's `on_update` recomputes its lines: filed makes them Proposed; rejected or failed makes them Needs Person with the reviewer's note or the error; applied makes them Reconciled, or Not Examined if part of the amount is still open. A reconciliation done in ERPNext directly (`on_update_after_submit`) updates the line the same way.
- **The sweep** (`bank_queue.sweep`, the background job). It examines every Not Examined line, oldest first, a batch of 200 at a time, using keyset pagination on (`date`, `name`), until a pass finds none. A line imported during a sweep with an older date than the cursor is caught by the next pass. A redis mark set after each import commits catches a line that lands as the last pass ends.
- **Every 15 minutes** a scheduler job queues the sweep again: the backstop if a worker was down or a job was lost.

**Idempotent, and safe to run at the same time.**
- Each line is examined in its own transaction, under a row lock (`SELECT ... FOR UPDATE`), and committed on its own. A second examiner waits for the lock, then finds the line already Proposed or Needs Person and leaves it. So a rerun never files twice, and neither do two sweeps, a sweep and `run_rules`, or four `run_rules` calls at once (tested).
- The sweep also holds a named database lock (`GET_LOCK`), so a second sweep returns at once instead of doing the same work.
- An error on one line labels that line Needs Person with the error, so it can't stop the rest or be retried forever. A deadlock between two examiners (a transfer locks both its lines) rolls back only that line, which stays Not Examined for the next pass.
- The engine still never re-proposes a line a person rejected.

**`run_rules` over HTTP: one bounded batch, and an exact count of what's left.** `engine.run` examines at most `limit` lines (500 by default, 5,000 at most) and returns `remaining`, the exact number of lines still Not Examined. A client calls it until `remaining` is 0; `eat agent rules` does that. The other choice was to enqueue the work and return a job handle. A bounded batch is better here:
- the agent needs no job-polling protocol, and each call returns in seconds (about 8 ms a line, so 4 seconds for 500), far inside the HTTP timeout;
- the count is exact, so "how much is left" never depends on a job's progress report;
- a large backlog drains anyway, because each call that leaves lines queues the background sweep.

The response still lists what this batch filed and left (bounded by `limit`). MCP's `run_rules` returns counts only, and the agent pages the leftovers with `list_needs_person` (50 at a time by default; pass `next` as `after`). The paging is keyset too, so filing a proposal on a line, which takes it off the list, never makes the next page skip one. `recheck` sends the lines the engine left (not ones a person rejected) back through it, for when new history or rules might now decide them.

**The independent check** (`bank_queue.health`; MCP `queue_health`; `eat agent queue-health`, which exits 1 when it isn't 0; Desk: the Bank Queue Health report and the "Bank lines in no state" number card). It counts unreconciled lines in no state: Not Examined, plus any line whose label the facts don't back (Proposed with no open proposal, Reconciled while still unreconciled, or no label). It reports the oldest one's age and the count in each state. Right after an import the count is the lines waiting for the sweep, and the age says whether it's keeping up; once the sweep has run it must be 0.

**Who files what the background sweep proposes.** A dedicated user, `rules-engine@agent-tools.localhost`, with Agent and Auditor only, no password and no API key (`setup.py`). It isn't the reviewer, so whoever reviews can approve it, and it can't approve anything itself. `list_proposals` shows the agent its own proposals and this user's.

**Measured at scale** (`bench/queue_load.py`, engine only, no model; `loadtest.localhost` with its year of payee history; synthetic lines over four years: repeat payees, new payees, unknown vendors, transfers and card payments with both sides; one Docker host, a laptop):

| Lines | Load (insert and submit) | Sweep | Lines a second | Peak memory | In no state after | Second sweep |
|---|---|---|---|---|---|---|
| 50,000 | 141 s | 209 s | 239 | 144 MB | 0 | examined 0 |
| 50,000, import hook on (the queue worker sweeps during the import) | 196 s | done 93 s after the import ended | 173, import included | 99 MB (queue container) | 0 | examined 0 |
| 200,000 | 1,264 s | 1,654 s | 121 | 284 MB | 0 | examined 0 |

- In every run no line had more than one engine proposal. 80% of lines ended Proposed (a proposal of their own, or the other side of a transfer's) and 20% Needs Person. The health check took 0.3 s at 50,000 lines and 2.1 s at 200,000.
- The indexes are what keep a line's cost flat. At 200,000 lines, without them, the transfer lookup takes 162 ms instead of 0.2 ms, an open-proposal lookup 138 ms instead of 0.2 ms, and a page of the needs-person list 189 ms instead of 8 ms. The engine makes about four such lookups per line, so the 200,000-line sweep would take days, not half an hour.
- At 200,000 lines the rate halves. A profile of 3,000 more lines on top of the 200,000 shows the per-line cost about 10% higher than on an empty table, so most of the drop comes from running the load and the sweep in one long process (275 MB after loading). In production the sweep runs in its own worker job. That wasn't measured at 200,000.
- Not covered: books with many uncleared payments and journal entries on the bank account (ERPNext's own matching query reads them per line; the benchmark's history is cleared), and a payee index of thousands of payees (it's now looked up by payee word, not scanned, but only 45 payees were measured).

**Opt in per site.** The scheduler and the doc_events hooks run on every site with the app installed. So the import hook, the 15-minute sweep and the background job do nothing unless the site's config has `agent_tools_queue_enabled` set (`bench --site <site> set-config agent_tools_queue_enabled 1`). That check reads the config before touching the database. A site holding proposals a person is reviewing keeps exactly what it has. On a site that hasn't opted in, `run_rules` still works when called, and still labels every line it examines. A site that hasn't been migrated has no `agent_queue_state` column: the hooks and jobs do nothing there, and `run_rules` says to run `bench migrate`.

**Score** (`logic.py`, `rule-v0`, computed in each executor's `prepare`, never by the agent). Categorize: (uses of the account + 1) / (uses + 2), lowered for a partial payee match, an amount outside the usual range or old history, capped for little history. Match: 97 with equal references, 90 when the description names the voucher's payee, else 60 split across same-amount candidates; a different reference caps it at 35. Transfer: 97 with the other side found, 80 when only the description names the account. A bank rule you made: 95. Tiers: Bulk 90+ with 10+ uses, Review 50 to 89, Hold below 50. A possible duplicate (same payee and amount already booked through another of your accounts within 7 days) forces Hold. The agent's own number is kept as `agent_confidence`; its flags can only lower a tier. Calibration on real labels, and optional Jev judgments, come next: see the confidence research.

## Agent tools (MCP)

### What `eat mcp` is
`eat` is this project's CLI: `migrate`, `bank import`, `agent provision`, `agent rules`, and so on. `eat mcp` is the subcommand that starts the project's MCP server (`src/eat/mcp/server.py`). An MCP client such as Claude Code, Claude Desktop or Cursor launches it as a child process and talks to it over stdio:

```
agent (model)  <->  MCP client  <-stdio->  eat mcp  <-HTTPS, agent's API key->  ERPNext + agent_tools app
```

It is not part of ERPNext. It's a thin adapter. Each MCP tool is one call to a whitelisted method of the `agent_tools` Frappe app, which is installed inside ERPNext. The MCP server holds no business logic and no authority of its own.

### Why a separate MCP server, and why this split
- **MCP clients speak MCP, and ERPNext speaks REST.** Something has to turn tool schemas into API calls. Keeping that in a small client-side process means any MCP client works, and nothing in ERPNext has to change for a new client.
- **All enforcement lives in ERPNext, not in the MCP server.** The roles, the 403 on direct writes, proposals, approval and the Action Log are all server side. A modified MCP server, a different client, or someone using the agent's key with curl gets exactly the same limits. That's the point: the MCP server is replaceable, and it doesn't have to be trusted.
- **Not Frappe's built-in MCP endpoint.** Frappe v16 ships `/api/v2/mcp`, but its tools are generic create, read, update and delete. An agent on it can do whatever its key allows, and there is no proposal-and-approval flow. Here the tools are domain tools: `run_rules`, `similar_history`, and `propose_*`, which only ever file proposals.
- **What the MCP server does add:**
  - **A startup check.** It calls `agent_tools.api.whoami` and refuses to run if the key holds any role beyond Agent and Auditor (plus Owner Agent, for the owner's own agent, which also gets the Money tools), so an admin key can't be wired in by mistake.
  - **Agent instructions.** It gives the agent its workflow: rules first, work the leftovers, no guessing.
  - **Read-only hints.** It marks read tools `readOnlyHint`, so a client can auto-allow reads and prompt for proposals.
  - **Compact results.** Every tool result is JSON with no indentation and no null or empty fields, and `list_accounts` leaves out `company` and `account_name` (the same on every row, and the name without its suffix). It changes what's sent, not what the server returns. The benchmark measured it 13% cheaper on Opus (`bench/variant_mcp.py`, variant `compact`).
  - **Tool names for the audit log.** It tags each request with `X-Agent-Tool` and `X-Agent-Client`, so the Action Log reads like the agent's tool calls.

### Credentials today: a static API key (development only)
1. **An admin provisions the agent once.** An admin runs `eat agent provision`, logged in with their own admin credentials. It calls `agent_tools.api.provision_agent`, which only a System Manager can run. That method:
   - creates a dedicated user holding only Auditor and Agent (and Owner Agent with `--owner`), and refuses a user that has any other role;
   - generates an API key and secret with Frappe's own `generate_keys`;
   - with `--company`, limits the agent to that one company (see [Company scope](#company-scope)).
2. **The key is saved for the MCP server.** The CLI writes the key, secret and site URL to `$EAT_DATA_DIR/agent.json` (`owner-agent.json` with `--owner`), mode 0600; `EAT_AGENT_CREDENTIALS` points `eat mcp` at another file. Alternatively, set `EAT_AGENT_API_KEY` and `EAT_AGENT_API_SECRET` in the environment. On a site with 2FA, give the CLI an admin API key (`EAT_ERP_API_KEY`/`_SECRET`) instead of a password: the password login stops at the second factor.
3. **The MCP server sends it on every request.** `eat mcp` sends `Authorization: token key:secret` with each call.

Running provision again rotates the secret, and disabling the user revokes it. Frappe API keys don't expire, and the key sits on the machine running the client. That's acceptable for local development and the demo, and not for production.

### Company scope
A site can hold more than one company, such as a business and its owner's personal books. `eat agent provision --company <name>` gives the agent one Company User Permission, applied to every doctype, so it sees only that company. On a site with more than one company, `--company` is required (unless the agent user already has a company limit), so an agent never gets every company by default. Frappe enforces User Permissions in `frappe.get_list`. It doesn't enforce them in raw SQL, `get_all` or `get_value`, which the tools use for speed, so `agent_tools/scope.py` checks the caller's companies there too:
- **Reads:** the bank queue (`needs_person`, `queue_health`, `run_rules`), `review_queue` and `list_proposals` filter to the caller's companies. `match_candidates`, `trial_balance` and `similar_history` refuse a line or company outside it with a 403. `similar_history` needs `company` only when the caller sees more than one.
- **Writes:** filing a proposal, or flagging one, in another company is refused with a 403, checked after the payload has set the proposal's company and lines.
- **Unchanged:** a user with no Company User Permission sees every company, as before. The background sweep runs as the rules-engine user, which sees every company.

`whoami` returns the caller's companies and the site. `tests/integration/test_company_scope_live.py` checks all of this on a two-company scratch site, and refuses to run on demo.localhost or video.localhost.

### Business and personal books
**Superseded** by Money (below): personal finances are no longer a second company. `eat company group` still works for a site that wants two sets of books.

The business and the owner's personal books are sibling companies under a group parent that never posts. After the migration has created the business:

`eat company group --parent <name> --parent-abbr <abbr> --business <migrated company> --personal <name> --personal-abbr <abbr>`

It creates the parent (a group company), moves the business under it, and creates the personal company under it. It's idempotent, and refuses a business already under a different parent. Tested on ERPNext v16 against a migrated company:
- Moving a company with history under a parent changes none of its GL entries; the migration still verifies.
- A child company refuses new accounts unless *Allow Account Creation Against Child Company* is set on it, so both children get it. Budget categories are new accounts.
- Accounts added to the parent are copied into every child, so nothing is ever added there.
- A company created under the parent starts with a copy of the parent's chart (ERPNext's Standard). The personal chart of accounts is its own step.
- The Consolidated Financial Statement on the parent has a column per company; with *Accumulated in Group Company*, the parent's column is the combined total.
- A Company User Permission on the parent covers both children (Company is a tree), which suits an accountant. An agent gets the one company it works on.

`eat migrate plan --company-name <name> --abbr <abbr>` names the business something other than QBO's company name.

### Before production: OAuth
**Planned:** the static API key is replaced with OAuth before any production use. Static keys stay for local development only. The production setup:
- **Run the MCP server next to ERPNext.** It runs as a remote MCP server over HTTP, alongside ERPNext, instead of on a laptop.
- **Authenticate with OAuth.** The agent authenticates through ERPNext's OAuth 2.0 provider, which MCP's authorization spec supports for remote servers.
- **Short-lived tokens.** Tokens expire, each agent client is registered and can be revoked on its own, and nothing long-lived is stored where the client runs.
- **Same safety model.** The token still maps to the dedicated Agent and Auditor user, so the safety model is unchanged.

Not designed yet:
- the exact grant type (authorization code with PKCE for an interactive client, or client credentials for a scheduled agent);
- how scopes map to Frappe roles.

The two upgrades should land together, so that the key is no longer on the client and access expires and can be revoked per agent:
- **Narrower read access.** The agent reads through Auditor, which covers every accounting doctype. A custom role would cut what a leaked token exposes. (Limiting it to one company is done: [Company scope](#company-scope).)
- **A secret store.** Whatever credential remains on the server side lives in a secret store, not a file.

### The tools
**Read:**
- `run_rules`: runs the rules engine on the next batch of Not Examined lines; it files proposals, labels the rest Needs Person, and returns counts and how many lines remain.
- `list_needs_person`: the lines that need a person, with the reason, a page at a time.
- `queue_health`: the bank queue's check, unreconciled lines in no state (must be 0).
- `list_bank_transactions` (with each line's queue state; filter by it, and page with `after`)
- `review_queue`: the rules engine's open Review and Hold proposals, oldest line first, paged with no cap. Each row has what's needed to judge it in one read: the line, the action and target, the score and tier, why it isn't Bulk (the evidence's reasons and flags), the payee it matched, the description words that payee doesn't have, and the payee's history.
- `match_candidates` (ERPNext's matching, exact amounts within 45 days)
- `similar_history` (a lookup in the payee index: accounts used, how often, typical amounts)
- `list_accounts`
- `trial_balance`
- `general_ledger`
- `list_proposals` (the agent's and the rules engine's, newest first, with tier, flags and concerns; paged with `after`)

**Propose.** Each of these tools creates only an Agent Proposal. This is what runs on approval:

| Tool | On approval |
|---|---|
| `propose_categorization` | `create_bank_entry_and_reconcile` or `create_payment_entry_and_reconcile` |
| `propose_match` | `reconcile_vouchers` |
| `propose_payment` | a Payment Entry against the open invoice, reconciled to the line |
| `propose_transfer` | `create_internal_transfer` |
| `propose_journal_entry` | posts the journal entry |
| `propose_bank_rule` | creates a Bank Transaction Rule |
| `propose_party` | creates the party |

**A match has to be one ERPNext can reconcile.** `Match.check` (and so the engine's own matches) asks the ledger, the way ERPNext's `get_clearance_details` does at approval: the voucher needs live GL entries on the bank line's ledger account, in the right direction (a debit for a deposit, a credit for a withdrawal), and an amount left after what other bank lines already have allocated against it. The voucher's amount comes from the ledger, not the payload. So a deposit can't be matched to an unpaid Sales Invoice (the message says to use `propose_payment`), and one payment can't be matched to two lines.

**Recording a payment.** `propose_payment` is for a line that pays an open invoice with no payment recorded yet. At filing it checks that the invoice is submitted and open, that the party matches, and that the amount is at most both the outstanding amount and the line's unreconciled amount (a part payment is allowed). The score (`logic.score_payment`) rewards a description that names the invoice's party and an amount that pays it in full, and drops when several open invoices have the same amount. The tier is capped at Review, because a payment allocates the party's balance. On approval, as the approver, it creates and submits the Payment Entry against the invoice and reconciles it with the line.

**One open proposal per bank line.** Filing any proposal on a line (or a transfer's other side) that already has a Pending proposal is refused at filing, in `Agent Proposal.validate`, so it covers every type and every filer, the rules engine included: "line X already has open proposal Y; use flag_proposal to raise a concern". The line is locked and the check uses locking reads, so two filers at the same moment can't both pass (tested with four at once). Once the open proposal is rejected or applied, the line can take a new one.

**Raise a concern.** `flag_proposal(proposal, concern, suggested_action, flag)` files an `Agent Proposal Concern`, its own append-only record (nobody can edit or delete it, Administrator included). The proposal stays exactly as filed. The only change to it is its tier, lowered one step (Bulk to Review, Review to Hold), or straight to Hold for a `possible_duplicate` or `history_looks_wrong` flag; never raised (`logic.concern_tier`). The reviewer sees the concerns on the proposal form and a Concerns column in the list. Only an open proposal takes a concern, the Agent role can create concerns and nothing more, and only a person approves or rejects. Every call is an Agent Action Log row like any other. In the `propose_*` and `flag_proposal` schemas, `flags` is a fixed enum of the values the server accepts.

On the benchmark's 300-line months (Sonnet 5.5, one run of each of the three sets, `review_queue` and `flag_proposal` in the runbook), the agent flagged all 6 word-collision traps the engine filed. Before, it had named none of 12 over six runs. It also flagged the purchase charged on both the card and checking in every run. Its other two concerns per run were a check number that differs from the payment's, and an amount six times the payee's usual: both lines the engine got right, but both worth a person's look. The run cost $0.25 on average, against $0.19 before.

Reads are whitelisted methods in `agent_tools.tools`, one request per tool, so each call is one Action Log row.

**Bank data in:** `eat bank import <csv> --account <ledger account>` creates Bank Transactions directly (run as a person), each with a stable `transaction_id`, so re-importing a statement adds nothing. Later: bank feeds through Plaid.

**Plaid: one login, two companies.** A bank login (a Plaid Item) can hold accounts that belong to different companies, such as a business card and a personal card at the same issuer. The Item belongs to the site; each account in it maps to one Bank Account in one company, and the sync routes each account's transactions to that company before they reach a bank queue. Assigning accounts is a required step right after linking: every account starts unassigned, an unassigned account imports nothing, and nothing defaults to a company. Moving an account to another company after its lines were imported is refused once any of them is reconciled. Tests cover a mixed Item routing each card to its own company, and an unassigned account importing nothing.

As built (`agent_tools/plaid.py`, routing rules in `agent_tools/feeds.py`):
- **Linking.** A "Connect banks" button on the Bank Connection list opens Plaid Link in Multi-Item mode, asking for 730 days of history. It gives Plaid the person's email (no phone number, which would steer Link to the new-user flow if it isn't the one on their Plaid Passport), so someone who already saved these banks with Plaid can choose them instead of signing in to each bank. The page records what Link did in each session (`last_session`): whether Plaid recognized the person, offered saved banks, or sent them to sign in. The public tokens are read from `/link/token/get`, not from the page, and exchanged on the server. Each login becomes a **Bank Connection** (Personal Finance only, since a login can hold personal accounts; System Manager alone can't open it or read its token through `frappe.client.get_password`, which `agent_tools/overrides.py` narrows to documents the caller can read; the access token sits in Frappe's encrypted password store) listing its accounts, all Unassigned. Every method in `plaid.py` needs Personal Finance too.
- **Assigning.** On the connection's form, each account gets a company and a ledger account (non-group, type Bank, one per account; "Create missing ledger accounts" makes them under the company's Bank group or a Credit Cards group). Its lines start the day after the company's frozen date, or cover the whole history. If the company has no frozen date and the ledger already holds migrated entries, a person must choose the start date. A card opened later at the bank appears Unassigned at the next sync, and its lines are held until it's assigned. Assigning an account clears the sync cursor, so the next sync re-reads the history and imports what was held.
- **Syncing.** `/transactions/sync` from a saved cursor, hourly while the site is awake, after linking, and from "Sync now". Each posted line becomes a submitted Bank Transaction keyed by Plaid's `transaction_id`, so reruns add nothing. Pending lines wait for the posted one. A line Plaid later changes or removes is replaced or cancelled if nobody has worked on it; otherwise it gets a comment for a person. Login errors mark the connection "Needs Login" once; "Sign in again" opens Link in update mode. There are no webhooks, because the site sleeps.
- **Moving** an account (`move_account`) is refused while any of its lines is reconciled or has an open proposal. Otherwise its lines are cancelled and imported again under the new assignment. Moved to personal Money, its lines are cancelled and then deleted, so no personal line stays in the business company.
- **Balances, payments and holdings.** An account can instead be **Track Balance Only** (loans, investment and retirement accounts): it needs a company but no ledger, and imports no bank lines. Every account's balance is refreshed with the sync (at most twice a day) and daily. For tracked cards and loans, Plaid Liabilities gives the minimum payment, due date and rate; a loan it has no details for gets an estimate from its last payment. Investment accounts get their holdings (Bank Holding). Links ask for Liabilities and Investments as additional consented products, billed only once read; a login linked before that needs "Allow loans and investments" (update mode) once: the refresh flags it (Bank Connection `needs_consent`), the list shows "Needs your OK", and the Money page lists each such bank under "Banks that need you" with an Allow button. Reports: **Holdings** and **Upcoming Payments**, whose fields the budget reads. Money's overview shows cash, investments and what's owed; there is no net worth figure.
- **Suggest ledgers** (`suggest_ledgers`, POST only) compares an account's lines with every Bank-type ledger's entries, to assign accounts whose names or last four digits differ between the bank and the books.
- Tested end to end against a fake Plaid (`tests/integration/test_plaid_live.py`). The agent can't read connections or call these endpoints.

**Money: personal finance apart from the books** (`agent_tools/money/`). Personal accounts aren't a company. A Bank Connection account marked Personal Money gets a Money Account, and its lines arrive as Money Transactions: single entry, one category each or split across several (a Target receipt that's part groceries, part household supplies). Loans and investments are tracked by balance. Each line waits in an inbox with a suggested category (the person's own past choices for the payee, then Plaid's category) until the person accepts it, picks one or splits it. After each sync, transfers between the person's accounts are paired (a card payment from checking) and never count as spending. A line no personal account explains is checked against the business bank lines: a card the business paid or an owner draw (Paid by Business), money sent to the business (Put into Business). The business line is linked on the Money Transaction.

Who sees what:
- **Personal Finance** (a role, the owner only) sees Money: the Money page, which is the owner's landing page and an app on the apps screen, plus Holdings and Upcoming Payments.
- **Business** (page/business, `agent_tools/business.py`) is the books' landing page, for System Manager, Accounts Manager and Accounts User, and the accountant's home: books against bank per account, profit this month and year, what's waiting (bank lines, proposals, unpaid invoices and bills) and links to the usual reports. The owner switches between Personal and Business at the top of either page.
- **The owner's agent** (`eat agent provision --owner`: Agent, Auditor and **Owner Agent**) works Money as the owner would: it reads it, and categorizes, splits, notes, budgets and adds categories directly. Personal money isn't the books, so these aren't proposals; each call is in the Agent Action Log like any other. Bank logins (`bank_logins`, `assign_account`, everything in `plaid.py`) and which categories the accountant sees stay the owner's; a category the agent adds starts unshared. The Money doctypes give Owner Agent read only, and its edits go through the gated `money/api.py` methods, so generic REST can't change an amount, a payee or a category's sharing. A line the agent categorizes counts as reviewed, as if the owner had. Its log rows about Money are marked `personal`, and only the owner and that agent can read them (`audit.py`): the accountant reads the log too. Only a user with Personal Finance can provision it. The MCP server gives this key the `money_*` tools; a key without Owner Agent never gets them.
- **The accountant** (Accounts Manager or Accounts User) never reads Money. The **Owner Activity** report reads it for them: reviewed lines in categories marked *Accountant Sees These*, which by default are what the tax return needs (income, and the tax items: charity, taxes paid, medical, pharmacy, mortgage, student loans, education) and the three business categories, each with the business bank line on the other side where one is known. No balances, other spending, holdings or notes; a split shows only its shared parts. The owner can share or unshare any category. Books vs Bank (business accounts only) is open to them too.
- **The accountant's agent** (Agent and Auditor) reads the same lines through the `owner_activity` tool (`tools.owner_activity`), and nothing else of Money.

Tested in `tests/test_money.py` and `tests/integration/test_money_live.py`, including an accountant user refused Money, Holdings, Upcoming Payments and the page, and given the Business page.

## Hosting
One container that sleeps when idle, on Railway: [`deploy/railway/`](../deploy/railway/README.md).
- Frappe's scheduler checks the database every 4 minutes, which keeps a sleeping host awake around the clock. So the deployment runs no `bench schedule`. `agent_tools.tick` queues due jobs instead: an external cron calls it every 6 hours with a shared token (the call wakes the host), and while someone is signed in, it also runs at most every 4 minutes.
- Scheduled jobs remember when they last ran, so one that came due during sleep runs at the next tick.
- No socketio, so Desk pages don't update live.

## Phases
| Phase | What |
|---|---|
| P0 | Environment: a custom ERPNext v16 image, the `demo.localhost` site, an Intuit sandbox company |
| P1 | Extract: snapshot the sandbox company |
| P2 | Map, plan, apply |
| P3 | Verify: trial balances at 0.00 at every month-end |
| P4 | Frappe app: proposals, approval, action log, roles (done) |
| P5 | MCP server and the bank categorization flow (done) |
| P6 | README, architecture diagram, demo video, publish |

## Verification
- **Unit:** `uv run pytest`
  - mappers checked against synthetic QBO JSON;
  - idempotency (applying twice creates no duplicates);
  - plan-hash enforcement.
- **Integration:** run extract, plan, apply and verify against the local site on the sandbox company. `verify.md` must show 0.00 at every month-end.
- **Bank queue:** `tests/test_bank_queue.py` (unit: the state rules, keyset batching past 500 lines, lines added mid-sweep, idempotency) and `tests/integration/test_bank_queue_live.py` (620 lines with a rerun, pending and rejected proposals, four concurrent runs, and the check at 0). It refuses to run on `demo.localhost`; point `EAT_ERP_URL` at a scratch site. `bench/queue_load.py` is the load test.
- **Safety:** `tests/integration/test_agent_tools.py`. With the agent key, direct writes return 403; a proposal applies only on approval, as the approver; a failed apply rolls back and can be retried; proposals and log rows can't be edited or deleted, even by Administrator; every agent request, including denied ones, is logged.
- **End to end:** start an agent with `claude mcp add eat -- uv run eat mcp`, import a synthetic statement, have the agent propose categories, approve them in Desk, and check the reconciled Bank Transactions.
