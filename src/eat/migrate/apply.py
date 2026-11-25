"""Apply a reviewed plan to ERPNext.

Idempotent and resumable: every created document is recorded in journal.json and
stamped with qbo_ref, and an op whose document already exists is skipped. Refuses
to run unless the plan file still matches the hash written at plan time.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable

from ..erp.client import ERPClient, ERPError


class PlanChanged(Exception):
    pass


class Applier:
    def __init__(self, erp: ERPClient, run: Path, log: Callable[[str], None] = print):
        self.erp, self.run, self.log = erp, run, log
        raw = (run / "plan.json").read_text()
        expected = (run / "plan.sha256").read_text().strip()
        if hashlib.sha256(raw.encode()).hexdigest() != expected:
            raise PlanChanged("plan.json no longer matches plan.sha256; re-run `eat migrate plan`")
        self.plan = json.loads(raw)
        self.company = self.plan["company"]
        self.journal_path = run / "journal.json"
        self.journal: dict[str, str] = json.loads(self.journal_path.read_text()) if self.journal_path.exists() else {}
        self._roots: dict[str, str] = {}
        self._defaults: dict[tuple, Any] = {}

    def _save(self) -> None:
        tmp = self.journal_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.journal, indent=1, sort_keys=True))
        tmp.replace(self.journal_path)

    # -- placeholders ---------------------------------------------------------

    def resolve(self, v: Any) -> Any:
        if isinstance(v, list):
            return [self.resolve(x) for x in v]
        if not isinstance(v, dict):
            return v
        if "$ref" in v:
            if v["$ref"] not in self.journal:
                raise ERPError(f"unresolved reference {v['$ref']}")
            return self.journal[v["$ref"]]
        if "$company" in v:
            return self.company
        if "$company_field" in v:
            if not hasattr(self, "_company_doc"):
                self._company_doc = self.erp.get_doc("Company", self.company)
            return self._company_doc[v["$company_field"]]
        if "$root" in v:
            rt = v["$root"]
            if rt not in self._roots:
                rows = self.erp.get_list("Account", filters={"company": self.company, "root_type": rt, "is_group": 1,
                                                             "parent_account": ["is", "not set"]}, limit=1)
                if not rows:
                    raise ERPError(f"no {rt} root account for {self.company}")
                self._roots[rt] = rows[0]["name"]
            return self._roots[rt]
        if "$default" in v:
            k = tuple(v["$default"])
            if k not in self._defaults:
                self._defaults[k] = self.erp.get_single_value(*k)
            return self._defaults[k]
        return {k: self.resolve(x) for k, x in v.items() if x is not None}

    # -- ops ------------------------------------------------------------------

    def _existing(self, op: dict) -> str | None:
        if op.get("qbo_ref"):
            hit = self.erp.exists(op["doctype"], {"qbo_ref": op["qbo_ref"]})
            if hit:
                return hit
        if op.get("reuse"):
            return self.erp.exists(op["doctype"], self.resolve(op["reuse"]))
        return None

    def apply_op(self, op: dict) -> str:
        if op["kind"] == "call":
            if not self._existing(op):
                self.erp.call(op["method"], **self.resolve(op["doc"]))
            name = self._existing(op)
            if not name:
                raise ERPError(f"{op['key']}: {op['method']} ran but no {op['doctype']} matches {op.get('reuse')}")
            return name
        if op["kind"] == "disable":
            target = self.resolve(op["doc"]["target"])
            self.erp.update(op["doctype"], target, {"disabled": 1})
            return target
        if (name := self._existing(op)):
            if op.get("qbo_ref"):
                self.erp.update(op["doctype"], name, {"qbo_ref": op["qbo_ref"]})
            return name
        doc = {"doctype": op["doctype"], **self.resolve(op["doc"])}
        if op.get("qbo_ref"):
            doc["qbo_ref"] = op["qbo_ref"]
        try:
            name = self.erp.insert(doc)["name"]
        except ERPError as e:
            # A QBO account named like one of ERPNext's own group accounts (e.g. "Expenses",
            # a root) can't take that name; it gets a suffix instead.
            if op["doctype"] != "Account" or e.status_code != 409 or doc.get("is_group"):
                raise
            doc["account_name"] = f"{doc['account_name']} (QBO)"
            name = self.erp.insert(doc)["name"]
        if op["doctype"] == "Period Closing Voucher":
            self.wait_for_closing(name)
        return name

    def wait_for_closing(self, name: str, timeout: int = 600) -> None:
        """A closing posts its GL entries in a background job; the next one needs it finished."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.erp.get_doc("Period Closing Voucher", name).get("gle_processing_status")
            if status == "Completed":
                return
            if status == "Failed":
                raise ERPError(f"Period Closing Voucher {name} failed; see its error message in ERPNext")
            time.sleep(3)
        raise ERPError(f"Period Closing Voucher {name} still processing after {timeout}s")

    def apply(self, stop_on_error: bool = True) -> dict[str, int]:
        stats = {"done": 0, "skipped": 0, "failed": 0}
        for op in self.plan["ops"]:
            if op["key"] in self.journal:
                stats["skipped"] += 1
                continue
            try:
                self.journal[op["key"]] = self.apply_op(op)
            except ERPError as e:
                stats["failed"] += 1
                self.log(f"FAILED {op['key']}: {e}")
                if stop_on_error:
                    break
                continue
            self._save()
            stats["done"] += 1
            if stats["done"] % 25 == 0:
                self.log(f"  {stats['done']} done ({op['key']})")
        return stats
