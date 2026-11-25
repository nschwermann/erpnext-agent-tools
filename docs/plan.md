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
3. a match: ERPNext's matching, exact amount within 45 days;
4. the payee's history: its most-used account.
It files each as an Agent Proposal and returns the rest with the reason. A line a person rejected isn't proposed again.

**Score** (`logic.py`, `rule-v0`, computed in each executor's `prepare`, never by the agent). Categorize: (uses of the account + 1) / (uses + 2), lowered for a partial payee match, an amount outside the usual range or old history, capped for little history. Match: 97 with equal references, 90 when the description names the voucher's payee, else 60 split across same-amount candidates; a different reference caps it at 35. Transfer: 97 with the other side found, 80 when only the description names the account. A bank rule you made: 95. Tiers: Bulk 90+ with 10+ uses, Review 50 to 89, Hold below 50. A possible duplicate (same payee and amount already booked through another of your accounts within 7 days) forces Hold. The agent's own number is kept as `agent_confidence`; its flags can only lower a tier. Calibration on real labels, and optional Jev judgments, come next: see the confidence research.

## Agent tools (MCP)
**Read**
- `list_accounts`
- `trial_balance`
- `general_ledger`
- `list_bank_transactions`
- `match_candidates` (wraps `get_linked_payments`)
- `similar_history`
- `get_party`
- `list_proposals`

**Propose.** Each tool creates only an Agent Proposal; this is what runs on approval:

| Tool | On approval |
|---|---|
| `propose_categorization` | `create_bank_entry_and_reconcile` or `create_payment_entry_and_reconcile` |
| `propose_match` | `reconcile_vouchers` |
| `propose_transfer` | `create_internal_transfer` |
| `propose_journal_entry` | posts the journal entry |
| `propose_bank_rule` | creates a Bank Transaction Rule |
| `propose_party` | creates the party |

**How they're served.** Reads are whitelisted methods in `agent_tools.tools`, one request per tool, so each call is one Action Log row; the MCP server tags it with the tool name (`X-Agent-Tool`). `similar_history` matches payee words from the bank description against journal entry remarks (migrated QBO purchases carry the payee there, and so do bank entries the agent created) and supplier names on purchase invoices, and returns the accounts used, how often, typical amounts and examples. `match_candidates` is ERPNext's own `get_linked_payments` with exact amounts within 45 days.

**The MCP server** (`eat mcp`, stdio) only takes the agent user's key (`eat agent provision` saves it to `$EAT_DATA_DIR/agent.json`), never an admin login, and exits if `agent_tools.api.whoami` shows any role beyond Agent and Auditor. Its instructions tell the agent the workflow: match first, then history, honest confidence, and no guessing where there's no evidence.

**Bank data in:** `eat bank import <csv> --account <ledger account>` creates Bank Transactions directly (run as a person), each with a stable `transaction_id`, so re-importing a statement adds nothing. Later: Mercury's API and Amex CSVs.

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
- **Safety:** `tests/integration/test_agent_tools.py`. With the agent key, direct writes return 403; a proposal applies only on approval, as the approver; a failed apply rolls back and can be retried; proposals and log rows can't be edited or deleted, even by Administrator; every agent request, including denied ones, is logged.
- **End to end:** start an agent with `claude mcp add eat -- uv run eat mcp`, import a synthetic statement, have the agent propose categories, approve them in Desk, and check the reconciled Bank Transactions.
