"""The plan is an ordered list of Ops. Payloads hold placeholders that apply()
resolves against ERPNext, so a plan can be built (and reviewed) offline:

  {"$ref": "<op key>"}             name of the document another op created
  {"$root": "Asset"}               the company's root account of that root_type
  {"$default": [doctype, field]}   a value from a Single doctype (e.g. Selling Settings)
  {"$company": true}               the company name
  {"$company_field": "cost_center"} a field of the Company document
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class Op:
    key: str                       # unique within the plan, e.g. "Account:37"
    doctype: str
    doc: dict[str, Any]
    kind: str = "insert"           # insert | call | disable
    qbo_ref: Optional[str] = None  # stamped on the created document
    reuse: Optional[dict] = None   # filters: adopt an existing document instead of inserting
    method: Optional[str] = None   # for kind == "call"
    summary: str = ""              # one line for plan.md

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", {})}


def ref(key: str) -> dict:
    return {"$ref": key}


@dataclass
class Unmapped:
    qbo_ref: str
    reason: str
    detail: str = ""


@dataclass
class Plan:
    ops: list[Op] = field(default_factory=list)
    unmapped: list[Unmapped] = field(default_factory=list)
    company: str = ""
    abbr: str = ""

    def add(self, op: Op) -> Op:
        self.ops.append(op)
        return op

    def skip(self, qbo_ref: str, reason: str, detail: str = "") -> None:
        self.unmapped.append(Unmapped(qbo_ref, reason, detail))
