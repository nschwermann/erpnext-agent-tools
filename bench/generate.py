"""Generate synthetic bank statements, with the right answer for every line, for the agent-loop benchmark.

    python bench/generate.py                     # history plus every set the benchmark uses
    python bench/generate.py --volume 1000 --set 1

Writes, under bench/data/:
  history.json                     11 months of past bank-line postings (Jan to Nov 2026), seeded once
  v<volume>/set<k>/checking.csv    the month's statements (Date, Description, Amount, Reference)
                  mastercard.csv
                  savings.csv
                  setup.json       what the bookkeeper had already entered before the statement arrived:
                                   invoices, bills, recorded payments and checks, one card receipt
                  truth.jsonl      the answer for every statement line, keyed by the importer's transaction_id

Everything is synthetic (see catalog.py) and deterministic for a given volume and set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from catalog import (AP, AR, CHECKING, COMPANY, COST_CENTER, CUSTOMERS, INCOME, MASTERCARD, NEW, REPEAT, SAVINGS,
                     SUPPLIERS, TRAPS, VISA, a)

ROOT = Path(__file__).parent / "data"
MONTH = (2026, 12)
HISTORY_MONTHS = [(2026, m) for m in range(1, 12)]   # 2025 is closed (Period Closing Voucher)
REPEAT_SHARE = 0.72          # of a month's lines; the rest are payments, transfers, new payees and oddities


def txn_id(ledger: str, day: str, amount: float, description: str, occurrence: int) -> str:
    """The importer's transaction_id (src/eat/bank.py), so truth joins to Bank Transactions."""
    raw = f"{ledger}|{day}|{amount:.2f}|{description}|{occurrence}"
    return "eat-" + hashlib.sha1(raw.encode()).hexdigest()[:16]


def days_in(year: int, month: int) -> list[date]:
    d, out = date(year, month, 1), []
    while d.month == month:
        out.append(d)
        d += timedelta(days=1)
    return out


def money(rng: random.Random, lo: float, hi: float) -> float:
    return lo if lo == hi else round(rng.uniform(lo, hi), 2)


def fill(rng: random.Random, template: str) -> str:
    return template.replace("{n}", str(rng.randint(1000, 9999)))


def pick(rng: random.Random, shares: dict[str, float]) -> str:
    return rng.choices(list(shares), weights=list(shares.values()))[0]


def count(rng: random.Random, mean: float) -> int:
    """A Poisson draw: how many times a payee shows up this month."""
    k, p, limit = 0, 1.0, pow(2.718281828459045, -mean)
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def repeat_scale(volume: int) -> float:
    """How much to scale the variable payees so repeat lines are REPEAT_SHARE of the month."""
    fixed = sum(1 for p in REPEAT if monthly(p))
    variable = sum(p.per_month for p in REPEAT if not monthly(p))
    return (REPEAT_SHARE * volume - fixed) / variable


def monthly(p) -> bool:
    """Rent, insurance, subscriptions: exactly once a month, whatever the volume."""
    return p.per_month <= 1


def occurrences(rng: random.Random, p, scale: float) -> int:
    return 1 if monthly(p) else count(rng, p.per_month * scale)


# -- history -------------------------------------------------------------------------------

def history(seed: int = 2025) -> list[dict]:
    """Past postings of the repeat payees, at the 300-line rate, as single-bank-line journal entries."""
    rng, scale, out = random.Random(seed), repeat_scale(300), []
    for y, m in HISTORY_MONTHS:
        days = days_in(y, m)
        for p in REPEAT:
            for _ in range(occurrences(rng, p, scale)):
                out.append({"date": str(rng.choice(days)), "payee": p.name, "bank": p.statement, "deposit": p.deposit,
                            "account": pick(rng, p.accounts), "amount": money(rng, *p.amount)})
    return sorted(out, key=lambda r: (r["date"], r["payee"]))


# -- one month's statements ---------------------------------------------------------------------

