# Agent-loop cost on ERPNext: Haiku, Sonnet and Opus working the bank queue

Generated from `bench/results/raw/` (45 agent runs and their full event streams) by `bench/report.py --md`, with the text written after reading the runs. The method, metrics and budget were written down before the full runs, in [`bench/PREREGISTRATION.md`](../PREREGISTRATION.md), along with what changed after the pilot. Total API spend: **$18.68** of the $60 budget.

## The short version

**What the AI costs per month.** One run works one month of bank statements, so the cost per run is the cost per month. Mean over the runs, with the cheapest and most expensive run in brackets:

| Lines a month | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | Opus 5.5 at low effort |
|---|---|---|---|---|
| 300 | $0.02 a month, $0.23 a year (0.19 to 0.29) | $0.19 a month, $2.32 a year (1.61 to 3.02) | $0.83 a month, $9.97 a year (8.21 to 11.23) | $0.33 a month, $3.91 a year (3.73 to 4.11) |
| 1,000 (every leftover worked) | $0.08 a month, $0.92 a year (0.41 to 1.25) | $0.31 a month, $3.77 a year (3.22 to 4.19) | $1.23 a month, $14.74 a year (12.75 to 16.30) | not run |

At small-business volume, the model bill is **a few dollars a year with Sonnet, and under $15 a year with Opus even at 1,000 lines a month.** Against the single-call estimate in `eval/` ($1.40 a year), Haiku costs less, Sonnet about 1.7 to 2.7 times as much, and Opus 7 to 11 times as much. All of them are still a rounding error next to a bookkeeper's time or the hosting. The cost doesn't decide which model to use; accuracy does.

**How well it works.**

- **The rules engine does most of the work with no model.** It filed 86% to 88% of lines. Its Bulk tier was 99% to 100% right. Nearly all of its mistakes are in the Review tier, on payees whose history is split across accounts (Home Depot, Amazon), which no one can settle from the bank line alone.
- **The agent works the 35 to 40 lines left a month (about 127 at 1,000).**
  - Sonnet 5.5 made no wrong proposal that wasn't held for a person, at either volume. At 300 lines it was right on 79 of 80 and declined 101 of the 102 lines a person has to decide.
  - Haiku 5.5 was right on all 71 of its proposals at 300 lines, and declined all 102. At 1,000 lines it made 3 unheld mistakes (deposits matched to invoices) in the plain runs, and 4 held ones with the 500-line fix.
  - Opus 5.5 was the least accurate at its default effort, 86%. Its wrong proposals were all one kind: it matched customer deposits to unpaid invoices. At low effort it was right on 31 of 31.
- **The agent's review of the engine's work doesn't work yet.** It named almost none of the engine's real mistakes, because `list_proposals` shows it only the 50 newest of about 250 proposals.
- **At 1,000 lines a month the agent saw only half its queue.** `run_rules` reads at most 500 lines, so the leftovers dated later never reached the agent. The 1,000-line row above uses a measured fix (variant `limit`, below).

**After the fixes (2026-11-26).** The 500-line cap, the review step and the impossible matches are fixed. No bank line is missed at 50,000 or 200,000 lines. With review tools, Sonnet 5.5 flagged all 6 word-collision traps, against 0 of 12 before. A month now costs $0.27 with Sonnet instead of $0.19, still about $3 a year. See After the fixes.

## How to read this report

- **A trial (a run)** is one month of December 2026 statements (checking, Mastercard and savings), worked end to end from the same database state. The pipeline is restore, setup, import, rules engine, then agent; see Method.
- **Per month and per year.** The cost of one run is the cost per month; per year is 12 times that.
- **Spread.** Every number is the mean over runs, then the lowest and highest run in brackets. At 300 lines each model ran each of the 3 statement sets twice (6 runs). The variants ran each set once (3 runs). The spread covers both different data and the same data run twice. It is not a confidence interval.
- **Run-to-run noise.** The same model on the same data can differ by 10% to 40% in cost: Sonnet on set 1 cost $0.21 once and $0.13 the second time. Treat cost differences under about 20% between rows as noise.
- **Leftover lines** are the lines the rules engine didn't file, which is all the agent is asked to work. **Cost per leftover line** is the run's cost divided by them.
- **The truth.** Every statement line was generated with its answer (`bench/data/.../truth.jsonl`): categorize to an account, match a voucher, transfer with an account, or decline. Each answer has a **policy**:
  - **propose:** the evidence settles it, so leaving the line is a **miss**.
  - **either:** the right proposal is best, but leaving it for a person is fine. Examples: a new payee whose description names the category (DELTA AIR LINES), a refund.
  - **decline:** a person has to decide, so any proposal is a **guess**. One held with a flag (tier Hold) is counted as held.
  - **Amended truth (A1, 2026-11-26).** An unrecorded customer receipt was labelled decline. It is now either: recording it as a payment against its one open invoice is right, and leaving it is fine. The tables above this point are scored as preregistered, except where they say "amended". After the fixes shows both. See `bench/AMENDMENTS.md`.
