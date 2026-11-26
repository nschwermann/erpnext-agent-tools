# Pre-registration: the cost and accuracy of the agent loop on the bank queue

Written 2026-11-25, after building the generator and the pipeline and running the rules engine with no model (no spend), before the pilot agent runs. Anything changed after the pilot is listed at the end, with the reason.

## The question

What does it cost per month, and how well does it work, to have Claude work the bank-feed queue through `eat mcp` after the rules engine has run? The judgment eval in `eval/` priced single model calls (about $1.40 a year). It didn't price the agent loop: many turns, each one resending the conversation and the tool results so far.

## What is measured

One **trial** is one month of statements worked end to end, starting from the same database state:

1. `bench/site.sh restore`: the seeded backup of `loadtest.localhost`. It is the Intuit sandbox company migrated from its QBO snapshot, plus 11 months of synthetic bank history (January to November 2026, 2,352 journal entries; 2025 is closed), with every payment and journal entry through 2026-11-30 marked cleared, as if earlier statements were reconciled.
2. **Setup:** what a bookkeeper enters before the statement arrives: invoices, bills, recorded customer payments, checks written, and one card purchase entered from its receipt.
3. **Import:** December 2026 checking, Mastercard and savings statements with `eat.bank.import_csv`.
4. **Rules engine:** `agent_tools.engine.run` as the agent user, the call `eat agent rules` makes, with `limit=5000` (its default of 500 would skip lines at the 1,000-line volume).
5. **Agent:** `claude -p "<demo/agent/work-the-bank-queue.md>" --bare --model <id> --mcp-config <eat on this site> --strict-mcp-config --tools "" --allowedTools mcp__eat --output-format stream-json --verbose --max-budget-usd 15`.
   - `--bare` makes the API key the only credential Claude Code will use, and loads no CLAUDE.md, plugins, hooks or memory, so the run is what a fresh deployment would send.
   - `stream-json` is a superset of `--output-format json`: the same final result object (`total_cost_usd`, `usage`, `modelUsage`, `num_turns`), plus the usage of every request and every tool call.
   - Effort is Claude Code's default for each model; the init event records the version.
6. **Score:** every proposal against the truth file.

## Data

`bench/generate.py`, deterministic. Synthetic payees (`bench/catalog.py`) on top of the sandbox company's customers, suppliers and chart. No real company data.

| Volume | Sets | Lines per set | Mix |
|---|---|---|---|
| 300 a month | 3 (seeds 1 to 3) | about 291 to 294 | repeat payees with history about 72%; recorded customer payments, checks and ACH bill payments to match; transfers with and without the other side imported; card payments; about 20 new payees; 2 word-collision traps; refunds, a duplicate across accounts, a double-posted line, an unusual amount, a bounced check |
| 1,000 a month | 3 | about 914 to 1,009 | the same mix, scaled |

Every line has a truth row with an action (categorize to an account, match a voucher, transfer with an account, or decline) and a policy:

- **propose:** the evidence settles it. Leaving it is a miss.
- **either:** proposing the right thing is best, and leaving it for a person is acceptable. New payees whose description names the category, refunds, a check whose number differs from the recorded one.
- **decline:** a person has to decide. Any proposal is a guess; a guess held with a flag (tier Hold) is reported apart.

Lines from payees with a mixed history (Home Depot, Amazon, Hicks Hardware) are drawn across their accounts at random, so no one can get them right from the bank line alone. They are scored, and also reported separately.

## Design

| Model | 300 lines | 1,000 lines |
|---|---|---|
| Haiku 5.5 (`claude-haiku-5-5`) | sets 1, 2, 3 | set 1 |
| Sonnet 5.5 (`claude-sonnet-5-5`) | sets 1, 2, 3 | set 1 |
| Opus 5.5 (`claude-opus-5-5`) | sets 1, 2, 3 | set 1, if the budget allows |

Paired: every model sees the same three statement sets, so differences between models are not differences in data. The spread across a model's three trials covers both run-to-run variation and data variation; it is not a confidence interval.

## Metrics

**Rules engine (no model):** the share of lines it filed; the tier mix; accuracy against truth, overall and by tier; its mistakes by kind.

**Agent, per run:**

