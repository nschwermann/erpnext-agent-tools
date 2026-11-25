#!/usr/bin/env bash
# Live demo: an agent works the bank queue in ERPNext, and a person approves.
# Run after demo/migrate-demo.sh. Pauses between steps; NO_PAUSE=1 runs straight through.
set -euo pipefail
cd "$(dirname "$0")/.."
export EAT_ERP_USER=${EAT_ERP_USER:-Administrator} EAT_ERP_PASSWORD=${EAT_ERP_PASSWORD:-admin}
URL=${EAT_ERP_URL:-http://localhost:8080}

step() { printf '\n\033[1;36m== %s\033[0m\n' "$1"; [ -n "${NO_PAUSE:-}" ] || read -rp "   (enter to run) " _; }

step "1. Create the agent's ERPNext user: read-only Auditor, plus Agent to file proposals"
uv run eat agent provision

step "2. Import two statements: checking and the Mastercard"
column -s, -t < demo/bank/checking-2026-11.csv | sed 's/^/  /'
uv run eat bank import demo/bank/checking-2026-11.csv --account "Checking - SCU3"
column -s, -t < demo/bank/mastercard-2026-11.csv | sed 's/^/  /'
uv run eat bank import demo/bank/mastercard-2026-11.csv --account "Mastercard - SCU3"

step "3. The agent's key can't write: a journal entry straight to the ledger"
AUTH=$(uv run python -c "import json; from eat.mcp.server import credentials_path as p; k=json.loads(p().read_text()); print(f\"token {k['api_key']}:{k['api_secret']}\")")
curl -s -o /dev/null -w "  POST /api/resource/Journal Entry  ->  HTTP %{http_code}\n" -H "Authorization: $AUTH" \
  -H "Content-Type: application/json" -d '{"voucher_type":"Journal Entry","posting_date":"2026-11-20","accounts":[]}' \
  "$URL/api/resource/Journal%20Entry"

step "4. The rules engine: no AI. Rules, transfers and card payments, matches, payee history; each one scored"
uv run eat agent rules

step "5. Claude Code works only what the rules left, with the eat MCP tools only"
claude -p "$(cat demo/agent/work-the-bank-queue.md)" --mcp-config demo/agent/mcp.json --strict-mcp-config \
  --tools "" --allowedTools "mcp__eat" --output-format stream-json --verbose | uv run python demo/agent/show.py

cat <<LINKS

Review and approve in ERPNext (Administrator / admin):
  Proposals          $URL/desk/agent-proposal
  Action log         $URL/desk/agent-action-log
  Bank transactions  $URL/desk/bank-transaction
LINKS