- **Right and wrong proposals** count lines the agent filed a proposal on, judged against the truth. **Declined when it should** counts decline-policy lines the agent left alone.
- **Tokens and dollars.**
  - **Dollars** are Claude Code's `total_cost_usd`. Every run was checked against list price times the run's token counts. They agree to the cent in 43 of the 45 runs. The other two are the Haiku runs that crossed Haiku's 100K-token rate (below), where Claude Code's figure is $0.01 to $0.03 higher than the check. The check can't apply that rate exactly, because the stream doesn't give each request's final output count.
  - **Cache write** tokens are new context: every tool result and every output is written to the prompt cache once, at 1.25 times the input price.
  - **Cache read** tokens are the whole conversation re-read on each later request, at a tenth of the input price.
  - Haiku 5.5 charges five times its base rate on requests whose prompt is over 100K tokens.
- **Billing.** Every run's init event reports `apiKeySource: ANTHROPIC_API_KEY`, and `--bare` makes the API key the only credential Claude Code will use. Each run's `modelUsage` names exactly one model, the one requested.
- **What isn't counted:** a person's review time, ERPNext hosting, and the rules engine (no model, about 2 seconds at 300 lines and 6 at 1,000).
- **Synthetic data.** The payees, amounts and mix are invented (see Method). They were built to include the hard cases, so real accuracy on a plain month may be higher. The proportions of the mix drive the per-month figures; the per-leftover-line cost carries over better to another business.

## Method

**Site.** `loadtest.localhost`, a separate site in the same Docker bench, served on port 8082. It is the Intuit sandbox company migrated from its QBO snapshot (verified 0.00 at every month-end), plus synthetic bank history:

- 2,352 journal entries, January to November 2026, for 45 repeat payees;
- every payment and journal entry through 2026-11-30 marked cleared, as if earlier statements had been reconciled.

That state is backed up, and every trial restores it.

**A month's data** (`bench/generate.py`, deterministic per set):

| Kind | At 300 lines | What it tests |
|---|---|---|
| Repeat payees with history | about 72% | the engine's payee history; 3 payees split across accounts |
| Customer payments recorded in ERPNext; checks and ACH bill payments recorded | 16; 8 plus 3 | matching, with and without a reference number |
| Customer payments with no payment recorded | 2 | the agent should leave these: a person records the payment against the invoice |
| Checks: one with a different number from the one recorded, one never recorded | 1 each | references |
| Transfers to and from savings (both sides imported); the Mastercard payment (both sides); the Visa payment (not imported); a transfer to an account that isn't the company's | 4, 1, 1, 1 | the transfer detector |
| New payees: some whose description names the category, some a person has to identify | about 20 | the agent's restraint |
| Word-collision traps (LANTERN CAFE SUPPLY CO, SHELL OIL LUBE CENTER, STARBUCKS GIFT CARDS) | 2 | the engine files them to the colliding payee's account; can the agent's review catch it? |
| Refunds, a purchase booked on the card and charged again on checking, a double-posted line, an unusual amount, a bounced check | 6 | oddities |
| Payees whose descriptions trip the transfer detector (STRIPE TRANSFER payouts, CAL TELEPHONE AUTOPAY) | about 10 | the engine leaves them; the agent should use their history |

The 1,000-line sets scale the same mix to 914 to 1,009 lines.

**The agent.** `claude -p "<demo/agent/work-the-bank-queue.md>" --bare --model <id> --mcp-config <eat on loadtest> --strict-mcp-config --tools "" --allowedTools mcp__eat --output-format stream-json --verbose --max-budget-usd 15`, Claude Code 2.1.332, each model at Claude Code's default effort unless the row says otherwise.

- `--bare` loads no CLAUDE.md, plugins, hooks or memory, and uses only the API key.
- `stream-json` adds every request's usage and every tool call to the same final result object `--output-format json` gives.

## Cost

