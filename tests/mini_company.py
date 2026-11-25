"""A small synthetic QBO company, written out as a snapshot directory.

Every case the sandbox taught us is in here: a parent account with its own postings,
duplicate account names under different parents, a QBO account named like one of our
type groups, an inactive account, a discount and sales tax on an invoice, an invoice
whose API body lost its lines, an inventory sale with cost of goods sold behind it,
a credit memo applied inside a payment, a same-day invoice and payment, a card refund,
a transfer, a transaction the API can't read (sales tax payment), and two fiscal years.
"""

from __future__ import annotations

import json
from pathlib import Path


def acct(id_, name, type_, sub="", parent=None, active=True):
    a = {"Id": id_, "Name": name, "AccountType": type_, "AccountSubType": sub, "Active": active,
         "SubAccount": parent is not None, "Classification": "", "FullyQualifiedName": name}
    if parent:
        a["ParentRef"] = {"value": parent}
    return a


ACCOUNTS = [
    acct("1", "Checking", "Bank", "Checking"),
    acct("2", "Retained Earnings", "Equity", "RetainedEarnings"),
    acct("3", "Accounts Receivable (A/R)", "Accounts Receivable", "AccountsReceivable"),
    acct("4", "Accounts Payable (A/P)", "Accounts Payable", "AccountsPayable"),
    acct("5", "Undeposited Funds", "Other Current Asset", "UndepositedFunds"),
    acct("6", "Services", "Income", "ServiceFeeIncome"),
    acct("7", "Consulting", "Income", "ServiceFeeIncome", parent="6"),
    acct("8", "Job Materials", "Expense", "SuppliesMaterials"),
    acct("10", "Supplies", "Expense", "SuppliesMaterials", parent="8"),
    acct("12", "Office", "Expense", "OfficeGeneralAdministrativeExpenses"),
    acct("11", "Supplies", "Expense", "SuppliesMaterials", parent="12"),
    acct("14", "Expenses", "Expense", "OtherMiscellaneousServiceCost"),
    acct("15", "Sales Tax Agency Payable", "Other Current Liability", "GlobalTaxPayable"),
    acct("16", "Visa", "Credit Card", "CreditCard"),
    acct("17", "Discounts given", "Income", "DiscountsRefundsGiven"),
    acct("18", "Inventory Asset", "Other Current Asset", "Inventory"),
    acct("19", "Cost of Goods Sold", "Cost of Goods Sold", "SuppliesMaterialsCogs"),
    acct("20", "Opening Balance Equity", "Equity", "OpeningBalanceEquity"),
    acct("21", "Rent", "Expense", "RentOrLeaseOfBuildings", active=False),
]
for a in ACCOUNTS:
    if a.get("ParentRef"):
        parent = next(p for p in ACCOUNTS if p["Id"] == a["ParentRef"]["value"])
        a["FullyQualifiedName"] = f"{parent['FullyQualifiedName']}:{a['Name']}"

CUSTOMERS = [{"Id": "1", "DisplayName": "Acme Co", "FullyQualifiedName": "Acme Co", "CompanyName": "Acme Co",
              "Active": True, "Balance": 0}]
VENDORS = [{"Id": "1", "DisplayName": "Landlord LLC", "CompanyName": "Landlord LLC", "Active": True,
            "Vendor1099": True, "Balance": 0}]
ITEMS = [
    {"Id": "1", "Name": "Consulting", "FullyQualifiedName": "Consulting", "Type": "Service", "Active": True,
     "IncomeAccountRef": {"value": "7"}},
    {"Id": "2", "Name": "Widget", "FullyQualifiedName": "Widget", "Type": "Inventory", "Active": True,
     "IncomeAccountRef": {"value": "6"}, "ExpenseAccountRef": {"value": "19"}, "AssetAccountRef": {"value": "18"}},
]
TAX_AGENCIES = [{"Id": "1", "DisplayName": "Sales Tax Agency"}]
TAX_RATES = [{"Id": "1", "Name": "State", "AgencyRef": {"value": "1"}}]


def sales_line(item, acct_id, amount, qty=1):
    return {"DetailType": "SalesItemLineDetail", "Amount": amount, "Description": "",
            "SalesItemLineDetail": {"ItemRef": {"value": item, "name": "x"}, "ItemAccountRef": {"value": acct_id},
                                    "Qty": qty, "UnitPrice": amount / qty}}


