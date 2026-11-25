"""Build the migration plan from a snapshot and write it out for review (the dry run)."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from ..qbo.extract import data_dir
from .mapping import masters
from .ops import Plan
from .snapshot import Snapshot


def build(snap: Snapshot, timezone: str = "America/Chicago", include_transactions: bool = True) -> Plan:
    plan = Plan()
    masters.plan_company(snap, plan, timezone)
    masters.plan_accounts(snap, plan)
    masters.plan_parties(snap, plan)
    masters.plan_items(snap, plan)
    if include_transactions:
        from .mapping import transactions
        transactions.plan_transactions(snap, plan)
        masters.plan_year_end(snap, plan)
    # Records QBO marks inactive are disabled last, after history has posted to them.
    plan.ops.sort(key=lambda op: op.kind == "disable")
    return plan


def run_dir(snap: Snapshot) -> Path:
    return data_dir() / "runs" / snap.realm_id / snap.path.name


def write(plan: Plan, snap: Snapshot) -> tuple[Path, str]:
    out = run_dir(snap)
    out.mkdir(parents=True, exist_ok=True)
    body = {"snapshot": str(snap.path), "company": plan.company, "abbr": plan.abbr,
            "ops": [op.to_dict() for op in plan.ops]}
    raw = json.dumps(body, indent=1, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    (out / "plan.json").write_text(raw)
    (out / "plan.sha256").write_text(digest + "\n")

    with open(out / "unmapped.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qbo_ref", "reason", "detail"])
        for u in plan.unmapped:
            w.writerow([u.qbo_ref, u.reason, u.detail])

    counts = Counter(f"{op.kind} {op.doctype}" for op in plan.ops)
    lines = [f"# Migration plan: {plan.company}", "",
             f"Snapshot `{snap.path.name}` (realm {snap.realm_id}). Plan hash `{digest[:12]}`.", "",
             "| Operation | Count |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(counts.items())]
    lines += ["", f"Unmapped or adjusted: {len(plan.unmapped)} (see unmapped.csv)", "", "## Operations", ""]
    lines += [f"{i + 1}. `{op.key}`: {op.summary}" for i, op in enumerate(plan.ops)]
    (out / "plan.md").write_text("\n".join(lines) + "\n")
    return out, digest
