"""Prove the migration: QBO's trial balance against ERPNext's, account by account,
at every month-end in the snapshot, plus customer and vendor balances."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from ..erp.client import ERPClient
from .snapshot import Snapshot

PL_ROOTS = {"Income", "Expense"}
TOLERANCE = 0.005


def qbo_trial_balance(rep: dict) -> dict[str, float]:
    """{QBO account Id: debit - credit} from a TrialBalance report."""
    out: dict[str, float] = {}

    def walk(rows):
        for row in rows.get("Row", []):
            if "Rows" in row:
                walk(row["Rows"])
            cd = row.get("ColData")
            if cd and cd[0].get("id"):
                d = float(cd[1].get("value") or 0)
                c = float(cd[2].get("value") or 0)
                out[cd[0]["id"]] = round(out.get(cd[0]["id"], 0) + d - c, 2)
    walk(rep.get("Rows", {}))
    return out


class Verifier:
    def __init__(self, erp: ERPClient, snap: Snapshot, run: Path):
        self.erp, self.snap, self.run = erp, snap, run
        from .plan import journal_path

        self.journal: dict[str, str] = json.loads(journal_path(run, getattr(erp, "url", None)).read_text())
        plan = json.loads((run / "plan.json").read_text())
        self.company = plan["company"]
        accts = erp.get_list("Account", filters={"company": self.company},
                             fields=["name", "root_type", "is_group", "qbo_ref"])
        self.root_type = {a["name"]: a["root_type"] for a in accts}
        # QBO account Id -> the ERPNext leaf its postings land on.
        self.erp_for_qbo = {a["qbo_ref"].split(":")[1]: a["name"] for a in accts
                            if (a.get("qbo_ref") or "").startswith("Account:")}
        self.fiscal_years = erp.get_list("Fiscal Year", fields=["year_start_date", "year_end_date"])

    def fy_start(self, d: date) -> date:
        for fy in self.fiscal_years:
            if date.fromisoformat(fy["year_start_date"]) <= d <= date.fromisoformat(fy["year_end_date"]):
                return date.fromisoformat(fy["year_start_date"])
        raise ValueError(f"no fiscal year covers {d}")

    def gl(self) -> list[dict]:
        if not hasattr(self, "_gl"):
            self._gl = self.erp.get_list("GL Entry", filters={"company": self.company, "is_cancelled": 0},
                                         fields=["account", "party_type", "party", "posting_date", "debit", "credit",
                                                 "voucher_type"])
        return self._gl

    def erp_balances(self, as_of: date) -> dict[str, float]:
        """{account: debit - credit}: balance-sheet accounts to date, P&L accounts year to date."""
        fy = self.fy_start(as_of)
        out: dict[str, float] = {}
        for g in self.gl():
            d = date.fromisoformat(g["posting_date"])
            if d > as_of or (self.root_type.get(g["account"]) in PL_ROOTS and d < fy):
                continue
            # QBO's trial balance shows the year's P&L until the year is over; a closing
            # entry only counts once its year has ended, as in QBO's Retained Earnings.
            if g["voucher_type"] == "Period Closing Voucher" and d >= fy:
                continue
            out[g["account"]] = round(out.get(g["account"], 0) + (g["debit"] or 0) - (g["credit"] or 0), 2)
        return out

    def compare(self, as_of: date, qbo: dict[str, float]) -> list[tuple[str, str, float, float]]:
        erp = self.erp_balances(as_of)
        diffs, seen = [], set()
        for qid, qv in qbo.items():
            name = self.erp_for_qbo.get(qid)
            label = self.snap.accounts.get(qid, {}).get("FullyQualifiedName", f"QBO account {qid}")
            if name is None:
                if abs(qv) > TOLERANCE:
                    diffs.append((label, "(not migrated)", qv, 0.0))
                continue
            seen.add(name)
            ev = erp.get(name, 0.0)
            if abs(ev - qv) > TOLERANCE:
                diffs.append((label, name, qv, ev))
        for name, ev in erp.items():
            if name not in seen and abs(ev) > TOLERANCE:
                diffs.append(("(ERPNext only)", name, 0.0, ev))
        return diffs

    def party_balances(self) -> list[tuple[str, float, float]]:
        out = []
        for doctype, entity, sign in (("Customer", "Customer", 1), ("Supplier", "Vendor", -1)):
            erp: dict[str, float] = {}
            for g in self.gl():
                if g["party_type"] == doctype:
                    erp[g["party"]] = round(erp.get(g["party"], 0) + ((g["debit"] or 0) - (g["credit"] or 0)) * sign, 2)
            names = {p["qbo_ref"]: p["name"] for p in self.erp.get_list(doctype, fields=["name", "qbo_ref"])}
            for q in self.snap.rows(entity):
                name = names.get(f"{entity}:{q['Id']}")
                qv = round(float(q.get("Balance") or 0), 2)
                ev = erp.get(name, 0.0)
                if abs(qv - ev) > TOLERANCE:
                    out.append((f"{doctype} {q['DisplayName']}", qv, ev))
        return out

    def verify(self) -> tuple[bool, Path]:
        lines = [f"# Verification: {self.company}", "", f"Snapshot `{self.snap.path.name}`.", "",
                 "## Trial balance by month-end", "", "| As of | Accounts compared | Differences |", "|---|---|---|"]
        detail, ok = [], True
        for name in sorted(k for k in self.snap.manifest["reports"] if k.startswith("TrialBalance_")):
            as_of = date.fromisoformat(name.split("_")[1])
            qbo = qbo_trial_balance(self.snap.report(name))
            diffs = self.compare(as_of, qbo)
            ok &= not diffs
            lines.append(f"| {as_of} | {len(qbo)} | {'0.00 everywhere' if not diffs else len(diffs)} |")
            for label, erp_name, qv, ev in diffs:
                detail.append(f"| {as_of} | {label} | {erp_name} | {qv:,.2f} | {ev:,.2f} | {ev - qv:,.2f} |")
        if detail:
            lines += ["", "### Differences", "", "| As of | QBO account | ERPNext account | QBO | ERPNext | Diff |",
                      "|---|---|---|---|---|---|", *detail]
        party = self.party_balances()
        ok &= not party
        lines += ["", "## Customer and vendor balances (snapshot date)", "",
                  "All match." if not party else "| Party | QBO | ERPNext |\n|---|---|---|"]
        lines += [f"| {p} | {q:,.2f} | {e:,.2f} |" for p, q, e in party]
        lines += ["", f"**Result: {'PASS' if ok else 'FAIL'}**"]
        out = self.run / "verify.md"
        out.write_text("\n".join(lines) + "\n")
        return ok, out