INVOICES = [
    {"Id": "101", "DocNumber": "1001", "TxnDate": "2024-03-01", "DueDate": "2024-03-31",
     "CustomerRef": {"value": "1", "name": "Acme Co"}, "TotalAmt": 97.2,
     "Line": [sales_line("1", "7", 100.0, qty=2),
              {"DetailType": "SubTotalLineDetail", "Amount": 100.0},
              {"DetailType": "DiscountLineDetail", "Amount": 10.0,
               "DiscountLineDetail": {"DiscountAccountRef": {"value": "17"}}}],
     "TxnTaxDetail": {"TotalTax": 7.2, "TaxLine": [{"Amount": 7.2, "TaxLineDetail": {"TaxRateRef": {"value": "1"}}}]}},
    # The API body lost its item lines; only the journal report knows where it posted.
    {"Id": "102", "DocNumber": "1002", "TxnDate": "2024-03-05", "CustomerRef": {"value": "1"}, "TotalAmt": 50.0,
     "Line": [{"DetailType": "SubTotalLineDetail", "Amount": 50.0}]},
    # Inventory sale: QBO also posts cost of goods sold, which isn't on the invoice.
    {"Id": "103", "DocNumber": "1003", "TxnDate": "2024-04-01", "CustomerRef": {"value": "1"}, "TotalAmt": 30.0,
     "Line": [sales_line("2", "6", 30.0)]},
]
CREDIT_MEMOS = [{"Id": "201", "DocNumber": "CM1", "TxnDate": "2024-03-10", "CustomerRef": {"value": "1"},
                 "TotalAmt": 20.0, "Line": [sales_line("1", "7", 20.0)]}]
PAYMENTS = [
    {"Id": "301", "TxnDate": "2024-03-20", "CustomerRef": {"value": "1", "name": "Acme Co"}, "TotalAmt": 77.2,
     "Line": [{"Amount": 97.2, "LinkedTxn": [{"TxnId": "101", "TxnType": "Invoice"}]},
              {"Amount": 20.0, "LinkedTxn": [{"TxnId": "201", "TxnType": "CreditMemo"}]}]},
    {"Id": "302", "TxnDate": "2024-03-05", "CustomerRef": {"value": "1"}, "TotalAmt": 50.0,
     "DepositToAccountRef": {"value": "1"}, "PaymentRefNum": "CHK1",
     "Line": [{"Amount": 50.0, "LinkedTxn": [{"TxnId": "102", "TxnType": "Invoice"}]}]},
]
DEPOSITS = [{"Id": "401", "TxnDate": "2024-03-25", "DepositToAccountRef": {"value": "1"}, "TotalAmt": 77.2,
             "Line": [{"Amount": 77.2, "LinkedTxn": [{"TxnId": "301", "TxnType": "Payment"}]}]}]
