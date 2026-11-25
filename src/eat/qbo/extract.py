"""Snapshot a QBO company to disk: every list and transaction entity, plus the
reports the migration is verified against.

Layout: $EAT_DATA_DIR/snapshots/<realm>/<timestamp>/
  <Entity>.json            all rows, as returned by the API
  reports/TrialBalance_<YYYY-MM-DD>.json   one per month-end
  reports/AgedReceivables.json, reports/AgedPayables.json
  manifest.json            counts, sha256 per file, errors, params
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from .client import QBOClient, QuickBooksAPIError

LIST_ENTITIES = ["Account", "Customer", "Vendor", "Employee", "Item", "Term", "TaxAgency",
                 "TaxCode", "TaxRate", "PaymentMethod"]
TXN_ENTITIES = ["Invoice", "Payment", "SalesReceipt", "CreditMemo", "RefundReceipt",
                "Bill", "BillPayment", "VendorCredit", "Purchase", "Deposit",
                "Transfer", "JournalEntry"]


def data_dir() -> Path:
    return Path(os.environ.get("EAT_DATA_DIR") or Path.home() / ".local/share/eat")


def month_ends(first: date, last: date) -> list[date]:
    out, y, m = [], first.year, first.month
    while True:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        end = nxt - timedelta(days=1)
        if end >= last:
            out.append(last)
            return out
        out.append(end)
        y, m = nxt.year, nxt.month


def _write(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, indent=1, sort_keys=True).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def extract(client: QBOClient, out_root: Optional[Path] = None, as_of: Optional[date] = None,
            log: Callable[[str], None] = print) -> Path:
    as_of = as_of or date.today()
    out = (out_root or data_dir() / "snapshots" / client.realm_id) / datetime.now().strftime("%Y%m%dT%H%M%S")
    manifest = {"realm_id": client.realm_id, "sandbox": client.creds.sandbox, "as_of": as_of.isoformat(),
                "started": datetime.now().isoformat(), "entities": {}, "reports": {}, "errors": {}}

    info = client.company_info()
    manifest["company"] = info.get("CompanyName")
    _write(out / "CompanyInfo.json", [info])
    prefs = client.preferences()
    _write(out / "Preferences.json", prefs)
    manifest["fiscal_year_start_month"] = (prefs.get("AccountingInfoPrefs") or {}).get("FirstMonthOfFiscalYear", "January")

    first_txn: Optional[date] = None
    for entity in LIST_ENTITIES + TXN_ENTITIES:
        try:
            # Inactive list records still carry history; QBO hides them unless asked.
            where = "Active IN (true, false)" if entity in LIST_ENTITIES and entity not in ("TaxRate", "TaxCode", "TaxAgency") else None
            rows = list(client.query_all(entity, where))
        except QuickBooksAPIError as e:
            manifest["errors"][entity] = str(e)
            log(f"  {entity}: error {e}")
            continue
        sha = _write(out / f"{entity}.json", rows)
        manifest["entities"][entity] = {"count": len(rows), "sha256": sha}
        log(f"  {entity}: {len(rows)}")
        if entity in TXN_ENTITIES:
            for r in rows:
                d = date.fromisoformat(r["TxnDate"])
                first_txn = d if first_txn is None or d < first_txn else first_txn

    if first_txn:
        manifest["first_txn_date"] = first_txn.isoformat()
        for end in month_ends(first_txn, as_of):
            # Inception-to-date TB as of each month-end; verify compares balance-sheet
            # accounts directly and income/expense accounts within the fiscal year.
            rep = client.report("TrialBalance", start_date=first_txn.isoformat(), end_date=end.isoformat(),
                                accounting_method="Accrual")
            name = f"TrialBalance_{end.isoformat()}"
            manifest["reports"][name] = _write(out / "reports" / f"{name}.json", rep)
        log(f"  TrialBalance: {len(manifest['reports'])} month-ends")
        # Every posting of every transaction, month by month: the ground truth the
        # mapper falls back on when an entity body is incomplete, and verify drills into.
        for end in month_ends(first_txn, as_of):
            start = end.replace(day=1) if end.replace(day=1) > first_txn else first_txn
            rep = client.report("JournalReport", start_date=start.isoformat(), end_date=end.isoformat())
            name = f"JournalReport_{end.strftime('%Y-%m')}"
            manifest["reports"][name] = _write(out / "reports" / f"{name}.json", rep)

    for name in ("AgedReceivables", "AgedPayables"):
        rep = client.report(name, report_date=as_of.isoformat())
        manifest["reports"][name] = _write(out / "reports" / f"{name}.json", rep)

    manifest["finished"] = datetime.now().isoformat()
    _write(out / "manifest.json", manifest)
    return out