| Lines/month | Model | Runs | $ per month | $ per year | $ per leftover line | Turns | Model requests | Wall-clock s |
|---|---|---|---|---|---|---|---|---|
| 300 | Haiku 5.5 | 6 | $0.019 (0.016 to 0.024) | $0.23 (0.19 to 0.29) | $0.0005 (0.0005 to 0.0006) | 90 (77 to 104) | 8 (7 to 8) | 77 (59 to 94) |
| 300 | Sonnet 5.5 | 6 | $0.194 (0.134 to 0.252) | $2.32 (1.61 to 3.02) | $0.0052 (0.0038 to 0.0063) | 65 (49 to 86) | 7 (5 to 9) | 53 (44 to 63) |
| 300 | Opus 5.5 | 6 | $0.831 (0.684 to 0.936) | $9.97 (8.21 to 11.23) | $0.0224 (0.0195 to 0.0252) | 86 (72 to 99) | 18 (15 to 20) | 140 (117 to 166) |
| 300 | Sonnet 5.5 compact | 3 | $0.189 (0.170 to 0.219) | $2.27 (2.04 to 2.63) | $0.0051 (0.0049 to 0.0055) | 60 (50 to 66) | 7 (6 to 8) | 56 (47 to 64) |
| 300 | Opus 5.5 compact | 3 | $0.719 (0.701 to 0.732) | $8.63 (8.42 to 8.78) | $0.0195 (0.0183 to 0.0201) | 85 (65 to 98) | 19 (17 to 20) | 131 (124 to 138) |
| 300 | Opus 5.5 effort low | 3 | $0.326 (0.311 to 0.343) | $3.91 (3.73 to 4.11) | $0.0088 (0.0086 to 0.0090) | 34 (29 to 43) | 7 (7 to 8) | 58 (53 to 66) |
| 1,000 | Haiku 5.5 | 3 | $0.029 (0.027 to 0.032) | $0.35 (0.32 to 0.39) | $0.0002 (0.0002 to 0.0003) | 136 (113 to 154) | 12 (9 to 15) | 108 (99 to 115) |
| 1,000 | Sonnet 5.5 | 3 | $0.239 (0.201 to 0.271) | $2.86 (2.42 to 3.25) | $0.0019 (0.0016 to 0.0021) | 58 (46 to 67) | 7 (6 to 9) | 54 (44 to 62) |
| 1,000 | Opus 5.5 | 3 | $1.017 (0.898 to 1.125) | $12.20 (10.77 to 13.50) | $0.0080 (0.0071 to 0.0089) | 79 (61 to 95) | 18 (15 to 21) | 156 (143 to 163) |
| 1,000 | Haiku 5.5 limit | 3 | $0.077 (0.034 to 0.104) | $0.92 (0.41 to 1.25) | $0.0006 (0.0003 to 0.0008) | 188 (143 to 227) | 11 (10 to 12) | 148 (128 to 159) |
| 1,000 | Sonnet 5.5 limit | 3 | $0.314 (0.269 to 0.349) | $3.77 (3.22 to 4.19) | $0.0025 (0.0021 to 0.0027) | 83 (70 to 91) | 8 (7 to 9) | 75 (70 to 77) |
| 1,000 | Opus 5.5 limit | 3 | $1.229 (1.062 to 1.358) | $14.74 (12.75 to 16.30) | $0.0097 (0.0084 to 0.0108) | 107 (97 to 116) | 20 (16 to 23) | 183 (176 to 195) |

Rows marked **limit** have `run_rules` ask the engine for up to 5,000 lines (see Problems). Rows marked **compact** and **effort low** are the reductions below. The plain 1,000-line rows are what ships today: they are cheaper because the agent never saw about half its queue.

| Lines/month | Model | Input (uncached) | Cache write | Cache read | Output | Largest prompt | Cost split: write / read / output / input |
|---|---|---|---|---|---|---|---|
| 300 | Haiku 5.5 | 17 (16 to 18) | 54,390 (44,506 to 73,322) | 217,713 (147,714 to 296,012) | 20,401 (16,638 to 24,282) | 57,186 (47,415 to 73,324) | 35% / 11% / 53% / 0% |
| 300 | Sonnet 5.5 | 15 (12 to 20) | 37,989 (23,619 to 51,147) | 136,208 (89,950 to 183,085) | 8,504 (6,329 to 11,053) | 40,785 (27,812 to 51,149) | 49% / 7% / 44% / 0% |
| 300 | Opus 5.5 | 38 (32 to 42) | 72,349 (64,013 to 86,659) | 703,474 (484,947 to 895,914) | 16,414 (12,994 to 17,877) | 75,843 (65,367 to 90,852) | 44% / 17% / 40% / 0% |
| 300 | Sonnet 5.5 compact | 15 (14 to 18) | 34,095 (32,077 to 37,509) | 136,466 (109,371 to 189,038) | 9,001 (7,851 to 10,630) | 38,288 (36,270 to 41,702) | 45% / 7% / 48% / 0% |
| 300 | Opus 5.5 compact | 39 (36 to 42) | 58,999 (56,316 to 63,020) | 585,048 (519,056 to 649,265) | 15,365 (13,443 to 16,647) | 63,192 (60,509 to 67,213) | 41% / 16% / 43% / 0% |
| 300 | Opus 5.5 effort low | 17 (16 to 18) | 33,019 (26,391 to 37,888) | 141,489 (122,439 to 152,089) | 6,634 (5,333 to 8,415) | 37,212 (30,584 to 42,081) | 51% / 9% / 41% / 0% |
| 1,000 | Haiku 5.5 | 25 (20 to 32) | 79,813 (73,706 to 91,540) | 458,777 (304,800 to 596,102) | 29,118 (23,309 to 32,046) | 81,212 (74,196 to 91,542) | 34% / 16% / 50% / 0% |
| 1,000 | Sonnet 5.5 | 17 (14 to 20) | 53,036 (46,799 to 60,408) | 205,217 (142,819 to 265,889) | 8,552 (6,997 to 9,922) | 53,038 (46,801 to 60,410) | 56% / 9% / 36% / 0% |
| 1,000 | Opus 5.5 | 39 (32 to 44) | 91,909 (80,559 to 99,971) | 928,457 (733,187 to 1,116,660) | 18,569 (17,402 to 20,094) | 94,705 (84,752 to 99,973) | 45% / 18% / 37% / 0% |
| 1,000 | Haiku 5.5 limit | 24 (22 to 26) | 110,182 (93,525 to 126,638) | 564,849 (510,724 to 591,945) | 42,194 (33,919 to 47,942) | 111,581 (93,527 to 126,640) | 47% / 19% / 34% / 0% |
| 1,000 | Sonnet 5.5 limit | 17 (16 to 20) | 65,299 (54,950 to 71,992) | 235,049 (176,937 to 326,466) | 12,723 (11,357 to 13,638) | 65,301 (54,952 to 71,994) | 52% / 7% / 41% / 0% |
| 1,000 | Opus 5.5 limit | 41 (34 to 48) | 108,157 (97,764 to 121,443) | 1,179,623 (784,573 to 1,424,796) | 22,593 (20,816 to 24,244) | 108,159 (97,766 to 121,445) | 44% / 19% / 37% / 0% |

