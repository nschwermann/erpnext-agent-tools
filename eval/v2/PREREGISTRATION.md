# Judgment eval v2: pre-registration

Written 2026-11-25 19:12 CST, after the v2 cases and their split were fixed and before any model saw a v2 case. The file's modification time is the record; nothing is committed. Anything changed after this point goes under **Amendments** at the end, with the time and the reason, and the report says so.

## What v2 asks

The same four judgments as v1, the same four models, and the same bar. v2 asks whether v1's conclusions survive a set four to seven times larger, harder cases, a fixed is_transfer question, thresholds chosen on separate data, and confidence intervals.

v1's recommendations, which v2 tests:

1. same_payee: Haiku 5.5 (or Jev where its data terms are acceptable).
2. account_for_new_payee: Sonnet 5.5.
3. is_transfer: Jev or Sonnet 5.5, after code checks own-account names.
4. voucher_match: Haiku 5.5.
5. Sonnet 5.5 is the only model that meets the bar on all four judgments.
6. Opus 5.5 at low effort is no better than Sonnet on these judgments.

A recommendation **holds** if, on the v2 test set, the recommended model meets the bar and no other model is significantly more accurate (see Significance). It **holds with confidence** if the lower end of the recommended model's 95% interval also clears the bar. It **fails** if the recommended model misses the bar on the point estimate.

## Cases

Built by `python eval/build_cases.py --version v2` from `eval/cases_v2.py`. Labels are set by construction, before any model run. The rules are in that file's docstring and in `eval/README.md`.

| Judgment | Cases | Scored | Dev | Test | Debatable | sha256 (first 16) |
|---|---|---|---|---|---|---|
| same_payee | 337 | 313 | 94 | 219 | 24 | d51fbb9c9fe7e144 |
| account_for_new_payee | 242 | 207 | 62 | 145 | 35 | bc6abe163e82f861 |
| is_transfer | 241 | 232 | 70 | 162 | 9 | d9993f6077a30f6b |
| voucher_match | 376 | 361 | 108 | 253 | 15 | bc67c3015b0fb080 |

The full hashes and the label and difficulty mix per split are in `eval/v2/cases/manifest.json`.

**is_transfer context.** Each case carries one of three companies' complete account lists. Company A is the sandbox chart (Checking, Savings, Mastercard, Visa) with banks and issuers named. Companies B and C use other banks and cards, so the same description is a transfer for one company and not for another. The question states the rule: a transfer or payment to an account or card that isn't on the list is not a transfer. The label is computed from that rule (`transfer_label` in `cases_v2.py`).

## Split

- **Dev (about 30%)** is for choosing thresholds and escalation bands only. **Test (about 70%)** is for every reported number.
- Assignment is by whole group, so near-duplicates never sit on both sides. A group is a past payee (same_payee), a voucher's party (voucher_match), a description across company profiles (is_transfer), or a single case (the account choice).
- The groups are shuffled with seed `20261125:<judgment>`, then filled into dev up to 30% of scored cases. The split is stored in each case's `split` field.
- Debatable cases belong to neither side. They're reported separately on all runs, as in v1.

## Models and settings

The same as v1 (`eval/run.py`, `MODELS`). The only change is the v2 is_transfer question (`QUESTIONS_V2`).

| Model | ID | Settings |
|---|---|---|
| Jev | `jev-1.14.0` | TypeSafe System One: Noul for yes/no; a Choice asked forward and reversed and averaged; voucher_match also as a 3-level Score |
| Haiku 5.5 | `claude-haiku-5-5` | `thinking: disabled`, `effort: low`, structured JSON output, default sampling |
| Sonnet 5.5 | `claude-sonnet-5-5` | `thinking: between_tools` (no tools, so no thinking), `effort: low` |
| Opus 5.5 | `claude-opus-5-5` | adaptive thinking (it can't be turned off), `effort: low` |

Every case runs **3 times** per model. Calls that error are retried on rerun, as in v1.

## The bar (unchanged from v1)

A row meets the bar only if every test passes on the **test** set's point estimates:

- **Yes/no judgments:** accuracy of at least 95%, precision on "yes" of at least 95%, and all 3 runs agree on at least 95% of cases.
- **Account choice:** top-1 accuracy of at least 90%, and consistency of at least 95%.

I'm keeping v1's bar so that v1 and v2 answer the same question. v2 adds a stricter reading beside it: **clears with confidence**, meaning the Wilson 95% lower bound of each test in the bar also clears it.

## Metrics

All on test, debatable cases excluded, all runs pooled:

- accuracy, precision and recall on "yes", Brier score and consistency (as v1);
- cost per 1,000 calls at list price, and p50 / p95 latency;
- accuracy by difficulty (easy and hard), as a secondary table.

## Uncertainty

- **The unit is the case, not the call.** The 3 runs of a case are not independent draws, and most models give the same answer every time. Every interval therefore treats the number of cases as the sample size.
- **Proportions** (accuracy, precision, recall, consistency) get **Wilson 95% intervals**. The pooled proportion is used, with n equal to the number of cases (for precision and recall, the calls in the denominator divided by 3).
- **Brier, and every difference between two models**, get a **paired bootstrap over cases**: 10,000 resamples, seed `20261125`. A resample draws test cases with replacement and keeps all of a case's runs for every model.
- **A difference is significant** when its 95% percentile interval excludes 0. There are 6 model pairs per judgment and 24 comparisons in all, so about one false alarm is expected at this level. The report therefore also marks which differences survive a Holm correction within each judgment, using bootstrap p-values.

## Thresholds chosen on dev

- **The fixed band.** The cascade table reports v1's band (0.3 <= P(yes) <= 0.7; top probability below 0.6 for the account) on test, untuned.
- **The tuned band.** For each cascade (cheap model, then strong model), the band is chosen on dev from a grid:
  - Yes/no: the lower edge runs from 0.05 to 0.50 and the upper edge from 0.50 to 0.95, in steps of 0.05.
  - Account: thresholds from 0.30 to 0.95.
  - The rule: the highest dev accuracy among bands that send at most 30% of dev calls on, with ties going to the band that sends fewer.
  - That band is then reported on test.
- **The 95%-precision threshold** (Calibration section) is chosen on dev by v1's rule (the most recall at a dev precision of at least 95%) and reported on test.

## Label review

- `eval/v2/label_review.md` lists every case, in any split, where at least 3 of the 4 models' majority answers (over 3 runs) disagree with the label. For the account choice, it also shows whether those models agree with each other.
- Labels are **not** changed because models disagree. The report scores the labels as built, and counts and links the cases awaiting Nathan's review.

## Budget

- **$30 total across both providers.** The dry-run quote is $29.99 as an upper bound (no cache discount, a generous guess at output tokens). Scaled from v1's measured cost per call, it's about $16.
- Every model run carries a `--max-usd` cap: Opus $14, Sonnet $8, Haiku $1, Jev $0.50, so at most $23.50.
- A model that hits its cap stops, and the report says which cases it didn't reach.

## Order of work

1. Write this file.
2. Smoke test: the first 2 cases per judgment, 1 run, every model. This checks that the v2 requests work. Its calls stay in the log, because they're the same requests the full run makes. Its answers aren't looked at for anything but errors.
3. The full run.
4. `python eval/report.py --version v2`.
5. Write the findings text by hand from the tables, then regenerate the report.

## Amendments

None yet.
