"""An in-memory stand-in for ERPClient: enough of Frappe's behaviour to test apply."""

from __future__ import annotations

import copy
import itertools

from eat.erp.client import ERPError

ROOTS = {"Asset": "Application of Funds (Assets)", "Liability": "Source of Funds (Liabilities)",
         "Equity": "Equity", "Income": "Income", "Expense": "Expenses"}


def _match(doc: dict, filters) -> bool:
    if not filters:
        return True
    items = filters.items() if isinstance(filters, dict) else [(f[0], [f[1], f[2]]) for f in filters]
    for field, cond in items:
        v = doc.get(field)
        if isinstance(cond, list):
            op, arg = cond
            if op == "is":
                if (arg == "set") != bool(v):
                    return False
            elif op == "=" and v != arg:
                return False
            elif op == "like" and not str(v or "").startswith(arg.rstrip("%")):
                return False
        elif v != cond:
            return False
    return True


class FakeERP:
    def __init__(self, fail_on: set[str] | None = None):
        self.docs: dict[str, dict[str, dict]] = {}
        self.fail_on = set(fail_on or ())  # qbo_refs whose first insert fails
        self.counter = itertools.count(1)
        self.calls: list[str] = []
        self.country = None  # System Settings before setup
        self.installed = [{"name": "ia-frappe", "app_name": "frappe", "is_setup_complete": 0},
                          {"name": "ia-erpnext", "app_name": "erpnext", "is_setup_complete": 0}]

    def all(self, doctype: str) -> list[dict]:
        return list(self.docs.get(doctype, {}).values())

    def _put(self, doc: dict) -> dict:
        self.docs.setdefault(doc["doctype"], {})[doc["name"]] = doc
        return doc

    # -- the ERPClient surface used by Applier and Verifier --------------------

    def get_list(self, doctype, filters=None, fields=None, order_by=None, limit=0, group_by=None):
        rows = [d for d in self.all(doctype) if _match(d, filters)]
        rows = [{f: d.get(f) for f in (fields or ["name"])} for d in rows]
        return rows[:limit] if limit else rows

    def exists(self, doctype, filters):
        rows = self.get_list(doctype, filters, limit=1)
        return rows[0]["name"] if rows else None

    def get_doc(self, doctype, name):
        if doctype == "Installed Applications":
            return {"installed_applications": copy.deepcopy(self.installed)}
        return copy.deepcopy(self.docs[doctype][name])

    def get_single_value(self, doctype, field):
        return {"customer_group": "All Customer Groups", "territory": "All Territories",
                "supplier_group": "All Supplier Groups", "country": self.country}[field]

    def update(self, doctype, name, values):
        self.docs[doctype][name].update(values)
        return self.docs[doctype][name]

    def call(self, method, **kwargs):
        self.calls.append(method)
        if method == "frappe.client.set_value":
            next(r for r in self.installed if r["name"] == kwargs["name"])[kwargs["fieldname"]] = kwargs["value"]
            return {}
        assert method.endswith("setup_complete")
        if any(r["is_setup_complete"] for r in self.installed):
            raise ERPError("AttributeError: 'NoneType' object has no attribute 'replace'", 500)
        a = kwargs["args"]
        abbr = a["company_abbr"]
        self._put({"doctype": "Company", "name": a["company_name"], "company_name": a["company_name"],
                   "abbr": abbr, "cost_center": f"Main - {abbr}"})
        for rt, nm in ROOTS.items():
            self._put({"doctype": "Account", "name": f"{nm} - {abbr}", "account_name": nm, "root_type": rt,
                       "is_group": 1, "parent_account": None, "company": a["company_name"]})
        return {"status": "ok"}

    def insert(self, doc):
        doc = copy.deepcopy(doc)
        if doc.get("qbo_ref") in self.fail_on:
            self.fail_on.discard(doc["qbo_ref"])
            raise ERPError(f"simulated failure for {doc['qbo_ref']}", 500)
        if doc["doctype"] == "Account":
            abbr = next(iter(self.docs["Company"].values()))["abbr"]
            doc["name"] = f"{doc['account_name']} - {abbr}"
            if doc["name"] in self.docs.get("Account", {}):
                raise ERPError(f"Account {doc['name']} already exists", 409)
        elif doc["doctype"] in ("Customer", "Supplier"):
            doc["name"] = doc.get("customer_name") or doc.get("supplier_name")
        elif doc["doctype"] == "Item":
            doc["name"] = doc["item_code"]
        elif doc["doctype"] == "Fiscal Year":
            doc["name"] = doc["year"]
        elif doc["doctype"] == "Company":
            doc["name"] = doc["company_name"]
        else:
            doc["name"] = f"{doc['doctype']}-{next(self.counter)}"
        if doc["doctype"] == "Period Closing Voucher":
            doc["gle_processing_status"] = "Completed"
        return self._put(doc)
