#!/usr/bin/env bash
# Live demo: QuickBooks Online sandbox -> ERPNext v16, verified to the cent.
# Pauses between steps; NO_PAUSE=1 runs straight through. Resets the local demo site.
set -euo pipefail
cd "$(dirname "$0")/.."
export EAT_ERP_USER=${EAT_ERP_USER:-Administrator} EAT_ERP_PASSWORD=${EAT_ERP_PASSWORD:-admin}

step() { printf '\n\033[1;36m== %s\033[0m\n' "$1"; [ -n "${NO_PAUSE:-}" ] || read -rp "   (enter to run) " _; }
run_dir() { uv run python -c "from eat.migrate.snapshot import Snapshot; from eat.migrate.plan import run_dir; print(run_dir(Snapshot.latest()))"; }

step "0. Start from an empty ERPNext site"
docker/reset-site.sh

step "1. Snapshot QuickBooks: every record, monthly trial balances, the journal (read-only)"
uv run eat qbo check
uv run eat migrate extract

step "2. Plan: the dry run. Nothing is written yet"
uv run eat migrate plan
RUN=$(run_dir)
sed -n '/^| Operation/,/^Unmapped/p' "$RUN/plan.md"
echo; echo "Flagged for a person to review (unmapped.csv):"
column -s, -t < "$RUN/unmapped.csv" | sed 's/^/  /'

step "3. Apply the reviewed plan to ERPNext"
time uv run eat migrate apply

step "4. Verify against QuickBooks' own trial balances, every month-end"
uv run eat migrate verify || true
sed -n '/^| As of/,/^$/p' "$RUN/verify.md" | head -12
echo "  ..."
grep -c "0.00 everywhere" "$RUN/verify.md" | xargs printf "  %s month-ends at 0.00 difference\n"
sed -n '/Customer and vendor/,$p' "$RUN/verify.md"

step "5. Run it again: idempotent, nothing is created twice"
uv run eat migrate apply

cat <<'LINKS'

Open in ERPNext (Administrator / admin):
  Trial Balance       http://localhost:8080/desk/query-report/Trial%20Balance
  Chart of Accounts   http://localhost:8080/desk/account/view/tree
  Sales Invoices      http://localhost:8080/desk/sales-invoice
  Payment Entries     http://localhost:8080/desk/payment-entry
  Journal Entries     http://localhost:8080/desk/journal-entry
  Year-end closings   http://localhost:8080/desk/period-closing-voucher
LINKS
echo "Plan, unmapped list and verification report: $RUN"