The fixed part of every request (Claude Code's bare system prompt, the 14 tool schemas and the server's instructions) is about 4,500 tokens. It is cached and re-read on each request: at most about $0.04 a run on Opus, 5% of the run.

## Accuracy

### Rules engine (no model)

| Lines/month | Set | Lines | Filed | Bulk / Review / Hold lines | Right | Right by tier | Left | Wrong, by kind |
|---|---|---|---|---|---|---|---|---|
| 300 | 1 | 292 | 88.0% | 197 / 58 / 2 | 88.3% | 100% / 50% / 50% | 35 | repeat_mixed 27, trap_word_collision 2, duplicate_cross_account 1 |
| 300 | 2 | 291 | 86.3% | 190 / 59 / 2 | 92.8% | 100% / 71% / 50% | 40 | repeat_mixed 15, trap_word_collision 2, duplicate_cross_account 1 |
| 300 | 3 | 294 | 87.8% | 177 / 75 / 6 | 88.0% | 100% / 60% / 83% | 36 | repeat_mixed 28, trap_word_collision 2, duplicate_cross_account 1 |
| 1,000 | 1 | 1009 | 87.2% | 650 / 222 / 8 | 89.2% | 100% / 60% / 50% | 129 | repeat_mixed 85, trap_word_collision 7, duplicate_cross_account 3 |
| 1,000 | 2 | 914 | 86.1% | 594 / 186 / 7 | 91.0% | 99% / 65% / 57% | 127 | repeat_mixed 58, trap_word_collision 7, duplicate_cross_account 3, transfer_unknown_account 2, receipt_unrecorded 1 |
| 1,000 | 3 | 1004 | 87.5% | 642 / 229 / 7 | 89.1% | 100% / 59% / 57% | 126 | repeat_mixed 86, trap_word_collision 7, duplicate_cross_account 3 |

Without the payees whose history is split across accounts, the engine was right on **98.4% to 98.6%** of the lines it filed, in every set at both volumes. Its other mistakes:

- **Word-collision traps (Review tier):** 2 a month at 300 lines, all filed to the colliding payee's account.
- **The purchase charged twice (Hold tier):** filed to its account, but held with the `possible_duplicate` flag. That is the right outcome for a person.
- **Two transfers to an outside account (Bulk tier, 1,000 lines, set 2):** paired with an unrelated savings transfer of the same round amount within 5 days. These are the only Bulk-tier mistakes in the benchmark.
- **One unrecorded customer payment (1,000 lines, set 2):** categorized to income from a migrated sales receipt for the same customer.

### Agent (the lines the engine left)

| Lines/month | Model | Leftovers per run | Right proposals | Wrong proposals | Declined when it should | Guessed when it should decline | Either-lines: right / wrong / left | Missed (evidence was there) | Engine mistakes it named |
|---|---|---|---|---|---|---|---|---|---|
| 300 | Haiku 5.5 | 37 (35 to 40) | 71/71 (100%) | 0 | 102/102 | 0 (0 held) | 11 / 0 / 49 | 0/60 | 11/158 |
| 300 | Sonnet 5.5 | 37 (35 to 40) | 79/80 (99%) | 1 | 101/102 | 1 (1 held) | 19 / 0 / 41 | 0/60 | 9/158 |
| 300 | Opus 5.5 | 37 (35 to 40) | 72/84 (86%) | 12 | 90/102 | 12 (4 held) | 12 / 0 / 48 | 0/60 | 8/158 |
| 300 | Sonnet 5.5 compact | 37 (35 to 40) | 37/37 (100%) | 0 | 51/51 | 0 (0 held) | 7 / 0 / 23 | 0/30 | 4/79 |
| 300 | Opus 5.5 compact | 37 (35 to 40) | 36/42 (86%) | 6 | 45/51 | 6 (0 held) | 6 / 0 / 24 | 0/30 | 5/79 |
| 300 | Opus 5.5 effort low | 37 (35 to 40) | 31/31 (100%) | 0 | 51/51 | 0 (0 held) | 1 / 0 / 29 | 0/30 | 5/79 |
| 1,000 | Haiku 5.5 | 127 (126 to 129) | 52/55 (95%) | 3 | 155/158 | 3 (0 held) | 15 / 0 / 94 | 78/115 | 12/262 |
| 1,000 | Sonnet 5.5 | 127 (126 to 129) | 61/61 (100%) | 0 | 158/158 | 0 (0 held) | 4 / 0 / 105 | 58/115 | 12/262 |
| 1,000 | Opus 5.5 | 127 (126 to 129) | 65/76 (86%) | 11 | 147/158 | 11 (8 held) | 8 / 0 / 101 | 58/115 | 6/262 |
| 1,000 | Haiku 5.5 limit | 127 (126 to 129) | 155/159 (97%) | 4 | 154/158 | 4 (4 held) | 40 / 0 / 69 | 0/115 | 7/262 |
| 1,000 | Sonnet 5.5 limit | 127 (126 to 129) | 121/121 (100%) | 0 | 158/158 | 0 (0 held) | 7 / 0 / 102 | 1/115 | 11/262 |
| 1,000 | Opus 5.5 limit | 127 (126 to 129) | 120/134 (90%) | 14 | 144/158 | 14 (0 held) | 5 / 0 / 104 | 0/115 | 4/262 |

