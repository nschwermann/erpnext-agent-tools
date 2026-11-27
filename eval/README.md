# Judgment eval

Compares TypeSafe Jev with Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 on the four small judgments the bank-feed engine hands to a model:

| Judgment | Question |
|---|---|
| `same_payee` | Is this bank description the same business as this past payee? (the veto for word collisions) |
| `account_for_new_payee` | Which account fits a payee with no history, or none? |
| `is_transfer` | Is this line a transfer between the company's own accounts, or a payment to one of its cards? |
| `voucher_match` | Does this recorded voucher's party and remark describe this bank line? |

There are two versions. **v2 supersedes v1**, and v1 is kept unchanged so its numbers can be checked.

| | v1 | v2 |
|---|---|---|
| Report | [`results/report.md`](results/report.md) | [`v2/report.md`](v2/report.md) |
| Cases | `cases/`: 229 cases, about 50 scored per judgment | `v2/cases/`: 1,196 cases, 207 to 361 scored per judgment |
| Method | Thresholds chosen on the reported data; no intervals | Fixed in [`v2/PREREGISTRATION.md`](v2/PREREGISTRATION.md) before the run (later changes in [`v2/AMENDMENTS.md`](v2/AMENDMENTS.md)): a dev/test split, Wilson and bootstrap intervals, paired significance tests |
| Labels | Set by construction by the case author, a Claude subagent; not reviewed by a person | The same, with the flagged cases and a random audit sample adjudicated in [`v2/label_review.md`](v2/label_review.md) by a Claude agent, not a person |

## Files

| File | What it does |
|---|---|
| `build_cases.py` | Writes the cases: `cases/*.jsonl` for v1, or `v2/cases/*.jsonl` with `--version v2`. Every label was set by construction by the case author, a Claude subagent, when the case was written, before any scored model saw it. No label comes from a scored model's answer. v2's flagged cases and a random audit sample were adjudicated in `v2/label_review.md` by a Claude agent, not a person. Cases marked `debatable` are scored separately. |
| `cases_v2.py` | The v2 case spec: parties, the wrappers banks print around them, the look-alikes, the three companies' account lists and the is_transfer rule, the account lines, and the debatable cases. |
| `run.py` | Asks each model every case 3 times and logs each call (answer, probability, tokens, cost, latency) to `results/raw/<model>.jsonl` (v1) or `v2/raw/<model>.jsonl` (v2). It resumes where it stopped. `--dry-run` quotes the cost; `--max-usd` caps a model's spend. |
| `report.py` | Scores the logs. v1 writes `results/report.md`; with `--version v2` it runs `report_v2.py`, which reuses v1's scoring and adds the split, intervals, significance and label review. |
| `findings.py` | The hand-written conclusions each report embeds (`FINDINGS` for v1, `FINDINGS_V2` for v2). Update them after a new run. |
| `reconcile.py` | Recounts the input tokens of a sample of logged Claude calls with the free `count_tokens` endpoint, as an independent check on cost. |
| `ask.py` | Asks every model a few named v1 cases once and prints the answers. It logs nothing, so `results/` is untouched; `demo/eval-demo.sh` uses it for the video. |

`cases/chart.json` is the sandbox company's chart, read with GET from the local ERPNext. `account_options.json` is the account list the models choose from; v1 and v2 use the same one.

## How the v2 cases are built

Read this before trusting a v2 number.

**Sources.**

- The Intuit QBO sandbox company: its 26 vendors, 29 customers and chart (Checking, Savings, Mastercard, Visa).
- About 20 invented local businesses for a San Mateo County landscaper.
- About 10 national chains as merchants (Home Depot, Shell, Amazon).

No real company's books are used.

