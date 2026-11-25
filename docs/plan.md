# Design and plan

## Goal
Move a QuickBooks Online company to ERPNext with its **full history**, proven correct by matching the trial balance at every month-end. Then let LLM agents work the books, starting with bank-transaction categorization, without ever giving them direct write access to the ledger.

## Why not an existing ERPNext MCP server?
Frappe v16 ships a generic MCP endpoint (`/api/v2/mcp`), and several community servers exist. They expose CRUD: an agent can do whatever its API key allows. This project adds:

1. **Read-only enforced by the server.** The agent's ERPNext user has the `Agent` role. That role can read accounting doctypes and create `Agent Proposal` documents, and nothing else. A direct `POST /api/resource/Journal Entry` with the agent's key returns 403.
2. **Human approval inside ERPNext.** A user with `Agent Approver` approves or rejects proposals in Desk, one at a time or in bulk. The approved action runs as that user.
3. **An audit trail inside your own ERP.** Every tool call writes an `Agent Action Log` row, and no role can delete one. Ledger doctypes already keep field-level history (`track_changes`).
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

**Bank data in:** `eat bank import --csv` goes through Bank Statement Import.

## Phases
| Phase | What |
|---|---|
| P0 | Environment: a custom ERPNext v16 image, the `demo.localhost` site, an Intuit sandbox company |
| P1 | Extract: snapshot the sandbox company |
| P2 | Map, plan, apply |
| P3 | Verify: trial balances at 0.00 at every month-end |
| P4 | Frappe app: proposals, approval, action log, roles |
| P5 | MCP server and the bank categorization flow |
| P6 | README, architecture diagram, demo video, publish |

## Verification
- **Unit:** `uv run pytest`
  - mappers checked against synthetic QBO JSON;
  - idempotency (applying twice creates no duplicates);
  - plan-hash enforcement.
- **Integration:** run extract, plan, apply and verify against the local site on the sandbox company. `verify.md` must show 0.00 at every month-end.
- **Safety:** with the agent key, a direct ledger write returns 403, `propose_*` creates only a proposal, and every call is logged.
- **End to end:** start an agent with `claude mcp add eat -- uv run eat mcp`, import a synthetic statement, have the agent propose categories, approve them in Desk, and check the reconciled Bank Transactions.
