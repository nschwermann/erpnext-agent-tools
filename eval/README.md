# Judgment eval

Compares TypeSafe Jev with Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 on the four small judgments the bank-feed engine hands to a model:

| Judgment | Question |
|---|---|
| `same_payee` | Is this bank description the same business as this past payee? (the veto for word collisions) |
| `account_for_new_payee` | Which account fits a payee with no history, or none? |
| `is_transfer` | Is this line a transfer between the company's own accounts, or a credit card payment? |
| `voucher_match` | Does this recorded voucher's party and remark describe this bank line? |

The results are in [`results/report.md`](results/report.md).

## Files

- `build_cases.py` writes `cases/*.jsonl`. Every label is set by hand, by construction, and none comes from a model. Cases marked `debatable` are scored separately.
- `cases/chart.json` is the sandbox company's chart, read with GET from the local ERPNext. `cases/account_options.json` is the account list the models choose from.
- `run.py` asks each model every case 3 times and logs each call (answer, probability, tokens, cost, latency) to `results/raw/<model>.jsonl`. It resumes where it stopped.
- `report.py` scores the logs and writes `results/report.md`. The written conclusions come from `findings.py`; update that text after a new run.

## Run

```sh
python eval/build_cases.py
export TYPESAFE_API_KEY=...     # e.g. "$(op read 'op://<vault>/<item>/<field>')"
export ANTHROPIC_API_KEY=...
uv run --no-project --with anthropic --with typesafe-sdk python eval/run.py --dry-run    # token count and cost estimate
uv run --no-project --with anthropic --with typesafe-sdk python eval/run.py --runs 3
python eval/report.py
```

Keys stay in the environment and are never written to a file. A full run (229 cases, 3 runs, 4 models) cost about $2 at list prices.