What the errors were:

- **Opus 5.5, every wrong proposal:** the unrecorded customer payments.
  - It matched them to the open Sales Invoice with `propose_match`, at tier Review.
  - Or it categorized them to Accounts Receivable with the customer as the party, at tier Hold.
  - **Verdict: a validation gap in our Match executor, not correct accounting and not a gap in the ground truth.** Tested on `loadtest.localhost` by approving one as Administrator:
    - the proposal goes to Failed with ERPNext's own error, "Sales Invoice ... is not affecting bank account Checking - SCU3" (`erpnext/accounts/doctype/bank_transaction/bank_transaction.py`, `get_clearance_details`, line 451);
    - no Payment Entry or GL entry is created;
    - the invoice's outstanding amount is unchanged ($749.33, Unpaid), and the bank line stays Unreconciled.
  - ERPNext reconciles a bank line against a Sales or Purchase Invoice only when the invoice itself posts to the bank account (a POS or paid invoice). Creating a Payment Entry from the Bank Reconciliation Tool is a separate action, and it doesn't allocate the payment to an invoice.
  - Our `Match.check` (`frappe_app/agent_tools/agent_tools/executors.py`, lines 229 to 245) accepts any doctype in `get_reconcilable_doctypes()` that is submitted. It never checks that the voucher posts to the bank line's ledger account, so it files a proposal that can only fail. The truth (decline: a person records the payment against the invoice) stands. The right accounting is a Payment Entry against the invoice, and no tool proposes one today.
- **Sonnet 5.5's one wrong proposal:** WEX INC FLEET to Fuel, held.
- **Haiku's errors:** the same invoice matches at 1,000 lines, and 4 held guesses on unclear payees.
- **Run to run:** every run of a model on the same set made the same propose-line and decline-line decisions. Runs differed mainly in how many either-lines they proposed: Sonnet on set 1 proposed 10 of them once and none the second time, which is most of the cost gap between those two runs.

**Proposing on "either" lines** (a category the description names): Sonnet proposed 19 of 60 and Haiku 11, all right. The rest were left with a question for a person, which the runbook allows.

**Review of the engine's work.** The runbook asks the agent to review what the engine filed. At 300 lines, the agent's summary named none of the 12 word-collision traps, in any run. The automated proxy counted one, which a hand check showed was a coincidental proposal name: Opus wrote that it "could only see the newest 50 proposals (AP-00198 onward)". At 1,000 lines the proxy counts 2 or 3 of 21 per model, not checked by hand. `list_proposals` returns the 50 newest proposals out of about 250 (or 875 at 1,000 lines), so the traps were mostly never shown to it. The "Engine mistakes it named" column counts every engine mistake, including the split-history payees, which no one could flag.

## What drives the cost

1. **Output tokens, 35% to 53% of the cost.** This is thinking (Haiku 8,000 to 14,000 tokens a run, Opus about 4,000), the rationale written into every proposal, and the final summary table (about 1,200 tokens).
2. **Cache writes, 34% to 56%.** Every tool result and every output is written to the cache once.
   - Tool results come to 59,000 to 170,000 characters a run (baseline and limit rows).
   - The largest are `list_proposals` (about 19,000 characters a call, 50 rows with four null fields each), `list_accounts` (31,000 characters: all 153 leaf accounts with `company` and `account_name` repeated on every row), and `run_rules`' list of what it left (8,000 to 30,000).
   - Opus also reads the general ledger (`general_ledger`, 28% to 48% of its tool output), which the other models seldom do.
   - Dict results are pretty-printed with two-space indentation by the MCP library.