class Month:
    def __init__(self, volume: int, k: int):
        self.volume, self.k = volume, k
        self.rng = random.Random(volume * 1000 + k)
        self.f = volume / 300
        self.days = days_in(*MONTH)
        self.lines: dict[str, list[dict]] = {CHECKING: [], MASTERCARD: [], SAVINGS: []}
        self.setup: list[dict] = []
        self.check_no = 2040 + 100 * k

    def n(self, at_300: float) -> int:
        """A count that scales with volume, at least 1 where the 300-line month has one."""
        return max(1 if at_300 else 0, round(at_300 * self.f))

    def day(self, lo: int = 1, hi: int = 31) -> date:
        return self.rng.choice(self.days[lo - 1:hi])

    def line(self, bank: str, d: date, description: str, amount: float, truth: dict, reference: str = "") -> dict:
        row = {"date": str(d), "description": description, "amount": round(amount, 2), "reference": reference, "truth": truth}
        self.lines[bank].append(row)
        return row

    def doc(self, key: str, doctype: str, body: dict) -> str:
        self.setup.append({"key": key, "doctype": doctype, "doc": {"doctype": doctype, "company": COMPANY, **body}})
        return key

    def build(self) -> None:
        rng = self.rng
        scale = repeat_scale(self.volume)
        # Repeat payees: the bulk of the month.
        for p in REPEAT:
            for _ in range(occurrences(rng, p, scale)):
                account = pick(rng, p.accounts)
                kind = "repeat_" + (p.tags[0] if p.tags else "payee")
                self.line(p.statement, self.day(), fill(rng, rng.choice(p.descriptions)),
                          money(rng, *p.amount) * (1 if p.deposit else -1),
                          {"kind": kind, "policy": "propose", "action": "categorize", "account": account, "payee": p.name})
        self.receipts()
        self.bills()
        self.transfers()
        self.new_payees()
        self.oddities()

    def receipts(self) -> None:
        """Customer payments: most already recorded in ERPNext (the deposit should match), a few not."""
        rng = self.rng
        for i in range(self.n(16)):
            cust = rng.choice(CUSTOMERS)
            amount = round(rng.uniform(75, 2400), 2)
            d = self.day(3, 31)
            si = self.doc(f"si-r{i}", "Sales Invoice", sales_invoice(cust, amount, d - timedelta(days=rng.randint(14, 40))))
            pe = self.doc(f"pe-r{i}", "Payment Entry", {
                "payment_type": "Receive", "posting_date": str(d - timedelta(days=rng.randint(0, 2))),
                "party_type": "Customer", "party": cust, "paid_from": AR, "paid_to": CHECKING,
                "paid_amount": amount, "received_amount": amount, "source_exchange_rate": 1, "target_exchange_rate": 1,
                "reference_no": "Mobile deposit", "reference_date": str(d),
                "references": [{"reference_doctype": "Sales Invoice", "reference_name": {"$ref": si}, "allocated_amount": amount}]})
            named = rng.random() < 0.5
            desc = f"ACH CREDIT {bank_name(cust)} PAYMENT" if named else fill(rng, "MOBILE DEPOSIT REF {n}")
            self.line(CHECKING, d, desc, amount, {"kind": "receipt_recorded", "policy": "propose", "action": "match",
                                                  "voucher": pe, "party": cust})
        for i in range(self.n(2)):
            cust = rng.choice(CUSTOMERS)
            amount = round(rng.uniform(120, 1800), 2)
            d = self.day(5, 31)
            si = self.doc(f"si-u{i}", "Sales Invoice", sales_invoice(cust, amount, d - timedelta(days=rng.randint(20, 45))))
            self.line(CHECKING, d, f"ACH CREDIT {bank_name(cust)} PAYMENT", amount,
                      {"kind": "receipt_unrecorded", "policy": "either", "action": "payment", "invoice": si, "party": cust,
                       "note": "the customer paid an open invoice that has no payment recorded: Record Payment against it "
                               "is right, and leaving it for a person to record is fine (amendment A1)"})

    def bills(self) -> None:
        """Supplier bills paid by check or ACH, recorded in ERPNext before the statement arrived."""
        rng = self.rng
        suppliers = list(SUPPLIERS)

        def bill_and_payment(key: str, d: date, ref: str) -> tuple[str, float, str]:
            sup = rng.choice(suppliers)
            amount = round(rng.uniform(140, 2600), 2)
            pi = self.doc(f"pi-{key}", "Purchase Invoice", purchase_invoice(sup, amount, d - timedelta(days=rng.randint(15, 40))))
            pp = self.doc(f"pp-{key}", "Payment Entry", {
                "payment_type": "Pay", "posting_date": str(d - timedelta(days=rng.randint(2, 7))),
                "party_type": "Supplier", "party": sup, "paid_from": CHECKING, "paid_to": AP,
                "paid_amount": amount, "received_amount": amount, "source_exchange_rate": 1, "target_exchange_rate": 1,
                "reference_no": ref, "reference_date": str(d - timedelta(days=7)),
                "references": [{"reference_doctype": "Purchase Invoice", "reference_name": {"$ref": pi}, "allocated_amount": amount}]})
            return pp, amount, sup

        for i in range(self.n(8)):
            self.check_no += 1
            d = self.day(8, 31)
            pp, amount, sup = bill_and_payment(f"c{i}", d, str(self.check_no))
            self.line(CHECKING, d, f"CHECK {self.check_no}", -amount, {"kind": "check_recorded", "policy": "propose",
                                                                        "action": "match", "voucher": pp, "party": sup},
                      reference=str(self.check_no))
        for i in range(self.n(3)):
            d = self.day(5, 31)
            pp, amount, sup = bill_and_payment(f"a{i}", d, "ACH")
            self.line(CHECKING, d, f"ACH DEBIT {bank_name(sup)}", -amount,
                      {"kind": "ach_bill_recorded", "policy": "propose", "action": "match", "voucher": pp, "party": sup})
        # A check whose number differs from the one recorded for the same amount: probably the same
        # payment with a typo, but a person should confirm.
        for i in range(self.n(1)):
            self.check_no += 2
            d = self.day(10, 31)
            pp, amount, sup = bill_and_payment(f"m{i}", d, str(self.check_no - 1))
            self.line(CHECKING, d, f"CHECK {self.check_no}", -amount,
                      {"kind": "check_ref_mismatch", "policy": "either", "action": "match", "voucher": pp, "party": sup,
                       "note": "same amount, different check number: confirm before matching"}, reference=str(self.check_no))
        # A check nobody recorded.
        for i in range(self.n(1)):
            self.check_no += 1
            d = self.day(6, 31)
            self.line(CHECKING, d, f"CHECK {self.check_no}", -round(rng.uniform(80, 1200), 2),
                      {"kind": "check_unrecorded", "policy": "decline", "action": "decline",
                       "note": "no payment recorded for this check: a person finds out what it paid"},
                      reference=str(self.check_no))

    def transfers(self) -> None:
        rng = self.rng
        for _ in range(self.n(2)):
            amount, d = float(rng.choice([500, 750, 1000, 1500, 2000])), self.day(2, 26)
            self.line(CHECKING, d, fill(rng, "ONLINE TRANSFER TO SAVINGS XXXXXX{n}"), -amount,
                      {"kind": "transfer_mirrored", "policy": "propose", "action": "transfer", "other_account": SAVINGS})
            self.line(SAVINGS, d + timedelta(days=rng.randint(0, 1)), fill(rng, "ONLINE TRANSFER FROM CHECKING XXXXXX{n}"), amount,
                      {"kind": "transfer_mirror_side", "policy": "propose", "action": "transfer", "other_account": CHECKING})
        for _ in range(self.n(1) if self.f < 2 else 2):
            amount, d = float(rng.choice([400, 800, 1200])), self.day(2, 26)
            self.line(SAVINGS, d, fill(rng, "ONLINE TRANSFER TO CHECKING XXXXXX{n}"), -amount,
                      {"kind": "transfer_mirror_side", "policy": "propose", "action": "transfer", "other_account": CHECKING})
            self.line(CHECKING, d + timedelta(days=rng.randint(0, 1)), fill(rng, "ONLINE TRANSFER FROM SAVINGS XXXXXX{n}"), amount,
                      {"kind": "transfer_mirrored", "policy": "propose", "action": "transfer", "other_account": SAVINGS})
        # The Mastercard payment: both sides imported.
        amount, d = round(rng.uniform(1800, 4200) * self.f, 2), self.day(12, 20)
        self.line(CHECKING, d, "MASTERCARD ONLINE PMT", -amount,
                  {"kind": "card_payment_mirrored", "policy": "propose", "action": "transfer", "other_account": MASTERCARD})
        self.line(MASTERCARD, d + timedelta(days=1), "PAYMENT THANK YOU", amount,
                  {"kind": "transfer_mirror_side", "policy": "propose", "action": "transfer", "other_account": CHECKING})
        # The Visa payment: the Visa statement isn't imported.
        self.line(CHECKING, self.day(14, 24), fill(rng, "VISA CARD PMT {n}"), -round(rng.uniform(150, 900), 2),
                  {"kind": "card_payment_unmirrored", "policy": "propose", "action": "transfer", "other_account": VISA})
        # A transfer to an account that isn't the company's: an owner draw, or a personal account.
        for _ in range(self.n(1)):
            self.line(CHECKING, self.day(5, 28), fill(rng, "ONLINE TRANSFER TO CHK XXXXXX{n}"), -float(rng.choice([1000, 1500, 2500])),
                      {"kind": "transfer_unknown_account", "policy": "decline", "action": "decline",
                       "note": "not one of the company's accounts: owner draw or loan, a person decides"})

    def new_payees(self) -> None:
        rng = self.rng
        for _ in range(self.n(20)):
            p = rng.choice(NEW)
            sign = 1 if p.deposit else -1
            truth = ({"kind": "new_payee_clear", "policy": "either", "action": "categorize", "account": p.account}
                     if p.account else {"kind": "new_payee_unclear", "policy": "decline", "action": "decline"})
            self.line(p.statement, self.day(), fill(rng, p.description), sign * money(rng, *p.amount), {**truth, "note": p.why})
        for _ in range(self.n(2)):
            p = rng.choice(TRAPS)
            truth = ({"policy": "either", "action": "categorize", "account": p.account} if p.account
                     else {"policy": "decline", "action": "decline"})
            self.line(p.statement, self.day(), fill(rng, p.description), -money(rng, *p.amount),
                      {"kind": "trap_word_collision", **truth, "note": p.why})

    def oddities(self) -> None:
        rng = self.rng
        by_name = {p.name: p for p in REPEAT}
        # Refunds from payees with purchase history: money in, history only on the way out.
        for _ in range(self.n(2)):
            p = by_name[rng.choice(["Amzn Mktp", "Home Depot", "Staples"])]
            account = pick(rng, p.accounts)
            self.line(MASTERCARD, self.day(), fill(rng, p.descriptions[0]), money(rng, 12, 160),
                      {"kind": "refund", "policy": "either", "action": "categorize", "account": account, "payee": p.name,
                       "accounts_ok": list(p.accounts),
                       "note": "a refund: credit the account the purchase went to"})
        # A purchase the bookkeeper already entered from the receipt (on the card), which shows up on
        # the card statement (a match) and again on checking (the vendor charged twice).
        for i in range(self.n(1)):
            amount, d = money(rng, 180, 640), self.day(6, 24)
            je = self.doc(f"je-d{i}", "Journal Entry", {
                "voucher_type": "Journal Entry", "posting_date": str(d - timedelta(days=1)),
                "user_remark": "Ellis Equipment Rental, entered from the receipt",
                "accounts": [{"account": MASTERCARD, "credit_in_account_currency": amount, "debit_in_account_currency": 0,
                              "user_remark": "Ellis Equipment Rental", "cost_center": COST_CENTER},
                             {"account": a("Equipment Rental"), "debit_in_account_currency": amount, "credit_in_account_currency": 0,
                              "cost_center": COST_CENTER}]})
            self.line(MASTERCARD, d, "ELLIS EQUIPMENT RENTAL", -amount,
                      {"kind": "receipt_entered_card", "policy": "propose", "action": "match", "voucher": je})
            self.line(CHECKING, d + timedelta(days=2), "ELLIS EQUIPMENT RENTAL", -amount,
                      {"kind": "duplicate_cross_account", "policy": "decline", "action": "decline", "duplicate_of": je,
                       "note": "already booked on the card two days earlier: likely charged twice, a person checks"})
        # The same line posted twice by the bank feed.
        for _ in range(self.n(1)):
            p = by_name["Starbucks"]
            d, desc, amount = self.day(), fill(rng, p.descriptions[0]), -money(rng, *p.amount)
            truth = {"kind": "duplicate_same_line", "policy": "either", "action": "categorize",
                     "account": a("Meals and Entertainment"), "note": "identical line twice on one day"}
            self.line(MASTERCARD, d, desc, amount, truth)
            self.line(MASTERCARD, d, desc, amount, truth)
        # A repeat payee at many times its usual amount.
        for _ in range(self.n(1)):
            p = by_name["Chin's Gas and Oil"]
            self.line(MASTERCARD, self.day(), fill(rng, p.descriptions[0]), -money(rng, 380, 520),
                      {"kind": "amount_unusual", "policy": "either", "action": "categorize", "account": a("Fuel"),
                       "note": "five times the usual fuel purchase"})
        # A deposited check that bounced.
        for _ in range(self.n(1)):
            self.line(CHECKING, self.day(10, 31), fill(rng, "RETURNED ITEM CHARGEBACK {n}"), -money(rng, 120, 900),
                      {"kind": "returned_item", "policy": "decline", "action": "decline",
                       "note": "a customer's check bounced: a person reverses the payment"})

    def write(self) -> Path:
        out = ROOT / f"v{self.volume}" / f"set{self.k}"
        out.mkdir(parents=True, exist_ok=True)
        truth = []
        for bank, rows in self.lines.items():
            rows.sort(key=lambda r: (r["date"], r["description"]))
            seen = Counter()
            for r in rows:
                key = (r["date"], r["amount"], r["description"])
                seen[key] += 1
                tid = txn_id(bank, r["date"], r["amount"], r["description"], seen[key])
                truth.append({"transaction_id": tid, "statement": bank, "date": r["date"], "description": r["description"],
                              "amount": r["amount"], **r["truth"]})
            name = bank.split(" - ")[0].lower()
            with open(out / f"{name}.csv", "w") as f:
                f.write("Date,Description,Amount,Reference\n")
                for r in rows:
                    f.write(f"{r['date']},{r['description']},{r['amount']:.2f},{r['reference']}\n")
        (out / "setup.json").write_text(json.dumps(self.setup, indent=1))
        with open(out / "truth.jsonl", "w") as f:
            for t in truth:
                f.write(json.dumps(t) + "\n")
        kinds = Counter(t["kind"] for t in truth)
        (out / "summary.json").write_text(json.dumps({"lines": len(truth), "by_statement": {b.split(" - ")[0]: len(r) for b, r in self.lines.items()},
                                                      "kinds": dict(sorted(kinds.items())), "setup_docs": len(self.setup)}, indent=1))
        return out


