"""Give the benchmark site a year of bank history, then mark the books reconciled through November.

The Intuit sandbox company has about 80 purchases in three years, too few for a 300-line month to
be "mostly repeat payees". This posts bench/data/history.json (11 months of the catalog's repeat
payees, January to November 2026; 2025 is closed) as journal entries with one bank line each, which is
what the payee index learns from. Then it sets a clearance date on every payment and journal
entry up to 2026-11-30, as if each earlier statement had been reconciled, so that only what the
month's setup records is open for matching. Finally it rebuilds the payee index.

Run once, by bench/site.sh seed, as Administrator on loadtest.localhost only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from catalog import COMPANY, COST_CENTER, REPEAT  # noqa: E402

from eat.erp.client import ERPClient  # noqa: E402

SITE = "loadtest.localhost"
REPO = Path(__file__).parent.parent
CLEARED_THROUGH = "2026-11-30"


def check_accounts(erp: ERPClient) -> None:
    wanted = {acc for p in REPEAT for acc in p.accounts} | {p.statement for p in REPEAT}
    found = {r["name"] for r in erp.get_list("Account", filters=[["name", "in", sorted(wanted)], ["is_group", "=", 0]],
                                             fields=["name"], limit=1000)}
    missing = wanted - found
    if missing:
        raise SystemExit(f"Catalog accounts missing from the site: {sorted(missing)}")


def journal(h: dict) -> dict:
    bank_side, other_side = ("debit", "credit") if h["deposit"] else ("credit", "debit")
    return {"doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": COMPANY, "posting_date": h["date"],
            "user_remark": f"{h['payee']} (bench history)", "docstatus": 1,
            "accounts": [{"account": h["bank"], f"{bank_side}_in_account_currency": h["amount"],
                          f"{other_side}_in_account_currency": 0, "user_remark": h["payee"], "cost_center": COST_CENTER},
                         {"account": h["account"], f"{other_side}_in_account_currency": h["amount"],
                          f"{bank_side}_in_account_currency": 0, "cost_center": COST_CENTER}]}


def bench(*args: str, stdin: str | None = None) -> str:
    cmd = ["docker", "compose", "-f", str(REPO / "docker/compose.yml"), "exec", "-T", "backend", "bench", "--site", SITE, *args]
    return subprocess.run(cmd, input=stdin, text=True, capture_output=True, check=True).stdout


def main() -> None:
    if not os.environ.get("EAT_ERP_URL", "").endswith(":8082"):
        raise SystemExit("Set EAT_ERP_URL to the loadtest site (http://127.0.0.1:8082); this writes history into it")
    erp = ERPClient()
    check_accounts(erp)
    if erp.exists("Journal Entry", {"user_remark": ["like", "%(bench history)"]}):
        raise SystemExit("History is already posted on this site")
    rows = json.loads((Path(__file__).parent / "data/history.json").read_text())
    done = 0

    def post(h):
        erp.insert(journal(h))

    with ThreadPoolExecutor(6) as pool:
        for _ in pool.map(post, rows):
            done += 1
            if done % 250 == 0:
                print(f"  {done}/{len(rows)} posted", flush=True)
    print(f"Posted {done} history entries")
    sql = ("SET SQL_SAFE_UPDATES = 0;\n"
           f"UPDATE `tabJournal Entry` SET clearance_date = posting_date WHERE docstatus = 1 AND clearance_date IS NULL "
           f"AND posting_date <= '{CLEARED_THROUGH}';\n"
           f"UPDATE `tabPayment Entry` SET clearance_date = posting_date WHERE docstatus = 1 AND clearance_date IS NULL "
           f"AND posting_date <= '{CLEARED_THROUGH}';\n")
    bench("mariadb", stdin=sql)
    print(f"Cleared every payment and journal entry through {CLEARED_THROUGH}")
    print("Payee index:", bench("execute", "agent_tools.payees.rebuild").strip())


if __name__ == "__main__":
    main()