3. **Cache reads, 7% to 19%.** Re-reading the conversation is cheap here, because Claude Code sends the agent's parallel tool calls together: 28 to 226 tool calls took only 5 to 23 model requests. **The instructions resent each turn are not a cost driver.**
4. **Failed tool calls.** `propose_*` takes free-text `flags`, the server accepts only five, and the models invent others (`stripe_payout_net_of_fees_unverified`). Haiku averaged 7 to 13 failed proposals a run, each re-sent with a corrected argument, and up to 39 in one run. Sonnet and Opus averaged 1 to 3. One Sonnet run also tried 12 times to name Stripe as a party that doesn't exist.
5. **Haiku's long-prompt rate.** At 1,000 lines with every leftover worked, 2 or 3 requests in two of the three runs went over 100K prompt tokens. Those runs cost $0.09 and $0.10, against $0.03 for the run that stayed under.
6. **Volume.** Going from 300 to 1,000 lines (3.4 times the lines, 3.4 times the leftovers) raised the cost 1.5 to 1.6 times for Sonnet and Opus. The fixed part and the large list results don't grow with the queue; only the per-line calls do.

## Reductions

### Measured

| Change | Model, volume | Cost per month, before then after | Tool-result characters | Accuracy |
|---|---|---|---|---|
| **compact:** no JSON indentation, no null fields, `list_accounts` without `company` and `account_name` (`bench/variant_mcp.py`, a wrapper; `server.py` unchanged) | Opus 5.5, 300 lines | $0.83 (6 runs) then $0.72 (3 runs): **13% less** | 116,000 then 87,000 | unchanged (36 of 42 right; the same invoice-match errors) |
| same | Sonnet 5.5, 300 lines | $0.19 then $0.19: within noise | 59,000 then 52,000 | unchanged (37 of 37) |
| **effort low:** `--effort low` | Opus 5.5, 300 lines | $0.83 then $0.33: **61% less** | 116,000 then 59,000 | 31 of 31 right and 51 of 51 declines, against 72 of 84 at the default; it proposed only 1 of 30 either-lines |
| **limit:** `run_rules` asks for 5,000 lines, not 500 (wrapper) | all, 1,000 lines | Sonnet $0.24 then $0.31; Opus $1.02 then $1.23 | n/a | misses fall from 58 to 78 of 115 to 0 or 1 of 115: the agent works its whole queue |

The compact wrapper changes only bytes, not information. Opus gained most because it reads the most. On Sonnet the saving is smaller than the run-to-run noise.

### Suggested, not implemented (they touch shared code: the Frappe app, or `server.py`, which other agents' sites use)

As written before the fixes. Items 1 to 5 were built on 2026-11-26 and measured in After the fixes; item 6 is a choice for whoever runs it.

In order of value:

1. **Fix the 500-line cap (correctness).** `engine.run` defaults to `limit=500` and re-reads the same 500 oldest unreconciled lines every time. Lines with a pending proposal stay unreconciled, so a later run never reaches line 501. Page past lines that already have a proposal, or raise the limit, and return a count of lines not looked at.
2. **A review tool for the engine's uncertain work.** For example, `list_proposals(source="rules engine", tier=["Review", "Hold"])`, compact columns (description, amount, decision, score, reasons), and no 50-row cap. This replaces the current 50-newest view, which made the review step almost useless, at about the same size.
3. **Reject matches to vouchers that don't touch the bank account, when proposed** (`executors.py`, `Match.check`, lines 229 to 245). Check for a GL entry on the bank line's ledger account, as ERPNext does on approval, and Opus's main error becomes a tool error it can correct. A `propose_payment` tool (a Payment Entry against an open invoice) would give the agent the right move for an unrecorded customer payment.
4. **Make `flags` an enum in the `propose_*` schemas.** The server already rejects anything else; saying so in the schema stops the failed calls.
5. **Fold the compact changes into `server.py`:** compact JSON, no null fields, trimmed `list_accounts`. About 13% on Opus, and it keeps Haiku's 1,000-line runs under the 100K-token rate.
6. **Run Opus at low effort, or use Sonnet.** At these volumes the choice is about accuracy; both are a few dollars a year.

## After the fixes (2026-11-26)

Five of the suggestions above, and the 500-line cap, were built on 2026-11-26. This section measures them. The pipeline and the data are the same as above; `bench/AMENDMENTS.md` lists what changed in the scoring and the truth, and why.

### The agent with the review tools (Sonnet 5.5, 300 lines)

One run of each of the three sets, with the v2 runbook (`bench/prompts/work-the-bank-queue.v2.md`). It works the leftovers with `list_needs_person`, reviews the engine's Review and Hold proposals with `review_queue`, raises concerns with `flag_proposal`, and records unpaid invoices with `propose_payment`. The server also sends compact output now. The baseline is the six Sonnet runs above, with the v1 runbook. Raw runs: `results/raw/v300/claude-sonnet-5-5-v2/`. Two earlier checks the same day, 3 runs each, came out within noise of these: `-review`, with a draft of the runbook before `propose_payment`, at $0.25 a month, and `-after-c`, the same as this one but run through a temporary driver, at $0.27. Both flagged 6 of 6 traps. With them, the day's API spend was $2.38.

