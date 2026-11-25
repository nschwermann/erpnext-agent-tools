"""QBO transactions -> ERPNext documents.

Invoices, credit memos, bills and vendor credits become Sales / Purchase Invoices;
customer and bill payments become Payment Entries. Everything else (expenses, deposits,
sales and refund receipts, transfers, journal entries) becomes a Journal Entry, line
for line, so every posting lands on the same account and amount as in QBO.
"""

from __future__ import annotations

import json
from typing import Optional

from ..ops import Op, Plan, ref
from ..snapshot import Snapshot
from .masters import posting_account_key

CC = {"$company_field": "cost_center"}

# Order within a day: documents before the payments and deposits that settle them.
PRIORITY = {"Invoice": 0, "CreditMemo": 0, "SalesReceipt": 0, "RefundReceipt": 0, "Bill": 0,
            "VendorCredit": 0, "Purchase": 0, "JournalEntry": 0, "Transfer": 0,
            "Payment": 1, "BillPayment": 1, "Deposit": 2}


def money(x) -> float:
    return round(float(x or 0), 2)


class Mapper:
    def __init__(self, snap: Snapshot, plan: Plan):
        self.snap, self.plan = snap, plan
        self.accounts = snap.accounts
        self.items = snap.by_id("Item")
        self.tax_rates = snap.by_id("TaxRate")
        self.agencies = snap.by_id("TaxAgency")
        self.ar = next((a["Id"] for a in self.accounts.values() if a["AccountType"] == "Accounts Receivable"), None)
        self.ap = next((a["Id"] for a in self.accounts.values() if a["AccountType"] == "Accounts Payable"), None)
        self.undeposited = next((a["Id"] for a in self.accounts.values()
                                 if a.get("AccountSubType") == "UndepositedFunds"), None)
        self.created: set[str] = set()

    # -- references -----------------------------------------------------------

    def acct(self, qbo_id: str) -> dict:
        return ref(posting_account_key(self.snap, qbo_id))

    def acct_type(self, qbo_id: str) -> str:
        return self.accounts[qbo_id]["AccountType"]

    def party(self, entity: Optional[dict]) -> tuple[Optional[str], Optional[dict]]:
        if not entity:
            return None, None
        kind = entity.get("type") or "Customer"
        if kind == "Customer":
            return "Customer", ref(f"Customer:{entity['value']}")
        if kind == "Vendor":
            return "Supplier", ref(f"Supplier:{entity['value']}")
        return None, None

    def item_account(self, item_id: str, purchase: bool) -> Optional[str]:
        it = self.items.get(item_id, {})
        if purchase and it.get("Type") == "Inventory" and it.get("AssetAccountRef"):
            return it["AssetAccountRef"]["value"]
        key = "ExpenseAccountRef" if purchase else "IncomeAccountRef"
        return (it.get(key) or {}).get("value")

    def tax_account(self, tax_line: dict) -> Optional[str]:
        rate = self.tax_rates.get(((tax_line.get("TaxLineDetail") or {}).get("TaxRateRef") or {}).get("value"), {})
        agency = self.agencies.get((rate.get("AgencyRef") or {}).get("value"), {})
        name = (agency.get("DisplayName") or "").lower()
        hits = [a["Id"] for a in self.accounts.values()
                if a.get("AccountSubType") in ("GlobalTaxPayable", "SalesTaxPayable") and name and a["Name"].lower().startswith(name)]
        if len(hits) == 1:
            return hits[0]
        payables = [a["Id"] for a in self.accounts.values() if a.get("AccountSubType") in ("GlobalTaxPayable", "SalesTaxPayable")]
        return payables[0] if len(payables) == 1 else None

    # -- shared builders --------------------------------------------------------

    def je(self, key: str, qbo_ref: str, date: str, rows: list[dict], remark: str, summary: str) -> None:
        rows = [r for r in rows if r.get("debit_in_account_currency") or r.get("credit_in_account_currency")]
        if not rows:
            self.plan.skip(qbo_ref, "zero-amount transaction, nothing to post")
            return
        for r in rows:
            r.setdefault("cost_center", CC)
            r.setdefault("debit_in_account_currency", 0)
            r.setdefault("credit_in_account_currency", 0)
        self.plan.add(Op(key=key, doctype="Journal Entry", qbo_ref=qbo_ref,
                         doc={"voucher_type": "Journal Entry", "company": {"$company": True}, "posting_date": date,
                              "user_remark": remark[:1000], "accounts": rows, "docstatus": 1},
                         summary=summary))
        self.created.add(key)

    def row(self, qbo_acct: str, amount: float, entity: Optional[dict] = None, memo: str = "") -> dict:
        """A JE row: positive amount = debit, negative = credit. Party only where ERPNext allows one."""
        r = {"account": self.acct(qbo_acct)}
        if amount >= 0:
            r["debit_in_account_currency"] = money(amount)
        else:
            r["credit_in_account_currency"] = money(-amount)
        if self.acct_type(qbo_acct) in ("Accounts Receivable", "Accounts Payable"):
            pt, p = self.party(entity)
            if pt:
                r["party_type"], r["party"] = pt, p
        if memo:
            r["user_remark"] = memo[:140]
        return r

    def sales_lines(self, txn: dict, qref: str) -> tuple[list[tuple[str, float, str]], list[tuple[str, float, str]]]:
        """(income rows, other rows) as (qbo account id, signed credit amount, memo) for a sales doc."""
        income, other = [], []
        for ln in txn.get("Line", []):
            dt = ln.get("DetailType")
            if dt == "SalesItemLineDetail":
                d = ln["SalesItemLineDetail"]
                acct = (d.get("ItemAccountRef") or {}).get("value") or self.item_account(d["ItemRef"]["value"], False)
                income.append((acct, money(ln["Amount"]), ln.get("Description") or d["ItemRef"].get("name", "")))
            elif dt == "DiscountLineDetail":
                acct = ln["DiscountLineDetail"].get("DiscountAccountRef", {}).get("value")
                other.append((acct, -money(ln["Amount"]), "Discount"))
            elif dt in ("SubTotalLineDetail", "DescriptionOnly", None):
                continue
            else:
                self.plan.skip(qref, f"line type {dt} not migrated", str(ln.get("Amount")))
        for tl in (txn.get("TxnTaxDetail") or {}).get("TaxLine", []):
            acct = self.tax_account(tl)
            if acct is None:
                self.plan.skip(qref, "no liability account found for sales tax line", str(tl.get("Amount")))
                continue
            other.append((acct, money(tl["Amount"]), "Sales tax"))
        return income, other

    def sales_from_gl(self, txn: dict, kind: str, qref: str):
        """Rebuild a sales document's lines from QBO's journal report (some API bodies are incomplete)."""
        label = {"Invoice": "Invoice", "CreditMemo": "Credit Memo"}[kind]
        lines = self.snap.gl.get((label, txn["Id"]), [])
        income, other = [], []
        for ln in lines:
            if self.acct_type(ln["account"]) == "Accounts Receivable":
                continue
            amt = money(ln["credit"] - ln["debit"]) * (-1 if kind == "CreditMemo" else 1)
            target = income if self.acct_type(ln["account"]) in ("Income", "Other Income") else other
            target.append((ln["account"], amt, ln["memo"] or "From QBO journal"))
        if lines:
            self.plan.skip(qref, "API body had no item lines; rebuilt from QBO's journal report", "")
        return income, other

    def residual(self, label: str, txn: dict, ours: dict[str, float], qref: str) -> None:
        """Post whatever QBO's journal shows for this transaction that our document doesn't,
        e.g. the cost of goods sold QBO records behind an inventory sale."""
        gl = self.snap.gl.get((label, txn["Id"]))
        if not gl:
            return
        diff: dict[str, float] = {}
        for ln in gl:
            diff[ln["account"]] = diff.get(ln["account"], 0) + ln["debit"] - ln["credit"]
        for acct, v in ours.items():
            diff[acct] = diff.get(acct, 0) - v
        rows = [(a, money(v)) for a, v in diff.items() if abs(v) >= 0.005]
        if not rows:
            return
        if any(self.acct_type(a) in ("Accounts Receivable", "Accounts Payable") for a, _ in rows):
            self.plan.skip(qref, "QBO journal differs from the document on A/R or A/P; not auto-corrected",
                           "; ".join(f"{self.accounts[a]['Name']} {v}" for a, v in rows))
            return
        self.je(f"JE:Residual:{qref}", f"Residual:{qref}", txn["TxnDate"], [self.row(a, v) for a, v in rows],
                f"QBO {label} {txn.get('DocNumber', txn['Id'])}: postings QBO makes behind the document",
                f"{txn['TxnDate']} residual for {label} {txn.get('DocNumber', txn['Id'])}: "
                + ", ".join(f"{self.accounts[a]['Name']} {v}" for a, v in rows))

    # -- sales ----------------------------------------------------------------

    def invoice(self, inv: dict, is_return: bool = False) -> None:
        kind = "CreditMemo" if is_return else "Invoice"
        qref = f"{kind}:{inv['Id']}"
        income, other = self.sales_lines(inv, qref)
        if not income:
            income, other = self.sales_from_gl(inv, kind, qref)
        sign = -1 if is_return else 1
        items = []
        for acct, amt, memo in income:
            item = None
            items.append({"item_name": (memo or "Item")[:140], "description": memo or "Item", "uom": "Nos",
                          "conversion_factor": 1, "qty": sign, "rate": amt,
                          "income_account": self.acct(acct), "cost_center": CC})
        # Attach item codes where QBO had them (same order as income rows).
        lines = [ln for ln in inv["Line"] if ln.get("DetailType") == "SalesItemLineDetail"]
        for it, ln in zip(items, lines):
            item_id = ln["SalesItemLineDetail"]["ItemRef"]["value"]
            if item_id in self.items:
                it["item_code"] = ref(f"Item:{item_id}")
        taxes = [{"charge_type": "Actual", "account_head": self.acct(acct), "description": memo,
                  "tax_amount": sign * amt, "cost_center": CC} for acct, amt, memo in other]
        ar = (inv.get("ARAccountRef") or {}).get("value") or self.ar
        doc = {"customer": ref(f"Customer:{inv['CustomerRef']['value']}"), "company": {"$company": True},
               "posting_date": inv["TxnDate"], "set_posting_time": 1,
               "due_date": max(inv.get("DueDate") or inv["TxnDate"], inv["TxnDate"]),
               "debit_to": self.acct(ar), "is_return": 1 if is_return else 0, "update_stock": 0,
               "ignore_pricing_rule": 1, "disable_rounded_total": 1,
               "remarks": f"QBO {kind} {inv.get('DocNumber', inv['Id'])}" + (f": {inv['PrivateNote']}" if inv.get("PrivateNote") else ""),
               "items": items, "taxes": taxes, "docstatus": 1}
        key = f"SalesInvoice:{kind}:{inv['Id']}"
        self.plan.add(Op(key=key, doctype="Sales Invoice", qbo_ref=qref, doc=doc,
                         summary=f"{inv['TxnDate']} Sales Invoice{' return' if is_return else ''} {inv.get('DocNumber', '')} "
                                 f"{inv['CustomerRef'].get('name', '')} {money(inv['TotalAmt'])}"))
        self.created.add(key)
        ours = {ar: sign * money(inv["TotalAmt"])}
        for acct, amt, _ in income + other:
            ours[acct] = ours.get(acct, 0) - sign * amt
        self.residual("Credit Memo" if is_return else "Invoice", inv, ours, qref)

    def receipt(self, r: dict, refund: bool) -> None:
        kind = "RefundReceipt" if refund else "SalesReceipt"
        qref = f"{kind}:{r['Id']}"
        income, other = self.sales_lines(r, qref)
        sign = 1 if refund else -1  # a sale credits income; a refund debits it
        acct = (r.get("DepositToAccountRef") or {}).get("value") or self.undeposited
        rows = [self.row(acct, -sign * money(r["TotalAmt"]), r.get("CustomerRef"))]
        rows += [self.row(a, sign * amt, None, memo) for a, amt, memo in income + other]
        self.je(f"JE:{qref}", qref, r["TxnDate"], rows,
                f"QBO {kind} {r.get('DocNumber', r['Id'])} {r.get('CustomerRef', {}).get('name', '')}",
                f"{r['TxnDate']} {kind} {r.get('DocNumber', '')} {money(r['TotalAmt'])}")

    def payment(self, p: dict) -> None:
        qref = f"Payment:{p['Id']}"
        cust = ref(f"Customer:{p['CustomerRef']['value']}")
        invoices, credits = [], []
        for ln in p.get("Line", []):
            for lt in ln.get("LinkedTxn", []):
                if lt["TxnType"] == "Invoice":
                    invoices.append([f"SalesInvoice:Invoice:{lt['TxnId']}", money(ln["Amount"])])
                elif lt["TxnType"] == "CreditMemo":
                    credits.append([f"SalesInvoice:CreditMemo:{lt['TxnId']}", money(ln["Amount"])])
                else:
                    self.plan.skip(qref, f"payment applied to {lt['TxnType']} {lt['TxnId']} left unallocated", str(ln["Amount"]))
        ar = (p.get("ARAccountRef") or {}).get("value") or self.ar

        # Credits applied in the payment knock off invoices directly, via a JE on A/R.
        knock = []
        for ckey, camt in credits:
            for inv in invoices:
                take = min(camt, inv[1])
                if take <= 0:
                    continue
                knock += [{"account": self.acct(ar), "party_type": "Customer", "party": cust, "debit_in_account_currency": take,
                           "reference_type": "Sales Invoice", "reference_name": ref(ckey)},
                          {"account": self.acct(ar), "party_type": "Customer", "party": cust, "credit_in_account_currency": take,
                           "reference_type": "Sales Invoice", "reference_name": ref(inv[0])}]
                inv[1] = money(inv[1] - take)
                camt = money(camt - take)
            if camt > 0:
                self.plan.skip(qref, "credit memo amount not matched to an invoice in the same payment", str(camt))
        if knock:
            self.je(f"JE:Apply:{qref}", f"PaymentApply:{p['Id']}", p["TxnDate"], knock,
                    f"QBO Payment {p['Id']}: credit memo applied to invoice", f"{p['TxnDate']} apply credits in payment {p['Id']}")

        total = money(p["TotalAmt"])
        if total <= 0:
            return
        deposit = (p.get("DepositToAccountRef") or {}).get("value") or self.undeposited
        refs = [{"reference_doctype": "Sales Invoice", "reference_name": ref(k), "allocated_amount": a}
                for k, a in invoices if a > 0 and k in self.created]
        self.plan.add(Op(key=f"PE:{qref}", doctype="Payment Entry", qbo_ref=qref,
                         doc={"payment_type": "Receive", "company": {"$company": True}, "posting_date": p["TxnDate"],
                              "party_type": "Customer", "party": cust, "paid_from": self.acct(ar), "paid_to": self.acct(deposit),
                              "paid_amount": total, "received_amount": total,
                              "source_exchange_rate": 1, "target_exchange_rate": 1,
                              "reference_no": p.get("PaymentRefNum") or f"QBO Payment {p['Id']}", "reference_date": p["TxnDate"],
                              "remarks": f"QBO Payment {p['Id']}", "references": refs, "docstatus": 1},
                         summary=f"{p['TxnDate']} Payment from {p['CustomerRef'].get('name', '')} {total}"))

    def deposit(self, d: dict) -> None:
        qref = f"Deposit:{d['Id']}"
        rows = [self.row(d["DepositToAccountRef"]["value"], money(d["TotalAmt"]))]
        for ln in d.get("Line", []):
            if ln.get("LinkedTxn"):
                rows.append(self.row(self.undeposited, -money(ln["Amount"]), None, "From Undeposited Funds"))
            elif ln.get("DetailType") == "DepositLineDetail":
                det = ln["DepositLineDetail"]
                rows.append(self.row(det["AccountRef"]["value"], -money(ln["Amount"]), det.get("Entity"), ln.get("Description", "")))
        if d.get("CashBack"):
            rows.append(self.row(d["CashBack"]["AccountRef"]["value"], money(d["CashBack"]["Amount"]), None, "Cash back"))
        self.je(f"JE:{qref}", qref, d["TxnDate"], rows, f"QBO Deposit {d['Id']}" + (f": {d['PrivateNote']}" if d.get("PrivateNote") else ""),
                f"{d['TxnDate']} Deposit {money(d['TotalAmt'])}")

    # -- purchases --------------------------------------------------------------

    def expense_lines(self, txn: dict, qref: str) -> list[tuple[str, float, str]]:
        out = []
        for ln in txn.get("Line", []):
            dt = ln.get("DetailType")
            if dt == "AccountBasedExpenseLineDetail":
                out.append((ln[dt]["AccountRef"]["value"], money(ln["Amount"]), ln.get("Description") or ln[dt]["AccountRef"].get("name", "")))
            elif dt == "ItemBasedExpenseLineDetail":
                item = ln[dt]["ItemRef"]
                acct = self.item_account(item["value"], True)
                if not acct:
                    self.plan.skip(qref, f"item {item.get('name')} has no expense account", str(ln["Amount"]))
                    continue
                out.append((acct, money(ln["Amount"]), ln.get("Description") or item.get("name", "")))
            elif dt not in (None, "DescriptionOnly", "SubTotalLineDetail"):
                self.plan.skip(qref, f"line type {dt} not migrated", str(ln.get("Amount")))
        for tl in (txn.get("TxnTaxDetail") or {}).get("TaxLine", []):
            acct = self.tax_account(tl)
            if acct:
                out.append((acct, money(tl["Amount"]), "Tax"))
            else:
                self.plan.skip(qref, "no account found for purchase tax line", str(tl.get("Amount")))
        return out

    def bill(self, b: dict, is_return: bool = False) -> None:
        kind = "VendorCredit" if is_return else "Bill"
        qref = f"{kind}:{b['Id']}"
        sign = -1 if is_return else 1
        lines = self.expense_lines(b, qref)
        items = [{"item_name": (memo or "Expense")[:140], "description": memo or "Expense", "uom": "Nos",
                  "conversion_factor": 1, "qty": sign, "rate": amt, "expense_account": self.acct(acct), "cost_center": CC}
                 for acct, amt, memo in lines]
        ap = (b.get("APAccountRef") or {}).get("value") or self.ap
        key = f"PurchaseInvoice:{kind}:{b['Id']}"
        self.plan.add(Op(key=key, doctype="Purchase Invoice", qbo_ref=qref,
                         doc={"supplier": ref(f"Supplier:{b['VendorRef']['value']}"), "company": {"$company": True},
                              "posting_date": b["TxnDate"], "set_posting_time": 1, "bill_date": b["TxnDate"],
                              "bill_no": b.get("DocNumber"), "due_date": max(b.get("DueDate") or b["TxnDate"], b["TxnDate"]),
                              "credit_to": self.acct(ap), "is_return": 1 if is_return else 0, "update_stock": 0,
                              "ignore_pricing_rule": 1, "disable_rounded_total": 1,
                              "remarks": f"QBO {kind} {b.get('DocNumber', b['Id'])}" + (f": {b['PrivateNote']}" if b.get("PrivateNote") else ""),
                              "items": items, "docstatus": 1},
                         summary=f"{b['TxnDate']} Purchase Invoice{' return' if is_return else ''} {b['VendorRef'].get('name', '')} {money(b['TotalAmt'])}"))
        self.created.add(key)
        ours = {ap: -sign * money(b["TotalAmt"])}
        for acct, amt, _ in lines:
            ours[acct] = ours.get(acct, 0) + sign * amt
        self.residual("Vendor Credit" if is_return else "Bill", b, ours, qref)

    def bill_payment(self, bp: dict) -> None:
        qref = f"BillPayment:{bp['Id']}"
        if bp.get("PayType") == "CreditCard":
            src = bp["CreditCardPayment"]["CCAccountRef"]["value"]
        else:
            src = bp["CheckPayment"]["BankAccountRef"]["value"]
        refs = []
        for ln in bp.get("Line", []):
            for lt in ln.get("LinkedTxn", []):
                key = f"PurchaseInvoice:Bill:{lt['TxnId']}"
                if lt["TxnType"] == "Bill" and key in self.created:
                    refs.append({"reference_doctype": "Purchase Invoice", "reference_name": ref(key),
                                 "allocated_amount": money(ln["Amount"])})
                else:
                    self.plan.skip(qref, f"bill payment applied to {lt['TxnType']} {lt['TxnId']} left unallocated", str(ln["Amount"]))
        total = money(bp["TotalAmt"])
        ap = (bp.get("APAccountRef") or {}).get("value") or self.ap
        self.plan.add(Op(key=f"PE:{qref}", doctype="Payment Entry", qbo_ref=qref,
                         doc={"payment_type": "Pay", "company": {"$company": True}, "posting_date": bp["TxnDate"],
                              "party_type": "Supplier", "party": ref(f"Supplier:{bp['VendorRef']['value']}"),
                              "paid_from": self.acct(src), "paid_to": self.acct(ap), "paid_amount": total, "received_amount": total,
                              "source_exchange_rate": 1, "target_exchange_rate": 1,
                              "reference_no": bp.get("DocNumber") or f"QBO BillPayment {bp['Id']}", "reference_date": bp["TxnDate"],
                              "remarks": f"QBO Bill Payment {bp.get('DocNumber', bp['Id'])}", "references": refs, "docstatus": 1},
                         summary=f"{bp['TxnDate']} Bill payment to {bp['VendorRef'].get('name', '')} {total}"))

    def purchase(self, p: dict) -> None:
        qref = f"Purchase:{p['Id']}"
        sign = -1 if p.get("Credit") else 1  # a card credit/refund reverses the expense
        payee = (p.get("EntityRef") or {}).get("name", "")
        rows = [self.row(p["AccountRef"]["value"], -sign * money(p["TotalAmt"]), p.get("EntityRef"), payee)]
        rows += [self.row(a, sign * amt, p.get("EntityRef"), memo) for a, amt, memo in self.expense_lines(p, qref)]
        self.je(f"JE:{qref}", qref, p["TxnDate"], rows,
                f"QBO {p.get('PaymentType', 'Purchase')} {p.get('DocNumber', p['Id'])} {payee}".strip()
                + (f": {p['PrivateNote']}" if p.get("PrivateNote") else ""),
                f"{p['TxnDate']} {p.get('PaymentType', 'Purchase')} {payee} {money(p['TotalAmt'])}")

    # -- general ledger -----------------------------------------------------------

    def transfer(self, t: dict) -> None:
        qref = f"Transfer:{t['Id']}"
        amt = money(t["Amount"])
        self.je(f"JE:{qref}", qref, t["TxnDate"],
                [self.row(t["ToAccountRef"]["value"], amt), self.row(t["FromAccountRef"]["value"], -amt)],
                f"QBO Transfer {t['Id']}", f"{t['TxnDate']} Transfer {amt}")

    def journal(self, j: dict) -> None:
        qref = f"JournalEntry:{j['Id']}"
        rows = []
        for ln in j.get("Line", []):
            if ln.get("DetailType") != "JournalEntryLineDetail":
                continue
            d = ln["JournalEntryLineDetail"]
            amt = money(ln["Amount"]) * (1 if d["PostingType"] == "Debit" else -1)
            ent = d.get("Entity", {}).get("EntityRef") if d.get("Entity") else None
            if ent and d.get("Entity", {}).get("Type"):
                ent = {**ent, "type": d["Entity"]["Type"]}
            rows.append(self.row(d["AccountRef"]["value"], amt, ent, ln.get("Description", "")))
        self.je(f"JE:{qref}", qref, j["TxnDate"], rows,
                f"QBO Journal Entry {j.get('DocNumber', j['Id'])}" + (f": {j['PrivateNote']}" if j.get("PrivateNote") else ""),
                f"{j['TxnDate']} Journal Entry {j.get('DocNumber', '')}")


