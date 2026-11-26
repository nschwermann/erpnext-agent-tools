#!/usr/bin/env bash
# The judgment eval, as the video shows it: the cases, the dry run's cost quote, then a few real calls.
# Needs TYPESAFE_API_KEY and ANTHROPIC_API_KEY in the environment (see eval/README.md). The real calls go
# through eval/ask.py, which logs nothing, so eval/results/ is untouched. Costs about a cent.
# Pauses between steps; NO_PAUSE=1 runs straight through.
set -euo pipefail
cd "$(dirname "$0")/.."
UV="uv run --quiet --no-project --with anthropic --with typesafe-sdk python"

step() { printf '\n\033[1;36m== %s\033[0m\n' "$1"; [ -n "${NO_PAUSE:-}" ] || read -rp "   (enter to run) " _; }

step "1. The cases: synthetic, from the QBO sandbox company, each labeled when it was written"
python3 - <<'PY'
import json
total = 0
for j in ["same_payee", "account_for_new_payee", "is_transfer", "voucher_match"]:
    rows = [json.loads(l) for l in open(f"eval/cases/{j}.jsonl") if l.strip()]
    total += len(rows)
    print(f"  {j:22s} {len(rows):3d} cases  ({sum(r['debatable'] for r in rows)} debatable, scored separately)")
print(f"  {'total':22s} {total:3d}")
PY

step "2. Dry run: what the full eval would cost, before any call (4 models x 3 runs)"
$UV eval/run.py --dry-run

step "3. A few real calls: every model, once, on three cases"
$UV eval/ask.py
