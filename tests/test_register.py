"""The bank register and transaction view rules (frappe_app/agent_tools/agent_tools/register.py), no bench
needed: QuickBooks' names for what the migration recorded, payees from remarks, where an entry stands
against the bank, and the running balance."""

import pytest

from agent_tools import register as reg

CHECKING = {"account": "Checking - ANU", "root_type": "Asset", "account_type": "Bank"}
CARD = {"account": "Visa - ANU", "root_type": "Liability", "account_type": "Bank"}
FUEL = {"account": "Fuel - ANU", "root_type": "Expense", "account_type": ""}
SALES = {"account": "Sales - ANU", "root_type": "Income", "account_type": ""}
UNDEPOSITED = {"account": "Undeposited Funds - ANU", "root_type": "Asset", "account_type": "Cash"}


def rows(*pairs):
	return [{**acct, "amount": amount} for acct, amount in pairs]


@pytest.mark.parametrize("remark, want", [
	("QBO Check 1042 Cal Telephone: Phone service", {"kind": "Check", "number": "1042", "payee": "Cal Telephone", "memo": "Phone service"}),
	("QBO CreditCard 151 Chin's Gas and Oil", {"kind": "CreditCard", "number": "151", "payee": "Chin's Gas and Oil", "memo": None}),
	("QBO SalesReceipt S2403-SR Dylan Sollfrank", {"kind": "SalesReceipt", "number": "S2403-SR", "payee": "Dylan Sollfrank", "memo": None}),
	("QBO Deposit 4: Opening Balance", {"kind": "Deposit", "number": "4", "payee": None, "memo": "Opening Balance"}),
	("QBO Transfer 166", {"kind": "Transfer", "number": "166", "payee": None, "memo": None}),
	("QBO Journal Entry S-OPEN: Seed: owner capital", {"kind": "Journal Entry", "number": "S-OPEN", "payee": None, "memo": "Seed: owner capital"}),
	("QBO Sales Tax Payment 123 (from journal report)", {"kind": "Sales Tax Payment", "number": "123", "payee": None, "memo": None}),
	("POS DEBIT CORNER MARKET", {"kind": None, "number": None, "payee": None, "memo": "POS DEBIT CORNER MARKET"}),
	(None, {"kind": None, "number": None, "payee": None, "memo": None}),
])
def test_parse_remark(remark, want):
	assert reg.parse_remark(remark) == want


def test_clean_memo_drops_erpnext_reference_lines_and_repeats():
	assert reg.clean_memo("Lantern Cafe\nReference #LANTERN dated 12-31-2026", "Lantern Cafe", "No Remarks") == "Lantern Cafe"
	assert reg.clean_memo(None, "") is None


@pytest.mark.parametrize("value, want", [("1042", "1042"), ("S2412-PH", "S2412-PH"), ("ACH CREDIT PAYMENT", None),
										 ("Mobile deposit", None), ("AGENT TEST COFFEE c93a085b", None), (None, None)])
def test_doc_number_keeps_real_numbers_only(value, want):
	assert reg.doc_number(value) == want


@pytest.mark.parametrize("qbo_ref, remark, ledger, want", [
	("Purchase:1", "QBO Check 7 Cal Telephone", rows((CHECKING, -79.55), (FUEL, 79.55)), "Check"),
	("Purchase:2", "QBO Cash 8 Robertson", rows((CHECKING, -250), (FUEL, 250)), "Expense"),
	("Purchase:3", "QBO CreditCard 151 Chin's", rows((CARD, -40), (FUEL, 40)), "Credit Card Expense"),
	("Purchase:4", "QBO CreditCard 152 Chin's", rows((CARD, 12), (FUEL, -12)), "Credit Card Credit"),
	("Transfer:5", "QBO Transfer 5", rows((CARD, 300), (CHECKING, -300)), "Credit Card Payment"),
	("Transfer:6", "QBO Transfer 6", rows((CHECKING, 300), ({**CHECKING, "account": "Savings - ANU"}, -300)), "Transfer"),
	("Deposit:7", "QBO Deposit 7", rows((CHECKING, 400), (UNDEPOSITED, -400)), "Deposit"),
	("GL:Inventory Adjust:110", "QBO Inventory Adjust 110 (from journal report)", [], "Inventory Adjust"),
	("BillPayment:9", None, [], "Bill Payment"),
])
def test_kind_of_a_migrated_entry(qbo_ref, remark, ledger, want):
	assert reg.kind_of("Journal Entry", qbo_ref, remark, ledger) == want


