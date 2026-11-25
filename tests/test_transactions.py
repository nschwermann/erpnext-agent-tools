import pytest

R = lambda key: {"$ref": key}  # noqa: E731


def je_totals(op):
    rows = op.doc["accounts"]
    return round(sum(r["debit_in_account_currency"] for r in rows), 2), round(sum(r["credit_in_account_currency"] for r in rows), 2)


def invoice_total(op):
    items = sum(i["qty"] * i["rate"] for i in op.doc["items"])
    taxes = sum(t.get("tax_amount", 0) for t in op.doc.get("taxes", []))
    return round(items + taxes, 2)


def test_every_journal_entry_balances(plan):
    jes = [op for op in plan.ops if op.doctype == "Journal Entry"]
    assert jes
    for op in jes:
        dr, cr = je_totals(op)
        assert dr == cr and dr > 0, op.key


def test_invoice_with_discount_and_tax_totals_to_qbo(ops):
    op = ops["SalesInvoice:Invoice:101"]
    assert invoice_total(op) == 97.2
    taxes = {t["account_head"]["$ref"]: t["tax_amount"] for t in op.doc["taxes"]}
    assert taxes == {"Account:17": -10.0, "Account:15": 7.2}  # discount as a negative charge
    assert op.doc["items"][0]["income_account"] == R("Account:7")
    assert op.doc["items"][0]["item_code"] == R("Item:1")
    assert op.doc["disable_rounded_total"] == 1


def test_invoice_missing_lines_is_rebuilt_from_journal_report(ops, plan):
    op = ops["SalesInvoice:Invoice:102"]
    assert invoice_total(op) == 50.0
    assert op.doc["items"][0]["income_account"] == R("Leaf:6")  # parent account's own postings
    assert any(u.qbo_ref == "Invoice:102" for u in plan.unmapped)


def test_credit_memo_is_a_return(ops):
    op = ops["SalesInvoice:CreditMemo:201"]
    assert op.doc["is_return"] == 1
    assert invoice_total(op) == -20.0


def test_credit_applied_in_payment_knocks_off_invoice_then_payment_takes_the_rest(ops):
    knock = ops["JE:Apply:Payment:301"].doc["accounts"]
    assert {(r.get("reference_name", {}).get("$ref"), r["debit_in_account_currency"], r["credit_in_account_currency"])
            for r in knock} == {("SalesInvoice:CreditMemo:201", 20.0, 0), ("SalesInvoice:Invoice:101", 0, 20.0)}
    pe = ops["PE:Payment:301"].doc
    assert pe["paid_amount"] == 77.2
    assert pe["paid_to"] == R("Account:5")  # no deposit account -> Undeposited Funds
    assert [(r["reference_name"]["$ref"], r["allocated_amount"]) for r in pe["references"]] == [("SalesInvoice:Invoice:101", 77.2)]


def test_same_day_invoice_is_created_before_its_payment(plan):
    order = [op.key for op in plan.ops]
    assert order.index("SalesInvoice:Invoice:102") < order.index("PE:Payment:302")


def test_deposit_moves_undeposited_funds_to_the_bank(ops):
    rows = {(r["account"]["$ref"], r["debit_in_account_currency"], r["credit_in_account_currency"])
            for r in ops["JE:Deposit:401"].doc["accounts"]}
    assert rows == {("Account:1", 77.2, 0), ("Account:5", 0, 77.2)}


def test_bill_and_payment(ops):
    pi = ops["PurchaseInvoice:Bill:501"].doc
    assert pi["items"][0]["expense_account"] == R("Account:21") and pi["credit_to"] == R("Account:4")
    pe = ops["PE:BillPayment:601"].doc
    assert pe["payment_type"] == "Pay" and pe["paid_from"] == R("Account:1")
    assert pe["references"][0]["reference_name"] == R("PurchaseInvoice:Bill:501")


@pytest.mark.parametrize("key,card_side,expense_side", [
    ("JE:Purchase:701", ("credit", 40.0), ("debit", 40.0)),   # a charge
    ("JE:Purchase:702", ("debit", 15.0), ("credit", 15.0)),   # a card refund reverses it
])
def test_card_charge_and_refund(ops, key, card_side, expense_side):
    rows = {r["account"]["$ref"]: r for r in ops[key].doc["accounts"]}
    assert rows["Account:16"][f"{card_side[0]}_in_account_currency"] == card_side[1]
    assert rows["Account:10"][f"{expense_side[0]}_in_account_currency"] == expense_side[1]


def test_party_only_on_receivable_and_payable_rows(ops):
    for r in ops["JE:Purchase:701"].doc["accounts"]:
        assert "party" not in r  # ERPNext rejects a party on a card or expense row
    assert all(r["party"] == R("Customer:1") for r in ops["JE:Apply:Payment:301"].doc["accounts"])


def test_cost_of_goods_sold_behind_inventory_sale_becomes_residual_entry(ops):
    rows = {(r["account"]["$ref"], r["debit_in_account_currency"], r["credit_in_account_currency"])
            for r in ops["JE:Residual:Invoice:103"].doc["accounts"]}
    assert rows == {("Account:19", 12.0, 0), ("Account:18", 0, 12.0)}


def test_transaction_invisible_to_api_comes_from_journal_report_with_its_own_date(ops):
    # Regression: these once all took the date of the last journal-report transaction.
    op = ops["JE:GL:Sales Tax Payment:1001"]
    assert op.doc["posting_date"] == "2024-06-30"
    assert je_totals(op) == (7.2, 7.2)
    assert ops["JE:GL:Inventory Adjust:1002"].doc["posting_date"] == "2024-05-15"


def test_year_end_closing_into_retained_earnings(ops, plan):
    pcv = ops["PCV:2024"].doc
    assert pcv["closing_account_head"] == R("Account:2")
    assert (pcv["period_start_date"], pcv["period_end_date"]) == ("2024-01-01", "2024-12-31")
    assert "PCV:2025" not in ops  # 2025 isn't over at the snapshot date
    order = [op.key for op in plan.ops]
    assert order.index("JE:JournalEntry:901") < order.index("PCV:2024")


def test_every_reference_points_at_an_earlier_op(plan):
    seen = set()

    def refs(v):
        if isinstance(v, dict):
            if "$ref" in v:
                yield v["$ref"]
            for x in v.values():
                yield from refs(x)
        elif isinstance(v, list):
            for x in v:
                yield from refs(x)

    for op in plan.ops:
        for r in refs(op.doc):
            assert r in seen, f"{op.key} references {r} before it exists"
        seen.add(op.key)