**Labels by construction.** The case author (a Claude subagent) set each label when it wrote the case, by the rules below. `v2/label_review.md` lists the cases most worth checking, plus a random audit sample, each decided by a Claude agent on one stated rule (the true label of a synthetic case is only what its author intended, so a person's review would add little). The real check is labels from real books.

- **same_payee and voucher_match.** Each party has hand-written variants that *are* that party, the way a bank prints it: `HICKS HDWE #2`, `PGANDE`, `PAYPAL *COMPUTERSBYJ`. It also has look-alikes that are a *different* business: `HICKS PLUMBING & HEATING`, `ACE HARDWARE SAN MATEO`. A seeded wrapper adds what banks and processors add: `SQ *`, `TST*`, `IN *`, `PAYPAL *`, `POS DEBIT`, `CHECKCARD ####`, Wells Fargo's `PURCHASE AUTHORIZED ON`, BofA's `DES: ID: INDN:` ACH detail, store numbers and cities. A wrapper never names a different business, so it never changes the label. voucher_match pairs each line with a voucher in the forms the migrator writes (`QBO Cash 132 Chin's Gas and Oil`, `QBO Check`, `QBO SalesReceipt`, `QBO Deposit`, `QBO CreditCard 139: Monthly Payment`, and ERPNext's `Paid to ... / Transaction reference no`). Every voucher is in the line's own direction, because ERPNext never offers the other.
- **is_transfer.** Each description says what is on the other side: savings, a card issuer, a card network, PayPal, Schwab, a loan, a vendor. Each case carries one of three companies' complete account lists:
  - **A** is the sandbox chart, with Wells Fargo checking and savings, a Capital One Mastercard and a Chase Visa.
  - **B** is Chase banking with Citi, U.S. Bank and Amex cards, plus PayPal.
  - **C** is Bank of America with a Schwab money market and a Discover card.

  The label is computed by one rule, which the question also states: yes only when the other side is on the list (`transfer_label` in `cases_v2.py`). So `AMEX EPAYMENT` is yes for B and no for A and C.
- **account_for_new_payee.** Each line is written with the one account it belongs to in this chart. Lines with two defensible accounts are in the debatable set, with their alternatives.

**Difficulty**, tagged on every case by a fixed definition:

| Judgment | Easy | Hard |
|---|---|---|
| same_payee, voucher_match ("yes") | The payee's distinctive name appears whole and in order | Abbreviated, truncated, squashed, an acronym or reordered |
| same_payee, voucher_match ("no") | Shares no distinctive word with the payee | Shares a distinctive word, or is in the same trade and shares any word |
| is_transfer | Plain wording | Unusual wording, or a card or account payment whose other side isn't on the company's list |
| account_for_new_payee | The line says what kind of business it is, or names a brand known for one thing | It doesn't, or it carries misleading words (`SAN CARLOS TRANSFER STATION`, `HARBOR FREIGHT`) |

The mix per split is in `v2/cases/manifest.json`. Hard cases are the majority (about 60%) on purpose: the engine only asks a model when its rules can't decide. same_payee is asked after a partial word match, so almost every "no" shares a word with the payee.

**Split.** About 30% of cases are dev, for choosing thresholds and bands. The other 70% are test, for every reported number. Cases are assigned in whole groups (a payee and its variants, or one description across three companies), shuffled with seed `20261125`, before any model ran. Each case's `split` field records it.

## Run

Keys stay in the environment and are never written to a file.

```sh
export TYPESAFE_API_KEY=...     # e.g. "$(op read 'op://<vault>/<item>/<field>')"
export ANTHROPIC_API_KEY=...
UV="uv run --no-project --with anthropic --with typesafe-sdk"
```

**v1** (229 cases, 3 runs, 4 models, about $2 at list prices):

```sh
python eval/build_cases.py
$UV python eval/run.py --dry-run
$UV python eval/run.py --runs 3
python eval/report.py
```

**v2** (1,196 cases, 3 runs, 4 models, $12.80 at list prices):

```sh
python eval/build_cases.py --version v2          # rebuilds identical files: check the hashes in v2/cases/manifest.json
$UV python eval/run.py --version v2 --dry-run    # upper-bound quote, and a quote scaled from v1's measured costs
$UV python eval/run.py --version v2 --models opus --runs 3 --max-usd 14    # one model per process runs them in parallel
$UV python eval/reconcile.py --version v2        # optional: recount input tokens with count_tokens
python eval/report.py --version v2               # writes v2/report.md and v2/label_review.md
```

`report.py --version v2` takes about 10 seconds; the bootstrap is 10,000 resamples per judgment. After a new run, rewrite `FINDINGS_V2` in `findings.py` from the tables, then rerun the report.