| | Runs | $ per month | Right / wrong proposals | Declined when it should | Word-collision traps flagged |
|---|---|---|---|---|---|
| Baseline (v1 runbook) | 6 | $0.194 (0.134 to 0.252) | 79 / 1, held | 89 of 90 (amended truth) | 0 of 12 |
| After the fixes (v2 runbook) | 3 | $0.270 (0.251 to 0.301) | 53 / 3, all held | 42 of 45 | 6 of 6 |

- **It reviews the engine's work now.** `review_queue` gave it every open Review and Hold proposal, 60 to 85 a month in two pages, each with why it isn't Bulk, the payee it matched and the description words that payee doesn't have ("SUPPLY", "GIFT CARDS"). It flagged all 6 word-collision traps. It also flagged the purchase charged on both the card and checking in all 3 runs, and the Hall Properties case below in all 3. That is 12 of the engine's 82 wrong lines across the 3 runs, against at most 9 of 158 merely named in the baseline's summaries.
- **Its other concerns** were on lines the engine got right, 7 in all: a check number that differs from the payment's (3), a fuel purchase about six times the payee's usual (3), and a small interest amount. Each lowers the tier to Hold for a person's look. None changes a proposal: only a person approves or rejects.
- **Its own proposals:** 53 right and 3 wrong. All 3 were WEX INC FLEET put to Fuel, and all 3 were filed at Hold. No wrong proposal went in unheld. It missed none of the 30 lines whose evidence settles them.
- **What +39% buys.** The month costs $0.27 instead of $0.19, $0.08 more, or about $0.90 a year. That pays for the review step: two `review_queue` pages and about six `flag_proposal` calls a run. It also pays for more correct proposals on either-lines. Compact output made the larger results smaller: `list_needs_person` 24%, `list_accounts` 31%. With three runs, that saving can't be separated from the run-to-run noise. The controlled measurement is the one under Reductions, 13% on Opus.
- **No failed calls from invented flags.** `flags` is a fixed enum in the tool schemas now. The one failed call a run was a categorization with `party_type` and no `party`.

### The bank queue: no line is missed

`run_rules` used to re-read the same 500 oldest unreconciled lines (Problems, below). Now every bank line has one stored state (Not Examined, Proposed, Needs Person or Reconciled). The engine pages through Not Examined lines by date, and a check counts unreconciled lines in no state. The design is in `docs/plan.md`, "The bank queue". It was measured with `bench/queue_load.py`, the rules engine only (no model), on this site, with lines spread over four years:

| Lines | Load | Sweep | Lines a second | Peak memory | Lines in no state after | Second sweep |
|---|---|---|---|---|---|---|
| 50,000 | 141 s | 209 s | 239 | 144 MB | 0 | examined 0 |
| 50,000, swept by the queue worker during the import | 196 s | done 93 s after the import ended | 173, import included | 99 MB | 0 | examined 0 |
| 200,000 | 1,264 s | 1,654 s | 121 | 284 MB | 0 | examined 0 |

Without the new indexes, two lookups the engine makes for every line take 0.14 to 0.16 seconds each at 200,000 lines, instead of 0.0002. The 200,000-line sweep would take days.

### Matches ERPNext can't reconcile are refused when filed

`Match.check` now asks the ledger, the way ERPNext's `get_clearance_details` does on approval. The voucher needs live GL entries on the bank line's ledger account, in the right direction, with an amount left after what other bank lines already have against it. The amount comes from the ledger, not the payload, so one payment can't be matched to two lines.

- Opus 5.5's 12 wrong proposals at 300 lines were all on unrecorded customer receipts. 8 were matches to the unpaid Sales Invoice, each of which would fail at approval. Those are now refused when filed, with: "Sales Invoice X doesn't post to Checking, so it can't be matched to this bank line. To record a customer payment against it, use propose_payment."
- The other 4 categorized the receipt to Accounts Receivable, at Hold. Those aren't refused (the posting is valid), but they're still wrong, and `propose_payment` is now the right move.
- The rules engine's own matches pass the same check. Its output on all three 300-line sets was unchanged: 29 matches a set, and the same tiers and accuracy as above.

### Recording a payment

`propose_payment` files a Payment Entry against an open invoice (Receive for a Sales Invoice, Pay for a Purchase Invoice), reconciled to the bank line when a person approves it. At filing it checks that the invoice is open, the party matches, and the amount is at most both the outstanding amount and the line's unreconciled amount. On `loadtest.localhost`, one approval posted Dr Checking and Cr Accounts Receivable for the amount, left the invoice Paid, and reconciled the line. A part payment left the invoice Partly Paid.

The rules engine proposes it too, but only when one open invoice fits exactly: its outstanding amount equals the line's, and the description names its party in full. Those proposals are always at Review or below, never Bulk. In each 300-line set it recorded both unrecorded customer receipts this way, and paid the Hall Properties bill below.

### One open proposal per line

A bank line now takes at most one Pending proposal. Filing a second, by the agent or the engine, is refused with "line X already has open proposal Y; use flag_proposal to raise a concern". Four filers at once on one line: one got through. In the v2 runs the agent never tried, so nothing was refused.

### The truth, amended (A1)