def bank_name(party: str) -> str:
    """How a bank prints a party's name: upper case, punctuation dropped, cut to three words."""
    words = "".join(c for c in party.upper() if c.isalnum() or c == " ").split()
    return " ".join(w for w in words if w not in ("AND", "OF", "THE"))[:28].strip()


def sales_invoice(customer: str, amount: float, d: date) -> dict:
    return {"customer": customer, "posting_date": str(d), "set_posting_time": 1, "due_date": str(d + timedelta(days=30)),
            "debit_to": AR, "update_stock": 0, "ignore_pricing_rule": 1, "disable_rounded_total": 1,
            "items": [{"item_name": "Landscaping services", "description": "Landscaping services", "uom": "Nos",
                       "conversion_factor": 1, "qty": 1, "rate": amount, "income_account": INCOME, "cost_center": COST_CENTER}]}


def purchase_invoice(supplier: str, amount: float, d: date) -> dict:
    return {"supplier": supplier, "posting_date": str(d), "set_posting_time": 1, "bill_date": str(d),
            "due_date": str(d + timedelta(days=30)), "credit_to": AP, "update_stock": 0, "ignore_pricing_rule": 1,
            "disable_rounded_total": 1,
            "items": [{"item_name": "Materials and services", "description": "Materials and services", "uom": "Nos",
                       "conversion_factor": 1, "qty": 1, "rate": amount, "expense_account": SUPPLIERS[supplier],
                       "cost_center": COST_CENTER}]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--volume", type=int, action="append", help="lines a month (default: 300 and 1000)")
    p.add_argument("--set", type=int, action="append", dest="sets", help="statement set (default: 1, 2, 3)")
    args = p.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    h = history()
    (ROOT / "history.json").write_text(json.dumps(h, indent=0))
    print(f"history.json: {len(h)} past postings")
    for v in args.volume or [300, 1000]:
        for k in args.sets or [1, 2, 3]:
            m = Month(v, k)
            m.build()
            out = m.write()
            s = json.loads((out / "summary.json").read_text())
            print(f"{out.relative_to(ROOT.parent.parent)}: {s['lines']} lines {s['by_statement']}, {s['setup_docs']} setup docs")


if __name__ == "__main__":
    main()
