"""The bookkeeping behind agent proposals (frappe_app/agent_tools/agent_tools/logic.py), no bench needed."""

import pytest

from agent_tools import logic
from agent_tools.logic import ProposalError

WITHDRAWAL = {"withdrawal": 42.5, "deposit": 0, "unallocated_amount": 42.5, "bank_account": "Checking",
              "date": "2026-11-20", "description": "CORNER COFFEE"}
DEPOSIT = {**WITHDRAWAL, "withdrawal": 0, "deposit": 100, "unallocated_amount": 100}


def sides(rows):
    return [(r["account"], r.get("debit", 0), r.get("credit", 0)) for r in rows]


def test_withdrawal_credits_the_bank_and_debits_the_category():
    rows = logic.bank_entry_rows(dict(WITHDRAWAL), "Checking - MC", [{"account": "Meals - MC"}])
    assert sides(rows) == [("Checking - MC", 0, 42.5), ("Meals - MC", 42.5, 0)]
    assert rows[0]["bank_account"] == "Checking"


def test_deposit_debits_the_bank_and_splits_the_credit():
    rows = logic.bank_entry_rows(dict(DEPOSIT), "Checking - MC", [
        {"account": "Sales - MC", "amount": 70}, {"account": "Debtors - MC", "amount": 30, "party_type": "Customer", "party": "Acme"}])
    assert sides(rows) == [("Checking - MC", 100, 0), ("Sales - MC", 0, 70), ("Debtors - MC", 0, 30)]
    assert rows[2]["party"] == "Acme"


def test_partly_reconciled_transaction_uses_what_is_left():
    rows = logic.bank_entry_rows({**WITHDRAWAL, "unallocated_amount": 12.5}, "Checking - MC", [{"account": "Meals - MC"}])
    assert rows[1]["debit"] == 12.5


@pytest.mark.parametrize("txn, splits, message", [
    ({**WITHDRAWAL, "unallocated_amount": 0}, [{"account": "Meals - MC"}], "already fully reconciled"),
    (WITHDRAWAL, [{"account": "Meals - MC", "amount": 40}], "Splits total 40.00"),
    (WITHDRAWAL, [{"account": "Debtors - MC", "party": "Acme"}], "party_type"),
    (WITHDRAWAL, [{"amount": 42.5}], "needs an account"),
])
def test_bad_categorizations_are_refused(txn, splits, message):
    with pytest.raises(ProposalError, match=message):
        logic.bank_entry_rows(dict(txn), "Checking - MC", splits)


def test_splits_from_one_account_or_many():
    assert logic.splits_from({"account": "A", "party_type": "Supplier", "party": "S", "ignored": 1}) == [
        {"account": "A", "party_type": "Supplier", "party": "S"}]
    assert logic.splits_from({"splits": [{"account": "A", "amount": 1}]}) == [{"account": "A", "amount": 1}]
    with pytest.raises(ProposalError):
        logic.splits_from({})


@pytest.mark.parametrize("rows, message", [
    ([{"account": "A", "debit": 10}], "at least two"),
    ([{"account": "A", "debit": 10}, {"account": "B", "credit": 9.99}], "don't balance"),
    ([{"account": "A", "debit": 10, "credit": 10}, {"account": "B", "credit": 0}], "either a debit or a credit"),
    ([{"account": "A", "debit": -5}, {"account": "B", "credit": -5}], "not negative"),
])
def test_unbalanced_journals_are_refused(rows, message):
    with pytest.raises(ProposalError, match=message):
        logic.check_balanced(rows)


def test_rounding_to_the_cent_balances():
    logic.check_balanced([{"account": "A", "debit": 0.1}, {"account": "A2", "debit": 0.2}, {"account": "B", "credit": 0.3}])


def test_previews_say_what_will_post():
    rows = logic.bank_entry_rows(dict(WITHDRAWAL), "Checking - MC", [{"account": "Meals - MC"}])
    text = logic.describe_rows(rows)
    assert "Checking - MC  Cr        42.50" in text and "Meals - MC     Dr        42.50" in text
    assert logic.describe_bank_transaction(WITHDRAWAL) == "Withdrawal of 42.50 on 2026-11-20: CORNER COFFEE"


