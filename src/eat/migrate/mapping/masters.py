"""Company, fiscal years, chart of accounts, parties and items."""

from __future__ import annotations

import re
from datetime import date, timedelta

from ..ops import Op, Plan, ref
from ..snapshot import Snapshot

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
COUNTRIES = {"US": "United States", "CA": "Canada", "GB": "United Kingdom", "AU": "Australia"}

# QBO AccountType -> (ERPNext root_type, group the account sits in, account_type)
ACCOUNT_TYPES: dict[str, tuple[str, str, str]] = {
    "Bank": ("Asset", "Bank Accounts", "Bank"),
    "Accounts Receivable": ("Asset", "Accounts Receivable", "Receivable"),
    "Other Current Asset": ("Asset", "Other Current Assets", ""),
    "Fixed Asset": ("Asset", "Fixed Assets", "Fixed Asset"),
    "Other Asset": ("Asset", "Other Assets", ""),
    "Accounts Payable": ("Liability", "Accounts Payable", "Payable"),
    "Credit Card": ("Liability", "Credit Cards", ""),
    "Other Current Liability": ("Liability", "Other Current Liabilities", ""),
    "Long Term Liability": ("Liability", "Long Term Liabilities", ""),
    "Equity": ("Equity", "Equity", "Equity"),
    "Income": ("Income", "Income", "Income Account"),
    "Other Income": ("Income", "Other Income", "Income Account"),
    "Cost of Goods Sold": ("Expense", "Cost of Sales", "Cost of Goods Sold"),
    "Expense": ("Expense", "Expenses", "Expense Account"),
    "Other Expense": ("Expense", "Other Expenses", "Expense Account"),
}
TAX_SUBTYPES = {"SalesTaxPayable", "GlobalTaxPayable", "GlobalTaxSuspense"}