BILLS = [{"Id": "501", "TxnDate": "2024-02-01", "DueDate": "2024-02-15", "VendorRef": {"value": "1", "name": "Landlord LLC"},
          "TotalAmt": 500.0, "Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 500.0,
                                       "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "21"}}}]}]
BILL_PAYMENTS = [{"Id": "601", "TxnDate": "2024-02-10", "VendorRef": {"value": "1", "name": "Landlord LLC"},
                  "PayType": "Check", "CheckPayment": {"BankAccountRef": {"value": "1"}}, "TotalAmt": 500.0,
                  "Line": [{"Amount": 500.0, "LinkedTxn": [{"TxnId": "501", "TxnType": "Bill"}]}]}]
PURCHASES = [
    {"Id": "701", "TxnDate": "2024-02-15", "PaymentType": "CreditCard", "AccountRef": {"value": "16"},
     "EntityRef": {"value": "1", "type": "Vendor", "name": "Landlord LLC"}, "TotalAmt": 40.0,
     "Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 40.0,
               "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "10"}}}]},
    {"Id": "702", "TxnDate": "2024-02-20", "PaymentType": "CreditCard", "Credit": True, "AccountRef": {"value": "16"},
     "TotalAmt": 15.0, "Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": 15.0,
                                 "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "10"}}}]},
]
TRANSFERS = [{"Id": "801", "TxnDate": "2024-02-28", "Amount": 100.0,
              "FromAccountRef": {"value": "1"}, "ToAccountRef": {"value": "16"}}]
JOURNALS = [{"Id": "901", "TxnDate": "2024-12-31", "Line": [
    {"DetailType": "JournalEntryLineDetail", "Amount": 50.0,
     "JournalEntryLineDetail": {"PostingType": "Debit", "AccountRef": {"value": "11"}}},
    {"DetailType": "JournalEntryLineDetail", "Amount": 50.0,
     "JournalEntryLineDetail": {"PostingType": "Credit", "AccountRef": {"value": "1"}}}]}]

# QBO's journal report: (date, type label, Id, [(account, debit, credit, name)]).
JOURNAL_REPORT = [
    ("2024-03-01", "Invoice", "101", [("3", 97.2, 0, "Acme Co"), ("7", 0, 100.0, ""), ("17", 10.0, 0, ""), ("15", 0, 7.2, "")]),
    ("2024-03-05", "Invoice", "102", [("3", 50.0, 0, "Acme Co"), ("6", 0, 50.0, "")]),
    ("2024-04-01", "Invoice", "103", [("3", 30.0, 0, "Acme Co"), ("6", 0, 30.0, ""), ("19", 12.0, 0, ""), ("18", 0, 12.0, "")]),
    # A transaction type the API doesn't expose. Dated June, in a later month file than the rest.
    ("2024-05-15", "Inventory Adjust", "1002", [("18", 5.0, 0, ""), ("20", 0, 5.0, "")]),
    ("2024-06-30", "Sales Tax Payment", "1001", [("15", 7.2, 0, ""), ("1", 0, 7.2, "")]),
]


def journal_report_month(entries):
    cols = ["Date", "Transaction Type", "Num", "Name", "Memo/Description", "Account", "Debit", "Credit"]
    rows = []
    for d, label, tid, lines in entries:
        for i, (acct_id, dr, cr, name) in enumerate(lines):
            rows.append({"type": "Data", "ColData": [
                {"value": d if i == 0 else "0-00-00"}, {"value": label if i == 0 else "", "id": tid},
                {"value": ""}, {"value": name}, {"value": ""}, {"value": "acct", "id": acct_id},
                {"value": f"{dr:.2f}" if dr else ""}, {"value": f"{cr:.2f}" if cr else ""}]})
    return {"Columns": {"Column": [{"ColTitle": c} for c in cols]}, "Rows": {"Row": rows}}


def write(root: Path, fiscal_start: str = "January", as_of: str = "2025-03-31") -> Path:
    snap = root / "snapshots" / "999" / "20250101T000000"
    (snap / "reports").mkdir(parents=True)
    files = {
        "Account": ACCOUNTS, "Customer": CUSTOMERS, "Vendor": VENDORS, "Item": ITEMS, "Employee": [],
        "TaxAgency": TAX_AGENCIES, "TaxRate": TAX_RATES, "Invoice": INVOICES, "CreditMemo": CREDIT_MEMOS,
        "Payment": PAYMENTS, "Deposit": DEPOSITS, "Bill": BILLS, "BillPayment": BILL_PAYMENTS,
        "Purchase": PURCHASES, "Transfer": TRANSFERS, "JournalEntry": JOURNALS, "SalesReceipt": [],
        "RefundReceipt": [], "VendorCredit": [], "CompanyInfo": [{"CompanyName": "Mini Co", "Country": "US"}],
    }
    for name, rows in files.items():
        (snap / f"{name}.json").write_text(json.dumps(rows))
    (snap / "Preferences.json").write_text(json.dumps({
        "CurrencyPrefs": {"HomeCurrency": {"value": "USD"}},
        "AccountingInfoPrefs": {"FirstMonthOfFiscalYear": fiscal_start}}))
    by_month: dict[str, list] = {}
    for e in JOURNAL_REPORT:
        by_month.setdefault(e[0][:7], []).append(e)
    reports = {}
    for month, entries in by_month.items():
        name = f"JournalReport_{month}"
        (snap / "reports" / f"{name}.json").write_text(json.dumps(journal_report_month(entries)))
        reports[name] = "x"
    (snap / "manifest.json").write_text(json.dumps({
        "realm_id": "999", "company": "Mini Co", "as_of": as_of, "first_txn_date": "2024-02-01",
        "entities": {}, "reports": reports, "errors": {}}))
    return snap
