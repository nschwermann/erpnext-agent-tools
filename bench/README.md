# Agent-loop benchmark

What it costs, and how well it works, to have Claude work the bank queue through `eat mcp` after the rules engine has run. The method is in [`PREREGISTRATION.md`](PREREGISTRATION.md); the results are in [`results/report.md`](results/report.md).

## Files

| File | What |
|---|---|
| `catalog.py` | The synthetic business: repeat payees with their accounts and amounts, new payees, word-collision traps, the sandbox customers and suppliers it deals with |
| `generate.py` | Writes `data/history.json` (11 months of past postings) and, per volume and set, the month's statements, the setup documents and `truth.jsonl` (the answer for every line). Deterministic |
| `site.sh` | The benchmark's own site, `loadtest.localhost`, on its own nginx (port 8082) and `$EAT_DATA_DIR` (`~/.local/share/eat-loadtest`). Never the bench default |
| `seed_history.py` | Posts the history, marks everything through 2026-11-30 cleared, rebuilds the payee index |
| `trial.py` | One trial: restore, setup, import, rules engine, agent, score |
| `score.py` | Scores proposals against the truth |
| `variant_mcp.py` | `eat mcp` with one change for a before-and-after measurement: `limit` (run_rules asks for 5,000 lines, not 500) or `compact` (no indentation, no null fields, two redundant account fields dropped) |
| `run_all.sh` | The whole plan; skips trials already run |
| `report.py` | Aggregates `results/raw/` |
| `rescore.py` | Re-scores every raw run with the current `score.py`, as preregistered and as amended (`results/rescore.json`) |
| `prompts/` | The agent's runbook by version: `v1` is the preregistered one and `trial.py`'s default; `v2` reviews the engine's work with `review_queue` and `flag_proposal` |
| `AMENDMENTS.md` | Changes to the truth, scoring and prompt after the pre-registration, each dated, with why |
| `queue_load.py` | The bank queue's engine-only load test (no model, no spend): restore, migrate, load N lines of four-year history, sweep, check that no line is in no state. Writes `results/queue_load/<N>.json` |

## Reproduce

Needs the Docker stack up (`docker compose -f docker/compose.yml up -d`), a QBO sandbox snapshot in `~/.local/share/eat/snapshots` (see the main README), and an Anthropic API key.

```sh
bench/site.sh                       # once: create loadtest.localhost, migrate the snapshot, provision the agent, back up
python3 bench/generate.py           # statements, setup and truth for 300 and 1,000 lines, sets 1 to 3
bench/site.sh seed                  # once: post the history and back up the seeded state every trial starts from

export ANTHROPIC_API_KEY=...        # or EAT_BENCH_ANTHROPIC_OP=<1Password secret reference>, read with `op read` per run
uv run python bench/trial.py --volume 300 --set 1 --rules-only               # no model, no spend
uv run python bench/trial.py --volume 300 --set 1 --model claude-haiku-5-5   # one trial, with the v1 prompt
uv run python bench/trial.py --volume 300 --set 1 --model claude-sonnet-5-5 --prompt v2 --tag v2   # the current runbook
bench/run_all.sh                    # the baseline plan; then `limit`, `compact` and `effort` for the variants
python3 bench/report.py             # the numbers behind results/report.md

uv run python bench/queue_load.py --lines 50000          # the bank queue at scale, engine only; then bench/site.sh restore
uv run python bench/queue_load.py --lines 50000 --live   # the same, with the import hook queuing the background sweep

bench/site.sh stop                  # remove the nginx container; the site and both backups stay
```

The agent runs as `claude -p --bare` with only the `eat` MCP tools. `--bare` means the API key is the only credential it uses, and no CLAUDE.md, plugin, hook or memory is loaded. Each run is capped with `--max-budget-usd 15`.

`bench/site.sh restore`, which every trial runs first, restores the seeded backup and then migrates the site, because the backups predate the bank queue's fields. It leaves the background queue off, so the rules engine runs once, when `trial.py` calls it. `EAT_LOADTEST_QUEUE=1 bench/site.sh restore` turns the queue on instead. `score.py` reads the proposals by bank line either way.

**How runs before the bank-queue fix were scored.** At the time, from the rules engine's run response (what it filed and left). `score.py` now reads the proposals by bank line. `rescore.py` shows that gives the same numbers for those runs. Amendment A1 changes how unrecorded customer receipts are labelled; see `AMENDMENTS.md`.

Raw results are in `results/raw/v<volume>/<model>[-<variant>]/set<k>-r<n>.json.gz`, with the agent's full event stream next to each as `.stream.jsonl.gz`. Home-directory paths are scrubbed from both, and no key is ever written.

## Footage for the demo video

`bench/footage/`, made after the benchmark and not counted in it:

- `trial-sonnet-300.cast.json` is one full trial (Sonnet 5.5, 300 lines, set 1) recorded with `demo/video/record.py` from `trial_demo.py`: the reset, the setup and import, the rules engine with its tier mix, the agent's tool calls, and a scorecard of tokens, cost and accuracy. Its raw run is `trial-sonnet-300.json.gz`.
- `shots/` holds Desk screenshots at 1400x763 from `shoot.py`, which drives a headless Chromium against `loadtest.localhost:8082`: the proposal report, the tier mix, the Hold rows with their evidence, and the Agent Action Log.
- `summary.csv` and `summary.json` hold cost per month and accuracy per model, volume and variant, from `summary_table.py`.
