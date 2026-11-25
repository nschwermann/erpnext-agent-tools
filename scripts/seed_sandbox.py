#!/usr/bin/env python3
"""Seed an Intuit *sandbox* company with two years of backdated history (2024-2025).

Intuit's sample company only covers the last few months, so it never crosses a fiscal
year-end. This posts invoices, payments, bills, expenses, transfers and journal entries
across 2024 and 2025, leaving some invoices and bills open over each year-end, so the
migration's year-end closing can be checked against QBO's own trial balances.

Development only, and the only code in this repo that writes to QBO. It refuses to run
against anything but a sandbox company. Idempotent: what it created is recorded in
$EAT_DATA_DIR/seed/<realm>.json and skipped on a rerun.

Usage: uv run python scripts/seed_sandbox.py [--dry-run]
The account, item, customer and vendor Ids are those of Intuit's US sample company.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, timedelta

from eat.qbo.client import MINOR_VERSION, TIMEOUT, QBOClient
from eat.qbo.extract import data_dir

CHECKING, MASTERCARD, OPENING_EQUITY = "35", "41", "34"
RENT, TELEPHONE, FUEL, ACCOUNTING_FEES = "17", "77", "56", "69"
GARDENING, TRIMMING, DESIGN, PEST_CONTROL, REFUNDS = "6", "18", "4", "10", "12"
NON_TAXABLE_CUSTOMERS = ["2", "3", "4", "6", "10", "11", "12"]
TAXABLE_CUSTOMER = "1"
LANDLORD, PHONE_CO, GAS_STATION = "40", "32", "33"


class Seeder:
    def __init__(self, client: QBOClient, dry_run: bool):
        if not client.creds.sandbox or "sandbox" not in client.base_url:
            sys.exit("Refusing to seed: this is not a sandbox company.")
        self.c, self.dry_run = client, dry_run
        self.state_path = data_dir() / "seed" / f"{client.realm_id}.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.rng = random.Random(2024)

    def post(self, key: str, entity: str, body: dict) -> str:
        if key in self.state:
            return self.state[key]
        if self.dry_run:
            print(f"would create {key}: {entity} {body.get('TxnDate')}")
            self.state[key] = f"dry-{key}"
            return self.state[key]
        self.c.get(f"companyinfo/{self.c.realm_id}")  # refreshes the token if needed
        r = self.c.http.post(f"{self.c.base_url}/v3/company/{self.c.realm_id}/{entity.lower()}",
                             params={"minorversion": MINOR_VERSION}, json=body, timeout=TIMEOUT,
                             headers={"Authorization": f"Bearer {self.c.creds['access_token']}",
                                      "Accept": "application/json", "Content-Type": "application/json"})
        if not r.ok:
            sys.exit(f"{key}: {r.status_code} {r.text[:800]}")
        obj = r.json()[entity]
        self.state[key] = obj["Id"]
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=1))
        print(f"created {key}: {entity} {obj['Id']} {body.get('TxnDate')} {obj.get('TotalAmt', obj.get('Amount', ''))}")
        return obj["Id"]

    def amount(self, lo: float, hi: float) -> float:
        return round(self.rng.uniform(lo, hi), 2)

    @staticmethod
    def line(item: str, qty: float, rate: float, desc: str = "") -> dict:
        return {"DetailType": "SalesItemLineDetail", "Amount": round(qty * rate, 2), "Description": desc,
                "SalesItemLineDetail": {"ItemRef": {"value": item}, "Qty": qty, "UnitPrice": rate,
                                        "TaxCodeRef": {"value": "NON"}}}

    @staticmethod
    def expense(account: str, amt: float, desc: str) -> dict:
        return {"DetailType": "AccountBasedExpenseLineDetail", "Amount": amt, "Description": desc,
                "AccountBasedExpenseLineDetail": {"AccountRef": {"value": account}}}

    def invoice(self, key: str, customer: str, day: date, lines: list[dict]) -> tuple[str, float]:
        total = round(sum(l["Amount"] for l in lines), 2)
        inv = self.post(key, "Invoice", {"CustomerRef": {"value": customer}, "TxnDate": day.isoformat(),
                                         "DueDate": (day + timedelta(days=30)).isoformat(),
                                         "DocNumber": key, "Line": lines})
        return inv, total

    def payment(self, key: str, customer: str, day: date, inv_id: str, amt: float) -> None:
        self.post(key, "Payment", {"CustomerRef": {"value": customer}, "TxnDate": day.isoformat(), "TotalAmt": amt,
                                   "DepositToAccountRef": {"value": CHECKING}, "PaymentRefNum": key,
                                   "Line": [{"Amount": amt, "LinkedTxn": [{"TxnId": inv_id, "TxnType": "Invoice"}]}]})

    def run(self) -> None:
        start = date(2024, 1, 1)
        self.post("S-OPEN", "JournalEntry", {
            "TxnDate": start.isoformat(), "DocNumber": "S-OPEN", "PrivateNote": "Seed: owner capital",
            "Line": [{"DetailType": "JournalEntryLineDetail", "Amount": 15000,
                      "JournalEntryLineDetail": {"PostingType": "Debit", "AccountRef": {"value": CHECKING}}},
                     {"DetailType": "JournalEntryLineDetail", "Amount": 15000,
                      "JournalEntryLineDetail": {"PostingType": "Credit", "AccountRef": {"value": OPENING_EQUITY}}}]})
        pending_b: list[tuple[str, str, float, date]] = []  # design invoices paid the month after
        for y in (2024, 2025):
            for m in range(1, 13):
                tag = f"S{y % 100}{m:02d}"
                first = date(y, m, 1)
                nxt = date(y + (m == 12), m % 12 + 1, 1)

                # Gardening invoice, paid on the 20th; December's is paid in January (A/R over year-end).
                cust = NON_TAXABLE_CUSTOMERS[(y * 12 + m) % len(NON_TAXABLE_CUSTOMERS)]
                inv, total = self.invoice(f"{tag}-A", cust, first + timedelta(days=4), [
                    self.line(GARDENING, 4, round(self.rng.uniform(22, 30), 2), "Weekly gardening"),
                    self.line(TRIMMING, self.rng.randint(1, 3), 35, "Hedge trimming")])
                paid = first + timedelta(days=19) if m != 12 else nxt + timedelta(days=9)
                self.payment(f"{tag}-PA", cust, paid, inv, total)

                # Design invoice every other month, paid the following month; Dec 2025's stays open.
                for key, c, amt, inv_day in pending_b:
                    self.payment(f"{key}-P", c, first + timedelta(days=11), self.state[key], amt)
                pending_b = []
                if m % 2 == 0:
                    inv, total = self.invoice(f"{tag}-B", TAXABLE_CUSTOMER, first + timedelta(days=14),
                                              [self.line(DESIGN, self.rng.randint(2, 6), 75, "Landscape design")])
                    if not (y == 2025 and m == 12):
                        pending_b.append((f"{tag}-B", TAXABLE_CUSTOMER, total, first))

                # Rent: bill on the 1st, paid on the 5th; Dec 2025's bill stays open (A/P over year-end).
                rent = 900 if y == 2024 else 950
                bill = self.post(f"{tag}-RENT", "Bill", {
                    "VendorRef": {"value": LANDLORD}, "TxnDate": first.isoformat(), "DocNumber": f"{tag}-RENT",
                    "DueDate": (first + timedelta(days=10)).isoformat(), "Line": [self.expense(RENT, rent, "Office rent")]})
                if not (y == 2025 and m == 12):
                    self.post(f"{tag}-RENTPAY", "BillPayment", {
                        "VendorRef": {"value": LANDLORD}, "PayType": "Check", "TxnDate": (first + timedelta(days=4)).isoformat(),
                        "CheckPayment": {"BankAccountRef": {"value": CHECKING}}, "TotalAmt": rent, "DocNumber": f"{tag}-RP",
                        "Line": [{"Amount": rent, "LinkedTxn": [{"TxnId": bill, "TxnType": "Bill"}]}]})

                # Phone by check, fuel on the Mastercard.
                self.post(f"{tag}-PHONE", "Purchase", {
                    "PaymentType": "Check", "AccountRef": {"value": CHECKING}, "TxnDate": (first + timedelta(days=7)).isoformat(),
                    "EntityRef": {"value": PHONE_CO, "type": "Vendor"}, "DocNumber": f"{tag}-PH",
                    "Line": [self.expense(TELEPHONE, self.amount(55, 95), "Phone service")]})
                fuel = self.amount(40, 140)
                self.post(f"{tag}-FUEL", "Purchase", {
                    "PaymentType": "CreditCard", "AccountRef": {"value": MASTERCARD},
                    "TxnDate": (first + timedelta(days=12)).isoformat(),
                    "EntityRef": {"value": GAS_STATION, "type": "Vendor"},
                    "Line": [self.expense(FUEL, fuel, "Truck fuel")]})

                # Quarterly: pay down the card, and a cash sale.
                if m % 3 == 0:
                    self.post(f"{tag}-CCPAY", "Transfer", {
                        "TxnDate": (first + timedelta(days=25)).isoformat(), "Amount": 300,
                        "FromAccountRef": {"value": CHECKING}, "ToAccountRef": {"value": MASTERCARD}})
                    self.post(f"{tag}-SR", "SalesReceipt", {
                        "CustomerRef": {"value": "6"}, "TxnDate": (first + timedelta(days=21)).isoformat(),
                        "DocNumber": f"{tag}-SR", "DepositToAccountRef": {"value": CHECKING},
                        "Line": [self.line(PEST_CONTROL, 3, 35, "Pest control visit")]})

            # Year-end: accountant's fee accrued by journal entry, and a customer credit.
            self.post(f"S{y % 100}-JE", "JournalEntry", {
                "TxnDate": date(y, 12, 31).isoformat(), "DocNumber": f"S{y % 100}-JE", "PrivateNote": "Seed: year-end fee",
                "Line": [{"DetailType": "JournalEntryLineDetail", "Amount": 1200,
                          "JournalEntryLineDetail": {"PostingType": "Debit", "AccountRef": {"value": ACCOUNTING_FEES}}},
                         {"DetailType": "JournalEntryLineDetail", "Amount": 1200,
                          "JournalEntryLineDetail": {"PostingType": "Credit", "AccountRef": {"value": CHECKING}}}]})
            self.post(f"S{y % 100}-CM", "CreditMemo", {
                "CustomerRef": {"value": "2"}, "TxnDate": date(y, 11, 15).isoformat(), "DocNumber": f"S{y % 100}-CM",
                "Line": [self.line(REFUNDS, 1, 50, "Goodwill credit")]})


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    Seeder(QBOClient(), args.dry_run).run()


if __name__ == "__main__":
    main()
