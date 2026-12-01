"""Group the books: a parent company that never posts, with the business and a personal company
as siblings under it.

Run after the migration has created the business company. Tested on ERPNext v16 against a
migrated company (see docs/plan.md, "Business and personal books"):
- Moving a company with history under a parent changes none of its GL entries.
- A child company refuses new accounts unless "Allow Account Creation Against Child Company" is
  set on it, so both children get it. Budget categories are new accounts.
- Accounts added to the parent are copied into every child, so nothing is ever added there.
- A company created under the parent starts with a copy of the parent's chart (ERPNext's
  Standard). The personal chart of accounts is a separate step.
- The Consolidated Financial Statement on the parent shows a column per company; with
  "Accumulated in Group Company" the parent's column is the combined total.

Idempotent: each step checks what's there first, so it can be run again.
"""

from __future__ import annotations

from typing import Callable

from .erp.client import ERPClient


def group(erp: ERPClient, parent: str, parent_abbr: str, business: str, personal: str, personal_abbr: str,
          log: Callable[[str], None] = print) -> dict:
    biz = erp.get_doc("Company", business)  # must exist: the migration made it
    base = {"default_currency": biz["default_currency"], "country": biz["country"]}

    if erp.exists("Company", {"name": parent}):
        if not erp.get_doc("Company", parent).get("is_group"):
            raise ValueError(f"{parent} exists but isn't a group company")
        log(f"parent {parent}: exists")
    else:
        erp.insert({"doctype": "Company", "company_name": parent, "abbr": parent_abbr, "is_group": 1,
                    "create_chart_of_accounts_based_on": "Standard Template", "chart_of_accounts": "Standard", **base})
        log(f"parent {parent}: created")

    child = {"parent_company": parent, "allow_account_creation_against_child_company": 1}
    if all(biz.get(k) == v for k, v in child.items()):
        log(f"business {business}: already under {parent}")
    elif biz.get("parent_company") not in (None, "", parent):
        raise ValueError(f"{business} is already under {biz['parent_company']}")
    else:
        erp.update("Company", business, child)
        log(f"business {business}: moved under {parent}")

    if erp.exists("Company", {"name": personal}):
        current = erp.get_doc("Company", personal)
        if current.get("parent_company") != parent:
            raise ValueError(f"{personal} exists but isn't under {parent}")
        log(f"personal {personal}: exists")
    else:
        erp.insert({"doctype": "Company", "company_name": personal, "abbr": personal_abbr, **base, **child})
        log(f"personal {personal}: created under {parent}")

    return {"parent": parent, "business": business, "personal": personal}
