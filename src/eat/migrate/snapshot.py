"""Read a QBO snapshot written by eat.qbo.extract."""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

from ..qbo.extract import data_dir


class Snapshot:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.manifest = json.loads((self.path / "manifest.json").read_text())

    @classmethod
    def latest(cls, realm_id: str | None = None) -> "Snapshot":
        root = data_dir() / "snapshots"
        realms = [root / realm_id] if realm_id else sorted(p for p in root.iterdir() if p.is_dir())
        candidates = sorted(s for r in realms for s in r.iterdir() if (s / "manifest.json").exists())
        if not candidates:
            raise FileNotFoundError(f"No snapshots under {root}; run `eat migrate extract` first")
        return cls(candidates[-1])

    @property
    def realm_id(self) -> str:
        return self.manifest["realm_id"]

    def rows(self, entity: str) -> list[dict]:
        p = self.path / f"{entity}.json"
        return json.loads(p.read_text()) if p.exists() else []

    def by_id(self, entity: str) -> dict[str, dict]:
        return {r["Id"]: r for r in self.rows(entity)}

    def report(self, name: str) -> dict:
        return json.loads((self.path / "reports" / f"{name}.json").read_text())

    @cached_property
    def preferences(self) -> dict:
        return json.loads((self.path / "Preferences.json").read_text())

    @cached_property
    def accounts(self) -> dict[str, dict]:
        return self.by_id("Account")

    @cached_property
    def gl(self) -> dict[tuple[str, str], list[dict]]:
        """Postings per transaction from the JournalReports: {(type label, Id): [line, ...]}.

        Each line: {"account": QBO account Id, "debit": float, "credit": float, "memo": str, "name": str}.
        Type labels are QBO's report labels ("Invoice", "Expense", "Bill Payment (Check)", ...).
        """
        out: dict[tuple[str, str], list[dict]] = {}
        for p in sorted((self.path / "reports").glob("JournalReport_*.json")):
            rep = json.loads(p.read_text())
            cols = [c.get("ColTitle") for c in rep["Columns"]["Column"]]
            current = None
            for row in rep.get("Rows", {}).get("Row", []):
                cd = row.get("ColData")
                if not cd:
                    continue
                v = dict(zip(cols, cd))
                txn = v.get("txn_type") or v.get("Transaction Type") or {}
                if txn.get("value"):
                    current = (txn["value"], txn.get("id", ""))
                elif not txn.get("id"):
                    continue
                acct = v.get("account_name") or v.get("Account") or {}
                if not acct.get("id") or current is None:
                    continue
                num = lambda c: float((c or {}).get("value") or 0)
                out.setdefault(current, []).append({
                    "account": acct["id"], "debit": num(v.get("debt_amt") or v.get("Debit")),
                    "credit": num(v.get("credit_amt") or v.get("Credit")),
                    "memo": (v.get("memo") or v.get("Memo/Description") or {}).get("value", ""),
                    "name": (v.get("name") or v.get("Name") or {}).get("value", "")})
        return out