def abbreviation(name: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", name)
    return ("".join(w[0] for w in words[:5]) or "CO").upper()


def fiscal_years(snap: Snapshot) -> list[tuple[date, date]]:
    """Every fiscal year from the first transaction to the snapshot date."""
    start_month = MONTHS.index(snap.preferences.get("AccountingInfoPrefs", {}).get("FirstMonthOfFiscalYear", "January")) + 1
    first = date.fromisoformat(snap.manifest.get("first_txn_date") or snap.manifest["as_of"])
    last = date.fromisoformat(snap.manifest["as_of"])
    y = first.year if first.month >= start_month else first.year - 1
    out = []
    while date(y, start_month, 1) <= last:
        start = date(y, start_month, 1)
        end = date(y + 1, start_month, 1) - timedelta(days=1)
        out.append((start, end))
        y += 1
    return out


def plan_company(snap: Snapshot, plan: Plan, timezone: str, company_name: str | None = None,
                 abbr: str | None = None) -> None:
    """The company, named as in QBO unless `company_name` says otherwise."""
    info = snap.rows("CompanyInfo") or [{}]
    name = company_name or snap.manifest["company"]
    plan.company, plan.abbr = name, abbr or abbreviation(name)
    currency = snap.preferences.get("CurrencyPrefs", {}).get("HomeCurrency", {}).get("value", "USD")
    country = COUNTRIES.get((info[0].get("Country") or "US"), "United States")
    years = fiscal_years(snap)
    fy_start, fy_end = years[0]
    plan.add(Op(
        key="Company", doctype="Company", kind="call",
        method="frappe.desk.page.setup_wizard.setup_wizard.setup_complete",
        reuse={"company_name": name},
        doc={"args": {"language": "English", "country": country, "timezone": timezone, "currency": currency,
                      "company_name": name, "company_abbr": plan.abbr, "chart_of_accounts": "Standard",
                      "fy_start_date": fy_start.isoformat(), "fy_end_date": fy_end.isoformat(),
                      "setup_demo": 0, "enable_telemetry": 0}},
        summary=f"Set up company '{name}' ({plan.abbr}, {currency}, {country}), fiscal year {fy_start}..{fy_end}"))
    for start, end in years[1:]:
        label = str(start.year) if start.year == end.year else f"{start.year}-{end.year}"
        plan.add(Op(key=f"FiscalYear:{label}", doctype="Fiscal Year", reuse={"year": label},
                    doc={"year": label, "year_start_date": start.isoformat(), "year_end_date": end.isoformat()},
                    summary=f"Fiscal year {label}"))


def plan_accounts(snap: Snapshot, plan: Plan) -> None:
    accounts = snap.accounts
    has_children = {a["ParentRef"]["value"] for a in accounts.values() if a.get("SubAccount")}

    # One group per QBO account type, under the matching root. A group may not share
    # a name with any QBO account, or the account would collide with it.
    qbo_names = {a["Name"].lower() for a in accounts.values()}
    for qtype, (root, group, _) in ACCOUNT_TYPES.items():
        if group.lower() in qbo_names:
            group = f"{group} (Group)"
        if any(a["AccountType"] == qtype for a in accounts.values()):
            plan.add(Op(key=f"Group:{qtype}", doctype="Account",
                        reuse={"account_name": group, "is_group": 1, "company": {"$company": True}},
                        doc={"account_name": group, "is_group": 1, "root_type": root,
                             "parent_account": {"$root": root}, "company": {"$company": True}},
                        summary=f"Group '{group}' under {root}"))

    # Account names are unique per company in ERPNext but only per parent in QBO.
    seen: dict[str, int] = {}
    for a in accounts.values():
        seen[a["Name"].lower()] = seen.get(a["Name"].lower(), 0) + 1

    def display(a: dict) -> str:
        if seen[a["Name"].lower()] > 1 and a.get("SubAccount"):
            return f"{a['Name']} ({accounts[a['ParentRef']['value']]['FullyQualifiedName']})"
        return a["Name"]

    def depth(a: dict) -> int:
        return a["FullyQualifiedName"].count(":")

    for a in sorted(accounts.values(), key=depth):
        qtype = a["AccountType"]
        if qtype not in ACCOUNT_TYPES:
            plan.skip(f"Account:{a['Id']}", f"unknown account type {qtype}", a["FullyQualifiedName"])
            continue
        root, _, acct_type = ACCOUNT_TYPES[qtype]
        if a.get("AccountSubType") in TAX_SUBTYPES:
            acct_type = "Tax"
        elif a.get("AccountSubType") == "UndepositedFunds":
            acct_type = "Cash"  # Payment Entries may only post to Bank or Cash accounts
        elif qtype == "Credit Card":
            acct_type = "Bank"  # card payments and bank reconciliation need a Bank account
        parent = ref(f"Account:{a['ParentRef']['value']}") if a.get("SubAccount") else ref(f"Group:{qtype}")
        name = display(a)
        is_group = a["Id"] in has_children
        base = {"root_type": root, "parent_account": parent, "company": {"$company": True}}
        if a.get("AcctNum"):
            base["account_number"] = a["AcctNum"]
        if is_group:
            # QBO parents can carry their own postings; ERPNext posts only to leaves,
            # so the parent becomes a group plus an "(Other)" leaf that takes them.
            plan.add(Op(key=f"Account:{a['Id']}", doctype="Account", qbo_ref=f"AccountGroup:{a['Id']}",
                        doc={**base, "account_name": name, "is_group": 1},
                        summary=f"Account group {a['FullyQualifiedName']} [{qtype}]"))
            plan.add(Op(key=f"Leaf:{a['Id']}", doctype="Account", qbo_ref=f"Account:{a['Id']}",
                        doc={**base, "parent_account": ref(f"Account:{a['Id']}"), "account_name": f"{name} (Other)",
                             "is_group": 0, "account_type": acct_type, "account_number": None},
                        summary=f"Account {a['FullyQualifiedName']} (Other) [{qtype}]"))
        else:
            # ERPNext's standard chart may already hold a leaf by this name (e.g. Cost of Goods Sold).
            plan.add(Op(key=f"Account:{a['Id']}", doctype="Account", qbo_ref=f"Account:{a['Id']}",
                        reuse={"account_name": name, "is_group": 0, "root_type": root, "company": {"$company": True},
                               "qbo_ref": ["is", "not set"]},
                        doc={**base, "account_name": name, "is_group": 0, "account_type": acct_type},
                        summary=f"Account {a['FullyQualifiedName']} [{qtype}]"))
        if not a.get("Active", True):
            plan.add(Op(key=f"Disable:Account:{a['Id']}", doctype="Account", kind="disable",
                        doc={"target": ref(posting_account_key(snap, a["Id"]))}, summary=f"Disable {name}"))


def posting_account_key(snap: Snapshot, qbo_id: str) -> str:
    """Op key of the leaf account that QBO postings to `qbo_id` land on."""
    parents = {a["ParentRef"]["value"] for a in snap.accounts.values() if a.get("SubAccount")}
    return f"Leaf:{qbo_id}" if qbo_id in parents else f"Account:{qbo_id}"


def plan_parties(snap: Snapshot, plan: Plan) -> None:
    for c in snap.rows("Customer"):
        plan.add(Op(key=f"Customer:{c['Id']}", doctype="Customer", qbo_ref=f"Customer:{c['Id']}",
                    doc={"customer_name": c["FullyQualifiedName"],
                         "customer_type": "Company" if c.get("CompanyName") else "Individual",
                         "customer_group": {"$default": ["Selling Settings", "customer_group"]},
                         "territory": {"$default": ["Selling Settings", "territory"]},
                         "email_id": (c.get("PrimaryEmailAddr") or {}).get("Address"),
                         "mobile_no": (c.get("PrimaryPhone") or {}).get("FreeFormNumber")},
                    summary=f"Customer {c['FullyQualifiedName']}"))
        if not c.get("Active", True):
            plan.add(Op(key=f"Disable:Customer:{c['Id']}", doctype="Customer", kind="disable",
                        doc={"target": ref(f"Customer:{c['Id']}")}, summary=f"Disable customer {c['DisplayName']}"))
    for v in snap.rows("Vendor"):
        plan.add(Op(key=f"Supplier:{v['Id']}", doctype="Supplier", qbo_ref=f"Vendor:{v['Id']}",
                    doc={"supplier_name": v["DisplayName"],
                         "supplier_type": "Company" if v.get("CompanyName") else "Individual",
                         "supplier_group": {"$default": ["Buying Settings", "supplier_group"]},
                         "irs_1099": 1 if v.get("Vendor1099") else 0,
                         "email_id": (v.get("PrimaryEmailAddr") or {}).get("Address"),
                         "mobile_no": (v.get("PrimaryPhone") or {}).get("FreeFormNumber")},
                    summary=f"Supplier {v['DisplayName']}" + (" (1099)" if v.get("Vendor1099") else "")))
        if not v.get("Active", True):
            plan.add(Op(key=f"Disable:Supplier:{v['Id']}", doctype="Supplier", kind="disable",
                        doc={"target": ref(f"Supplier:{v['Id']}")}, summary=f"Disable supplier {v['DisplayName']}"))
    for e in snap.rows("Employee"):
        plan.skip(f"Employee:{e['Id']}", "employees are not migrated; payments to them keep the name in the remark",
                  e.get("DisplayName", ""))


def plan_items(snap: Snapshot, plan: Plan) -> None:
    for i in snap.rows("Item"):
        if i["Type"] == "Category":
            continue
        if i["Type"] == "Inventory":
            plan.skip(f"Item:{i['Id']}", "inventory item migrated as non-stock; quantities on hand are not tracked",
                      i["FullyQualifiedName"])
        defaults = {"company": {"$company": True}}
        if i.get("IncomeAccountRef"):
            defaults["income_account"] = ref(posting_account_key(snap, i["IncomeAccountRef"]["value"]))
        if i.get("ExpenseAccountRef"):
            defaults["expense_account"] = ref(posting_account_key(snap, i["ExpenseAccountRef"]["value"]))
        plan.add(Op(key=f"Item:{i['Id']}", doctype="Item", qbo_ref=f"Item:{i['Id']}",
                    doc={"item_code": i["FullyQualifiedName"], "item_name": i["Name"][:140],
                         "item_group": "All Item Groups", "stock_uom": "Nos", "is_stock_item": 0,
                         "include_item_in_manufacturing": 0, "description": i.get("Description") or i["Name"],
                         "item_defaults": [defaults]},
                    summary=f"Item {i['FullyQualifiedName']} [{i['Type']}]"))
        if not i.get("Active", True):
            plan.add(Op(key=f"Disable:Item:{i['Id']}", doctype="Item", kind="disable",
                        doc={"target": ref(f"Item:{i['Id']}")}, summary=f"Disable item {i['Name']}"))


def plan_year_end(snap: Snapshot, plan: Plan) -> None:
    """Close each completed fiscal year into Retained Earnings, as QBO does implicitly.

    Runs after every transaction: ERPNext won't post into a closed period, and each
    closing must finish (in the background) before the next year can close.
    """
    re_acct = next((a["Id"] for a in snap.accounts.values() if a.get("AccountSubType") == "RetainedEarnings"), None)
    as_of = date.fromisoformat(snap.manifest["as_of"])
    if re_acct is None:
        plan.skip("Account:RetainedEarnings", "no Retained Earnings account in QBO; fiscal years left open")
        return
    for start, end in fiscal_years(snap):
        if end >= as_of:
            continue
        label = str(start.year) if start.year == end.year else f"{start.year}-{end.year}"
        plan.add(Op(key=f"PCV:{label}", doctype="Period Closing Voucher",
                    reuse={"company": {"$company": True}, "period_end_date": end.isoformat(), "docstatus": 1},
                    doc={"company": {"$company": True}, "fiscal_year": label, "transaction_date": end.isoformat(),
                         "period_start_date": start.isoformat(), "period_end_date": end.isoformat(),
                         "closing_account_head": ref(posting_account_key(snap, re_acct)),
                         "remarks": f"Close fiscal year {label} into Retained Earnings", "docstatus": 1},
                    summary=f"Close fiscal year {label} into Retained Earnings"))
