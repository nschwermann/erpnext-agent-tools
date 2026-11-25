"""Bring bank statement lines into ERPNext as Bank Transactions, the queue agents work from.

CSV columns: Date (YYYY-MM-DD), Description, Amount (negative = money out), and optionally
Reference. Each line gets a stable transaction_id, so importing the same file twice adds nothing.
This runs as a person (EAT_ERP_USER or an admin key), not as the agent.
"""

from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path

from .erp.client import ERPClient

BANK = "Imported Bank"


def bank_account_for(erp: ERPClient, ledger_account: str) -> str:
    """The Bank Account record for a ledger account, created if missing."""
    existing = erp.exists("Bank Account", {"account": ledger_account})
    if existing:
        return existing
    acc = erp.get_doc("Account", ledger_account)
    if not erp.exists("Bank", {"name": BANK}):
        erp.insert({"doctype": "Bank", "bank_name": BANK})
    return erp.insert({"doctype": "Bank Account", "account_name": acc["account_name"], "bank": BANK,
                       "account": ledger_account, "is_company_account": 1, "company": acc["company"],
                       "is_credit_card": 1 if "card" in acc["account_name"].lower() else 0})["name"]


def read_lines(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        rows = [{k.strip().lower(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
    seen = Counter()
    lines = []
    for r in rows:
        amount = round(float(r["amount"].replace(",", "").replace("$", "")), 2)
        key = (r["date"], amount, r["description"])
        seen[key] += 1  # two identical lines on one day are two transactions
        lines.append({"date": r["date"], "description": r["description"], "amount": amount,
                      "reference": r.get("reference") or "", "occurrence": seen[key]})
    return lines


def import_csv(erp: ERPClient, path: Path, ledger_account: str) -> dict:
    bank_account = bank_account_for(erp, ledger_account)
    stats = {"added": 0, "skipped": 0, "bank_account": bank_account}
    for line in read_lines(path):
        raw = f"{ledger_account}|{line['date']}|{line['amount']:.2f}|{line['description']}|{line['occurrence']}"
        txn_id = "eat-" + hashlib.sha1(raw.encode()).hexdigest()[:16]
        if erp.exists("Bank Transaction", {"transaction_id": txn_id}):
            stats["skipped"] += 1
            continue
        side = "deposit" if line["amount"] > 0 else "withdrawal"
        erp.insert({"doctype": "Bank Transaction", "docstatus": 1, "date": line["date"], "bank_account": bank_account,
                    side: abs(line["amount"]), "description": line["description"],
                    "reference_number": line["reference"] or None, "transaction_id": txn_id})
        stats["added"] += 1
    return stats