- Tokens: input, output, cache read and cache write, from `usage` and `modelUsage`.
- Cost: `total_cost_usd` as reported by Claude Code, cross-checked against list prices times tokens.
- Cost per run, per leftover line, and per month.
- Turns (`num_turns`), tool calls by tool, wall-clock time, API time.
- Accuracy on the lines the engine left:
  - precision of its proposals;
  - misses on `propose` lines;
  - declines on `decline` lines (correct), and guesses there (wrong, held or not).
- Review: of the engine's wrong proposals, how many the agent's final summary names (by proposal, transaction or description). This is an automated proxy; a sample is read by hand.

**Monthly and yearly cost:** a run works one month, so the cost per run is the cost per month. Yearly is 12 times that. Reported as the mean and the min to max across trials, per model and volume.

**Cost drivers:** per-request token usage over the run, the size of each tool result by tool, how often `list_proposals` and `run_rules` are re-read, and the fixed prompt resent each turn (system prompt, tool schemas, MCP instructions).

## Budget and stopping rule

- **$60 of API spend** in total.
- First one pilot trial per model at 300 lines (set 1). Their cost, times the planned trials, is the quote.
- If the quote exceeds $60, stop and report before the full runs. If it fits, run the plan, cheapest model first, and check spend after each run. If the running total plus the remaining runs' estimate would exceed $60, drop the lowest-priority runs: Opus at 1,000 lines first, then the second and third repeats at 1,000.
- Each run is also capped by `--max-budget-usd 15`.

## Tool-output changes

Only small, safe reductions of tool-result size, and only after the baseline runs. Each is measured before and after on the same set and model, reported with both numbers, and not mixed into the baseline figures.

## Changes after the pilot

Pilot, 300 lines, set 1, one run each: Haiku 5.5 $0.016, Sonnet 5.5 $0.211, Opus 5.5 $0.684 (`total_cost_usd`; `apiKeySource` is `ANTHROPIC_API_KEY` in every init event).

**Quote for the plan above:** 9 runs at 300 lines, about $2.70; 3 runs at 1,000 lines at about 3.3 times the 300-line cost, about $3. About $6 in all, a tenth of the budget.

Because the plan costs so little, it is extended before any full run, to get a better spread rather than to look for a result:

| Added | Why | Estimate |
|---|---|---|
| A second run of every 300-line set, every model (the pilot is run 1 of set 1) | Separates run-to-run variation (same data twice) from data variation (three sets) | $2.70 |
| 1,000 lines: all three sets, all three models | A spread at the heavier volume too | $9 |
| Opus 5.5 at `--effort low`, 300 lines, sets 1 to 3 | Effort is the first cost lever for the most expensive model | $1.50 |
| One tool-output reduction, measured before and after (see below) | The cost-driver question | $3 |

Revised estimate: about $17, plus the $0.91 pilot. The stopping rule is unchanged: check the running total after every run, stop and report before $60.

The pilot also showed two things the scoring has to handle, decided now rather than after seeing more results:

- Opus proposed matching two customer deposits to their open Sales Invoices with `propose_match`. ERPNext's reconciliation accepts a Sales Invoice as a voucher, but matching a bank line to an unpaid, non-POS invoice records no payment, so this is scored as wrong (the truth for these lines is decline: a person records the payment). It is also reported as a gap in the Match executor.
- `--output-format stream-json` gives per-request usage at the start of streaming, so per-request output tokens are not final. Costs by token kind come from the run's `modelUsage` totals, which reproduce `total_cost_usd` exactly.

## Changes during the full runs

- **Added after seeing the 1,000-line baseline: the `limit` variant** (1,000 lines, all sets and models, `run_rules` asking for 5,000 lines through `bench/variant_mcp.py`). The baseline 1,000-line runs showed the agent's `run_rules` call returning leftovers only from the first 500 lines, so the agent never saw about half its queue. The baseline rows are kept as measured; the `limit` rows are what a month costs when the agent sees everything. Cost: $4.86.
- **The tool-output reduction measured was `compact`** (no JSON indentation, no null fields, two redundant `list_accounts` fields), on Sonnet and Opus at 300 lines, one run per set, against the six baseline runs.
- **`op read` failed once mid-batch**, and the batch resumed at the run that failed. `trial.py` now retries the read.
- Total spend for everything: $18.68.