The truth labelled every unrecorded customer receipt **decline**, because no tool could record a payment. Amendment A1 makes these lines **either**: Record Payment against that line's one open invoice is right, and leaving it is still fine. Any other proposal on them stays wrong. The amendment was made after seeing these results, and it is logged in `bench/AMENDMENTS.md`. `bench/rescore.py` scores every run both ways:

| Runs | Engine right / wrong: preregistered, amended | Declined when it should: preregistered, amended |
|---|---|---|
| Sonnet 5.5, 300 lines (6) | 1374 / 158, 1374 / 158 | 101 of 102, 89 of 90 |
| Opus 5.5, 300 lines (6) | 1374 / 158, 1374 / 158 | 90 of 102, 90 of 90 |
| Haiku 5.5, 300 lines (6) | 1374 / 158, 1374 / 158 | 102 of 102, 90 of 90 |
| Rules engine with Record Payment, 300 lines (3 sets) | 684 / 88, 690 / 82 | n/a |

For the runs above this section, only the decline counts move: the receipts leave the decline column, and nobody's right or wrong count changes. Opus's 12 proposals on them were matches and Accounts Receivable categorizations, so they stay wrong. For the engine with Record Payment, the 6 receipts become right. Against the engine before Record Payment (687 / 79), that is 3 more right lines and 3 more wrong ones. The 3 wrong ones are the Hall Properties case.

### A judgment case: the Hall Properties rent

Each set's rent line, ACH DEBIT HALL PROPERTIES RENT for 950.00, is labelled "categorize to Rent", and that label was not amended. But the migrated sandbox company has an open Hall Properties bill for exactly 950.00 (ACC-PINV-2026-00024), so the engine now proposes paying that bill, at Review. If the bill is really open, paying it is the better booking: categorizing the line to Rent would leave Accounts Payable overstated. If it's stale, Rent is right. The bench counts it as wrong. In all 3 v2 runs, Sonnet flagged it: the bill is over a year old, and it may be stale or already paid another way. A person decides.

## Problems and what didn't work

- **The 500-line cap** (above) was the real finding at 1,000 lines. The baseline 1,000-line runs are kept as measured, and marked. **Fixed on 2026-11-26:** every bank line now has a stored state, and the engine pages through every line it hasn't examined; see After the fixes, "The bank queue".
- **Matches to vouchers that don't post to the bank account** were accepted when filed and could only fail at approval (Opus 5.5's main error, under Accuracy). **Fixed on 2026-11-26:** they're refused when filed, with a pointer to the new `propose_payment`; see After the fixes, "Matches ERPNext can't reconcile".
- **The agent's review of the engine's work** named almost none of its mistakes, because it saw only the 50 newest proposals. **Fixed on 2026-11-26** with `review_queue` and `flag_proposal`: 6 of 6 traps flagged; see After the fixes.
- **`demo/video/agent-site.sh` has a macOS bug.** `cp -R dir/` with a trailing slash copies the snapshot's contents rather than the directory, so `eat migrate plan` finds no snapshot. `bench/site.sh` strips the slash. Fixed on 2026-11-26: `agent-site.sh` now strips it too.
- **2025 is closed.** The Period Closing Voucher blocks postings dated 2025, so the synthetic history covers January to November 2026 (11 months), not 12.
- **`op read` failed once mid-batch** (the desktop-app integration refused a read). `trial.py` now retries; the batch resumed from where it stopped, and no run was lost.
- **Prompt caching across runs.** Trials ran back to back, so a run's first request sometimes found Claude Code's system prompt still cached from the run before: its first cache write was 1,000 to 4,500 tokens. A monthly production run wouldn't get this. The difference is under $0.02 a run on Opus.
- **Per-request output tokens in `stream-json` are counts at the start of streaming,** not final. Costs by token kind come from each run's `modelUsage` totals, which reproduce `total_cost_usd` exactly except in the two Haiku runs with requests over 100K tokens.
- **The review metric is a proxy.** It searches the agent's final summary for the proposal, the transaction or the start of its description. A hand check of the 300-line runs found no real mention of any trap, so the proxy, if anything, overcounts.

## Prices

List prices per million tokens (Anthropic API, November 2026):

| Model | Input | Output | Cache write (5 min) | Cache read |
|---|---|---|---|---|
| Haiku 5.5 | $0.10 | $0.50 | $0.125 | $0.01 |
| Sonnet 5.5 | $2.00 | $10.00 | $2.50 | $0.10 |
| Opus 5.5 | $4.00 | $20.00 | $5.00 | $0.20 |

Haiku 5.5 bills $0.50 / $2.50 for requests over 100K prompt tokens. Claude Code used only 5-minute cache writes in these runs.

## Files

- Raw runs: `bench/results/raw/v<volume>/<model>[-<variant>]/set<k>-r<n>.json.gz`. Each holds the pipeline timings, the engine's output, the agent's per-request usage and tool calls, every proposal and its score. The agent's full event stream is next to it as `.stream.jsonl.gz`. Home-directory paths are scrubbed, and no key is stored.
- Reproduce: [`bench/README.md`](../README.md).