@pytest.mark.parametrize("ledger, want", [
	(rows((CHECKING, -42.5), (FUEL, 42.5)), "Expense"),
	(rows((CARD, -42.5), (FUEL, 42.5)), "Credit Card Expense"),
	(rows((CHECKING, 100), (SALES, -100)), "Deposit"),
	(rows((CARD, 15), (FUEL, -15)), "Credit Card Credit"),
	(rows((CARD, 500), (CHECKING, -500)), "Credit Card Payment"),
	(rows((FUEL, 10), (SALES, -10)), "Journal Entry"),
])
def test_kind_of_a_journal_entry_from_its_accounts(ledger, want):
	assert reg.kind_of("Journal Entry", None, None, ledger) == want


def test_kind_of_other_vouchers():
	assert reg.kind_of("Sales Invoice") == "Invoice"
	assert reg.kind_of("Sales Invoice", is_return=True) == "Credit Memo"
	assert reg.kind_of("Purchase Invoice") == "Bill"
	assert reg.kind_of("Payment Entry", payment_type="Receive", party_type="Customer") == "Payment"
	assert reg.kind_of("Payment Entry", payment_type="Pay", party_type="Supplier") == "Bill Payment"
	assert reg.kind_of("Payment Entry", payment_type="Internal Transfer",
					   rows=rows((CARD, 300), (CHECKING, -300))) == "Credit Card Payment"
	assert reg.kind_of("Period Closing Voucher") == "Period Closing Voucher"


def test_books_status():
	assert reg.books_status(["Reconciled"]) == reg.RECONCILED
	assert reg.books_status(["Reconciled", "Unreconciled"]) == reg.MATCHED
	assert reg.books_status([], cleared=True) == reg.MATCHED
	assert reg.books_status([], posting_date="2026-03-01", feed_start="2026-01-01") == reg.UNMATCHED
	assert reg.books_status([], posting_date="2025-03-01", feed_start="2026-01-01") == reg.RECORDED
	assert reg.books_status([], posting_date="2026-03-01", feed_start=None) == reg.RECORDED


def test_line_status():
	assert reg.line_status("Proposed", pending=True) == reg.PENDING
	assert reg.line_status("Needs Person", pending=False) == reg.NEEDS_PERSON
	assert reg.line_status("Not Examined", pending=False) == reg.TO_REVIEW


def test_spent_and_received():
	assert reg.spent_received(-42.5) == (42.5, None)
	assert reg.spent_received(100) == (None, 100)


def ledger_rows():
	return reg.order([
		{"in_books": 0, "date": "2026-03-02", "amount": -9.0, "seq": "b"},
		{"in_books": 1, "date": "2026-03-02", "amount": -40.0, "seq": "a"},
		{"in_books": 1, "date": "2026-03-01", "amount": 100.0, "seq": "z"},
	])


def test_running_balance_of_a_bank_account_skips_bank_lines():
	rows_ = ledger_rows()
	assert [r["date"] for r in rows_] == ["2026-03-01", "2026-03-02", "2026-03-02"]
	assert rows_[2]["in_books"] == 0  # a bank line after the day's books rows
	assert reg.with_balances(rows_, opening=50.0, liability=False) == 110.0
	assert [r["balance"] for r in rows_] == [150.0, 110.0, None]


def test_running_balance_of_a_card_is_what_is_owed():
	rows_ = ledger_rows()
	# Owed 50 to start (a credit balance, -50 in debit terms); a 100 payment, then a 40 charge.
	assert reg.with_balances(rows_, opening=-50.0, liability=True) == -10.0
	assert [r["balance"] for r in rows_] == [-50.0, -10.0, None]


@pytest.mark.parametrize("search, hit", [
	("telephone", True), ("cal phone", True), ("79.55", True), ("$79.55", True), ("80.00", False),
	("1042", True), ("fuel", False), ("", True),
])
def test_search(search, hit):
	row = {"payee": "Cal Telephone", "category": "Telephone", "memo": "Phone service", "kind": "Check",
		   "number": "1042", "spent": 79.55, "received": None}
	assert reg.matches(row, search) is hit


def test_status_filter():
	assert reg.wanted({"status": reg.RECORDED}, "books")
	assert not reg.wanted({"status": reg.PENDING}, "books")
	assert reg.wanted({"status": reg.NEEDS_PERSON}, "bank")
	assert reg.wanted({"status": reg.UNMATCHED}, "open")
	assert not reg.wanted({"status": reg.RECONCILED}, "open")
	assert reg.wanted({"status": reg.MATCHED}, "matched") and reg.wanted({"status": reg.MATCHED}, None)
