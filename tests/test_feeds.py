"""Bank feed routing (frappe_app/agent_tools/agent_tools/feeds.py), no bench needed.

One login, two companies: a business card and a personal card under one bank login."""

import pytest

from agent_tools import feeds
from agent_tools.feeds import HOLD, IMPORT, SKIP

BUSINESS = {"plaid_account_id": "acc-biz", "company": "Anumatech", "ledger": "BizCard Card 1111 - ANU",
			"bank_account": "BizCard 1111 - Example Bank", "import_from": "2026-01-01"}
PERSONAL = {"plaid_account_id": "acc-per", "company": "Personal", "ledger": "HomeCard 2222 - PER",
			"bank_account": "HomeCard 2222 - Example Bank", "import_from": None}
NEW_CARD = {"plaid_account_id": "acc-new", "company": None, "ledger": None, "bank_account": None}


def txn(account_id, amount, date="2026-03-04", **kw):
	return {"transaction_id": f"t-{account_id}-{date}-{amount}", "account_id": account_id, "amount": amount,
			"date": date, "name": "AMAZON WEB SERVICES", "merchant_name": "Amazon Web Services", "pending": False, **kw}


def routed(lines, rows):
	"""Where each line goes: {bank_account: [transaction_id]}, plus what was held or skipped."""
	by_id = {r["plaid_account_id"]: r for r in rows}
	out = {}
	for t in lines:
		row = by_id.get(t["account_id"])
		action, _ = feeds.route(t, row)
		out.setdefault(row["bank_account"] if action == IMPORT else action, []).append(t["transaction_id"])
	return out


def test_a_mixed_login_routes_each_card_to_its_own_company():
	lines = [txn("acc-biz", 49.99), txn("acc-per", 12.50), txn("acc-biz", -500, "2026-03-05")]
	out = routed(lines, [BUSINESS, PERSONAL])
	assert out == {
		"BizCard 1111 - Example Bank": [lines[0]["transaction_id"], lines[2]["transaction_id"]],
		"HomeCard 2222 - Example Bank": [lines[1]["transaction_id"]],
	}


def test_an_unassigned_account_imports_nothing():
	lines = [txn("acc-new", 20), txn("acc-new", 30, "2026-02-01")]
	assert routed(lines, [BUSINESS, PERSONAL, NEW_CARD]) == {HOLD: [t["transaction_id"] for t in lines]}


def test_an_account_the_connection_never_listed_is_held_not_defaulted():
	assert feeds.route(txn("acc-unknown", 5), None)[0] == HOLD


def test_a_company_alone_is_not_an_assignment():
	half = {**NEW_CARD, "company": "Personal"}
	assert feeds.account_status(half) == feeds.UNASSIGNED
	assert feeds.route(txn("acc-new", 5), half)[0] == HOLD


@pytest.mark.parametrize("row", [{**BUSINESS, "ignore": 1}, {**BUSINESS, "status": feeds.NOT_SHARED}])
def test_ignored_or_unshared_accounts_import_nothing(row):
	assert feeds.route(txn("acc-biz", 5), row)[0] == SKIP


def test_business_lines_before_the_start_date_are_skipped():
	assert feeds.route(txn("acc-biz", 5, "2025-12-31"), BUSINESS) == (SKIP, "before 2026-01-01")
	assert feeds.route(txn("acc-biz", 5, "2026-01-01"), BUSINESS)[0] == IMPORT
	assert feeds.route(txn("acc-per", 5, "2024-12-01"), PERSONAL)[0] == IMPORT  # personal: the whole history


def test_pending_lines_wait_for_the_posted_one():
	assert feeds.route(txn("acc-biz", 5, pending=True), BUSINESS)[0] == SKIP


def test_plaid_signs_become_withdrawals_and_deposits():
	charge = feeds.bank_line(txn("acc-biz", 49.99), "BA")
	payment = feeds.bank_line(txn("acc-biz", -500), "BA")
	assert charge["withdrawal"] == 49.99 and "deposit" not in charge
	assert payment["deposit"] == 500 and "withdrawal" not in payment
	assert charge["transaction_id"] == "t-acc-biz-2026-03-04-49.99"
	assert charge["bank_party_name"] == "Amazon Web Services" and charge["docstatus"] == 1


