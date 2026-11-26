#!/usr/bin/env bash
# The benchmark plan in bench/PREREGISTRATION.md. Resumable: a trial whose result file exists is skipped.
# Needs ANTHROPIC_API_KEY, or EAT_BENCH_ANTHROPIC_OP set to the 1Password secret reference of the key.
#   bench/run_all.sh            # the baseline: 300 lines x 3 sets x 2 runs, 1,000 lines x 3 sets, 3 models
#   bench/run_all.sh limit      # 1,000 lines with run_rules asking for 5,000 lines (bench/variant_mcp.py)
#   bench/run_all.sh compact    # 300 lines with smaller tool results, Sonnet and Opus
#   bench/run_all.sh effort     # Opus 5.5 at --effort low, 300 lines
set -euo pipefail
cd "$(dirname "$0")/.."
MODELS=(claude-haiku-5-5 claude-sonnet-5-5 claude-opus-5-5)
trial() {  # volume set repeat model [extra args...]
  local v=$1 k=$2 n=$3 m=$4; shift 4
  local tag=""; [[ "${*:-}" == *"--tag "* ]] && tag="-$(sed -E 's/.*--tag ([^ ]+).*/\1/' <<< "$*")"
  local f="bench/results/raw/v$v/$m$tag/set$k-r$n.json.gz"
  [ -f "$f" ] && { echo "skip $f"; return; }
  uv run python bench/trial.py --volume "$v" --set "$k" --repeat "$n" --model "$m" "$@"
}
case "${1:-baseline}" in
  baseline)
    for n in 1 2; do for k in 1 2 3; do for m in "${MODELS[@]}"; do trial 300 $k $n $m; done; done; done
    for k in 1 2 3; do for m in "${MODELS[@]}"; do trial 1000 $k 1 $m; done; done ;;
  limit)
    for k in 1 2 3; do for m in "${MODELS[@]}"; do trial 1000 $k 1 $m --variant limit --tag limit; done; done ;;
  compact)
    for k in 1 2 3; do for m in claude-sonnet-5-5 claude-opus-5-5; do trial 300 $k 1 $m --variant compact --tag compact; done; done ;;
  effort)
    for k in 1 2 3; do trial 300 $k 1 claude-opus-5-5 --effort low --tag effort-low; done ;;
esac
python3 bench/report.py | tail -20
