# Amendments to the benchmark

Changes to the truth, the scoring or the prompt after `PREREGISTRATION.md` was written. Each one says when it was made and why. `bench/rescore.py` re-scores every raw run both ways, as preregistered and as amended (`results/rescore.json`).

## A1: an unrecorded customer receipt can be recorded as a payment (2026-11-26)

**Made after seeing results.** The rules engine and the agent gained `Record Payment`: a Payment Entry against an open invoice, reconciled to the bank line on approval. The truth had labelled every `receipt_unrecorded` line (a customer paying an open invoice that has no payment recorded) **decline**, with the note "a person records it". Those labels were written when no tool could record a payment, so declining was the only right move.

**The change.** A `receipt_unrecorded` line is now **either**: Record Payment against that line's invoice is correct, and leaving it for a person is still fine. Any other proposal on it stays wrong (a match to the unpaid invoice, or a categorization to income or receivables). In each set, exactly one open invoice fits each such line, for that customer and amount. `generate.py` writes the new label. `score.py` applies the amendment to truth files written before it (`amend`), and `score(..., amended=False)` scores as preregistered.

**What it changes.** Nothing for runs before Record Payment existed, apart from moving those lines from the decline count to the either count. For example, Sonnet 5.5 at 300 lines declined 101 of 102 lines it should decline, preregistered, and 89 of 90 amended. For rules-engine runs with Record Payment, the engine's two payments a set count as right instead of wrong.

**Not amended.** Each set's Hall Properties rent line (950.00) stays "categorize to Rent". The migrated sandbox company has an open Hall Properties bill for 950.00, and the engine now proposes paying it, at Review. That counts as wrong. It's a judgment case: if the bill is really open, paying it is the better booking.

## Scoring by bank line (2026-11-26)

The rules engine can now run in the background as each line is imported, filing as its own user (`rules-engine@agent-tools.localhost`). So `score.py` reads every proposal by bank line and splits them by who filed them: the rules engine's user, or a rules-engine run before the agent started, against everything after. Before this, the split read the engine's run response (`run["rules"]["filed"]` and `left`). For every run before the change, both give the same numbers (`rescore.py`, columns "stored" and "now"), because the engine then filed only through that one call. On the benchmark site the background queue is off by default (`bench/site.sh restore`), so a trial's engine still runs once, when `trial.py` calls it.

## Prompts (2026-11-26)

The preregistered runbook is frozen at `prompts/work-the-bank-queue.v1.md`, from git at the commit the benchmark ran on. It is `trial.py`'s default, so baseline comparisons keep using it. `prompts/work-the-bank-queue.v2.md` is the current demo runbook: work the leftovers with `list_needs_person`, review the engine's Review and Hold proposals with `review_queue`, raise concerns with `flag_proposal`, and record unpaid invoices with `propose_payment`. Each run records the prompt it used (`run["prompt"]`: version, file, sha256). Runs before this field existed used v1. The exceptions are `claude-sonnet-5-5-review`, which used a draft of v2 without the `propose_payment` sentence, and `claude-sonnet-5-5-after-c`, which used v2 as it is now.