def test_bank_text_loses_its_html_and_keeps_everything_else():
	"""Lines are inserted submitted, past Frappe's XSS filter: the bank's text is cleaned here."""
	line = feeds.bank_line(txn("acc-biz", 12.5, name='SQ *CAFE<img src=x onerror="alert(1)"> #123 <b>NYC</b>',
							   merchant_name="<script>alert(1)</script>Cafe", check_number="1001>",
							   payment_channel="in store<"), "BA")
	assert line["description"] == "SQ *CAFE #123 NYC"
	assert line["bank_party_name"] == "alert(1)Cafe"
	assert (line["reference_number"], line["transaction_type"]) == ("1001", "in store")
	assert not any(c in str(v) for v in line.values() for c in "<>")
	# Text without markup is left exactly as the bank sent it, so bank rules still match it.
	plain = "POS DEBIT 11/03 AMZN Mktp US*2K4 & Co. (WA) -- 50% off; 'x' \"y\""
	assert feeds.bank_line(txn("acc-biz", 1, name=plain), "BA")["description"] == plain
	assert feeds.plain_text("a < b and c > d") == "a  b and c  d"
	assert feeds.plain_text(None) is None and feeds.plain_text(5) == 5


def test_a_modified_line_counts_as_changed_only_when_date_or_amount_moved():
	old = {"date": "2026-03-04", "withdrawal": 49.99, "deposit": 0, "bank_account": "BA"}
	assert not feeds.changed(old, txn("acc-biz", 49.99, name="AWS renamed"))
	assert feeds.changed(old, txn("acc-biz", 51.37))
	assert feeds.changed(old, txn("acc-biz", 49.99, "2026-03-05"))


def test_multi_item_link_results_are_read_from_every_session():
	resp = {"link_sessions": [
		{"results": {"item_add_results": [
			{"public_token": "p1", "institution": {"name": "Example Bank", "institution_id": "ins_128026"}},
			{"public_token": "p2", "institution": {"name": "American Express", "institution_id": "ins_10"}}]}},
		{"on_success": {"public_token": "p1"}},
		{"results": {"item_add_results": [{"public_token": "p3"}]}},
	]}
	got = feeds.link_results(resp)
	assert [g["public_token"] for g in got] == ["p1", "p2", "p3"]
	assert got[1]["institution"]["name"] == "American Express"
	assert feeds.link_results({}) == []


@pytest.mark.parametrize("raw,want", [
	("(415) 555-0123", "+14155550123"), ("415.555.0123", "+14155550123"), ("1 415 555 0123", "+14155550123"),
	("+44 20 7946 0958", "+442079460958"), ("555-0123", None), ("", None), (None, None),
])
def test_phone_numbers_are_normalized_for_plaid(raw, want):
	assert feeds.e164(raw) == want


def test_the_default_start_is_the_day_after_the_frozen_date():
	assert feeds.default_start("2025-12-31") == "2026-01-01"
	assert feeds.default_start(None) is None


def test_new_ledgers_are_named_after_the_card():
	assert feeds.ledger_name({"name": "Biz Rewards", "mask": "1111"}) == "Biz Rewards 1111"
	assert feeds.ledger_name({"name": "Card ...1111", "mask": "1111"}) == "Card ...1111"


# -- balances, loans, holdings -------------------------------------------------------------

def test_a_balance_only_account_imports_no_lines():
	row = {**PERSONAL, "ledger": None, "bank_account": None, "balance_only": 1}
	assert feeds.account_status(row) == feeds.BALANCE_ONLY
	assert feeds.route(txn("acc-per", 5), row)[0] == SKIP
	assert feeds.account_status({**row, "company": None}) == feeds.UNASSIGNED  # still needs a company


def test_debts_count_against_net_worth():
	assert feeds.signed_balance("loan", 250000.00) == -250000.00
	assert feeds.signed_balance("credit", 150.00) == -150.00
	assert feeds.signed_balance("investment", 100000.00) == 100000.00
	assert feeds.signed_balance("depository", 5000.00) == 5000.00
	assert feeds.signed_balance("loan", None) is None
	assert [feeds.category({"type": t}) for t in ("depository", "credit", "loan", "investment")] == \
		["Cash", "Credit Card", "Loan", "Investment"]


def test_payment_details_are_read_from_every_kind_of_liability():
	resp = {"liabilities": {
		"credit": [{"account_id": "card", "minimum_payment_amount": 40, "next_payment_due_date": "2026-12-20",
					"last_payment_amount": 400, "last_payment_date": "2026-11-20",
					"aprs": [{"apr_type": "cash_apr", "apr_percentage": 26.24}, {"apr_type": "purchase_apr", "apr_percentage": 21.99}]}],
		"mortgage": [{"account_id": "home", "next_monthly_payment": 1800.00, "next_payment_due_date": "2026-12-01",
					  "interest_rate": {"percentage": 3.25, "type": "fixed"}, "last_payment_amount": 1800.00}],
		"student": None,
	}}
	got = feeds.liabilities_by_account(resp)
	assert got["card"]["minimum_payment"] == 40 and got["card"]["interest_rate"] == 21.99
	assert got["home"]["minimum_payment"] == 1800.00 and got["home"]["interest_rate"] == 3.25
	assert got["home"]["next_payment_due"] == "2026-12-01" and got["home"]["payment_source"] == "Plaid"