# QBO journal-report labels for the transaction types the API exposes as entities.
API_LABELS = {
    "Invoice", "Payment", "Bill", "Expense", "Check", "Cash Expense", "Credit Card Expense",
    "Credit Card Credit", "Bill Payment (Check)", "Bill Payment (Credit Card)", "Deposit",
    "Sales Receipt", "Credit Memo", "Refund", "Journal Entry", "Transfer", "Vendor Credit",
}


def plan_gl_only(m: Mapper, snap: Snapshot) -> list[tuple]:
    """Transactions the API can't read (inventory adjustments, sales tax payments, ...),
    rebuilt as Journal Entries from QBO's journal report."""
    out = []
    names = {"Customer": {c["DisplayName"]: c for c in snap.rows("Customer")},
             "Vendor": {v["DisplayName"]: v for v in snap.rows("Vendor")}}
    dates = {}
    for p in sorted((snap.path / "reports").glob("JournalReport_*.json")):
        rep = json.loads(p.read_text())
        for row in rep.get("Rows", {}).get("Row", []):
            cd = row.get("ColData") or []
            if len(cd) > 1 and cd[1].get("value") and cd[1].get("id"):
                dates[(cd[1]["value"], cd[1]["id"])] = cd[0]["value"]
    for key, lines in snap.gl.items():
        label, tid = key
        if label in API_LABELS:
            continue

        def emit(key=key, label=label, tid=tid, lines=lines):
            qref = f"GL:{label}:{tid}"
            rows = []
            for ln in lines:
                ent = None
                kind = m.acct_type(ln["account"])
                if kind == "Accounts Receivable" and ln["name"] in names["Customer"]:
                    ent = {"type": "Customer", "value": names["Customer"][ln["name"]]["Id"]}
                elif kind == "Accounts Payable" and ln["name"] in names["Vendor"]:
                    ent = {"type": "Vendor", "value": names["Vendor"][ln["name"]]["Id"]}
                rows.append(m.row(ln["account"], money(ln["debit"] - ln["credit"]), ent, ln["memo"]))
            m.je(f"JE:{qref}", qref, dates[key], rows, f"QBO {label} {tid} (from journal report)",
                 f"{dates[key]} {label} {tid} (journal report)")
        out.append((dates[key], 0, int(tid) if tid.isdigit() else 0, label, emit))
    return out