@pytest.mark.parametrize("description, expected", [
    ("CHINS GAS AND OIL #4471 SAN MATEO CA", ["CHINS", "GAS", "OIL", "SAN", "MATEO"]),
    ("POS DEBIT HICKS HARDWARE", ["HICKS", "HARDWARE"]),
    ("Chin's Gas and Oil", ["CHINS", "GAS", "OIL"]),
    ("PG&E WEB ONLINE BILL PAY", ["PGE"]),
    ("JOHNSON & JOHNSON", ["JOHNSON"]),
    ("CHECK 1052", []),
])
def test_payee_tokens(description, expected):
    assert logic.tokens(description) == expected


# -- payees and the evidence score ---------------------------------------------------

def test_payee_keys_strip_the_qbo_prefix():
    assert logic.payee_key("QBO Check 75 Hicks Hardware") == "HICKS HARDWARE"
    assert logic.payee_key("Chin's Gas and Oil") == "CHINS GAS OIL"


@pytest.mark.parametrize("description, strength", [
    ("CHINS GAS AND OIL #2231 BELMONT CA", 1.0),   # every payee word present
    ("CHINS GAS STATION", 0.67),                     # two of three
    ("PGE GAS AND ELECTRIC AUTOPAY", 0.0),           # one shared word is not evidence
])
def test_payee_strength(description, strength):
    assert logic.payee_strength("CHINS GAS OIL", logic.tokens(description)) == strength


def test_same_evidence_same_score():
    args = (30, 31, 1.0, -61.80, [40.0, 86.5, 120.0], 24)
    assert logic.score_categorization(*args) == logic.score_categorization(*args) == (94, ["30 of 31 past uses"])


@pytest.mark.parametrize("args, score, reason", [
    ((4, 7, 1.0, 89.2, [50.0, 100.0], 10), 56, "4 of 7 past uses"),
    ((1, 1, 1.0, 20.0, [20.0], 10), 60, "used once before"),
    ((3, 3, 1.0, 27.4, [11.0, 14.0, 16.5], 10), 68, "amount outside the usual range"),
    ((9, 9, 0.67, 20.0, [20.0], 10), 77, "payee only partly matches"),
    ((0, 0, 0.0, 10.0, [], None), 0, "no history for this payee"),
])
def test_categorization_score(args, score, reason):
    got, reasons = logic.score_categorization(*args)
    assert got == score and reason in reasons


def test_a_different_check_number_holds_a_match():
    score, reasons = logic.score_match("1052", "11", True, 1, 2)
    assert score == 35 and logic.tier(score) == "Hold"
    assert logic.score_match("1052", "1052", False, 1, 2)[0] == 97
    assert logic.score_match("", "", False, 2, 2)[0] == 30  # two vouchers for the amount, nothing else


def test_flags_only_lower_the_tier():
    assert logic.tier(94, [], 31) == "Bulk"
    assert logic.tier(94, ["amount_unusual"], 31) == "Review"
    assert logic.tier(94, ["possible_duplicate"], 31) == "Hold"
    assert logic.tier(94, [], 4) == "Review"  # too little history for Bulk
    assert logic.tier(40, ["amount_unusual"]) == "Hold"


@pytest.mark.parametrize("description, kind, named", [
    ("MASTERCARD ONLINE PMT", "card payment", ["Mastercard - MC"]),
    ("AMEX EPAYMENT ACH PMT", "card payment", []),                    # no Amex account: a person decides
    ("ONLINE TRANSFER TO SAVINGS XXXX4410", "transfer", ["Savings - MC"]),
    ("PAYMENT THANK YOU", "card payment", []),
    ("CHINS GAS AND OIL", None, []),
])
def test_transfers_and_card_payments(description, kind, named):
    own = {"Mastercard - MC": "Mastercard", "Visa - MC": "Visa", "Savings - MC": "Savings", "Checking - MC": "Checking"}
    assert logic.looks_like_transfer(description) == kind
    assert logic.named_accounts(description, own) == named


def test_transfer_scores():
    assert logic.score_transfer(1, False)[0] == 97
    assert logic.score_transfer(0, True)[0] == 80
    assert logic.score_transfer(2, True)[0] == 60