def test_a_loan_payment_is_estimated_from_its_payments_when_plaid_has_none():
	txns = [{"amount": -400.00, "date": "2026-09-30"}, {"amount": -400.00, "date": "2026-10-30"},
			{"amount": 12.0, "date": "2026-10-31"}]  # interest charged: not a payment
	got = feeds.estimate_payment(txns)
	assert got["minimum_payment"] == 400.00 and got["next_payment_due"] == "2026-11-30"
	assert got["payment_source"] == "Estimated from payments"
	assert feeds.estimate_payment([{"amount": -100, "date": "2026-01-31"}])["next_payment_due"] == "2026-02-28"
	assert feeds.estimate_payment([]) is None


def test_a_mortgage_payment_is_what_leaves_the_account_not_plaids_principal_and_interest():
	seen = {"amount": 1987.65, "account": "Example Checking 1111"}
	amount, source, note = feeds.loan_payment(1210.37, 1210.37, seen, "Plaid")
	assert (amount, source) == (1987.65, "Your monthly payments from Example Checking 1111")
	assert "1,210.37" in note
	# Nothing seen in Money: Plaid's last payment, when it is the larger one.
	assert feeds.loan_payment(1210.37, 1987.65, None, "Plaid")[:2] == (1987.65, "Plaid's last payment")
	# Plaid's figure stands when nothing larger is known, or what was seen is smaller (an extra payment once).
	assert feeds.loan_payment(1210.37, 1210.37, None, "Plaid") == (1210.37, "Plaid", None)
	assert feeds.loan_payment(1800.00, 0, {"amount": 900.00}, "Plaid") == (1800.00, "Plaid", None)
	assert feeds.loan_payment(None, None, {"amount": 400.0}, None)[0] == 400.0  # a loan Plaid has no details for
	assert feeds.loan_payment(None, None, None, None) == (None, None, None)


def test_holdings_join_their_security():
	resp = {"holdings": [{"account_id": "ira", "security_id": "s1", "quantity": 10, "institution_price": 500.0,
						  "institution_value": 5000.0, "cost_basis": 4000.0, "institution_price_as_of": "2026-11-27"}],
			"securities": [{"security_id": "s1", "name": "Vanguard Total Stock Market ETF", "ticker_symbol": "VTI", "type": "etf"}]}
	[h] = feeds.holdings(resp)
	assert (h["security"], h["ticker"], h["value"], h["gain"]) == ("Vanguard Total Stock Market ETF", "VTI", 5000.0, 1000.0)


def test_each_bank_is_asked_only_for_what_its_accounts_can_use():
	card, mortgage = {"type": "credit", "subtype": "credit card"}, {"type": "loan", "subtype": "mortgage"}
	car, ira = {"type": "loan", "subtype": "loan"}, {"type": "investment", "subtype": "sep ira"}
	assert feeds.products_needed([car]) == []  # some lenders: Plaid has no payment details for a car loan
	assert feeds.products_needed([mortgage]) == ["liabilities"]
	assert feeds.products_needed([card, ira, car]) == ["liabilities", "investments"]
	assert feeds.products_needed([{"type": "depository", "subtype": "checking"}, ira]) == ["investments"]
	assert feeds.has_payment_details("loan", "student") and not feeds.has_payment_details("loan", "auto")


def test_a_sale_comes_back_with_its_proceeds_positive():
	resp = {"securities": [{"security_id": "s1", "name": "Vanguard Total Stock", "ticker_symbol": "VTI"}],
			"investment_transactions": [
				{"account_id": "a", "date": "2026-01-12", "type": "cash", "subtype": "withdrawal", "name": "Withdrawal", "amount": 7500.00},
				{"account_id": "a", "date": "2026-01-09", "type": "sell", "subtype": "sell", "security_id": "s1", "quantity": -30,
				 "price": 250.00, "fees": 0, "amount": -7500.00}]}
	rows = feeds.investment_trades(resp)
	assert [(r["date"], r["type"], r["ticker"], r["amount"]) for r in rows] == \
		[("2026-01-09", "sell", "VTI", 7500.00), ("2026-01-12", "cash", None, -7500.00)]