def plan_transactions(snap: Snapshot, plan: Plan) -> None:
    m = Mapper(snap, plan)
    handlers = {
        "Invoice": m.invoice, "CreditMemo": lambda t: m.invoice(t, is_return=True),
        "SalesReceipt": lambda t: m.receipt(t, refund=False), "RefundReceipt": lambda t: m.receipt(t, refund=True),
        "Payment": m.payment, "Deposit": m.deposit,
        "Bill": m.bill, "VendorCredit": lambda t: m.bill(t, is_return=True), "BillPayment": m.bill_payment,
        "Purchase": m.purchase, "Transfer": m.transfer, "JournalEntry": m.journal,
    }
    txns = [(t["TxnDate"], PRIORITY[e], int(t["Id"]), e, t) for e in handlers for t in snap.rows(e)]
    for currency_check in txns:
        cur = (currency_check[4].get("CurrencyRef") or {}).get("value", "USD")
        if cur != "USD":
            plan.skip(f"{currency_check[3]}:{currency_check[2]}", f"foreign currency {cur} not supported yet")
    work = [(d, pr, i, e, (lambda h=handlers[e], t=t: h(t))) for d, pr, i, e, t in txns
            if (t.get("CurrencyRef") or {}).get("value", "USD") == "USD"]
    work += plan_gl_only(m, snap)
    for *_, run in sorted(work, key=lambda x: x[:3]):
        run()
