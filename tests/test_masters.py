from datetime import date

import mini_company
from eat.migrate import plan as planmod
from eat.migrate.mapping.masters import abbreviation, fiscal_years
from eat.migrate.snapshot import Snapshot


def test_company_setup_uses_qbo_name_currency_and_first_fiscal_year(ops):
    args = ops["Company"].doc["args"]
    assert args["company_name"] == "Mini Co"
    assert args["currency"] == "USD"
    assert args["country"] == "United States"
    assert (args["fy_start_date"], args["fy_end_date"]) == ("2024-01-01", "2024-12-31")
    assert "FiscalYear:2025" in ops


def test_fiscal_years_follow_a_non_january_start(data_dir):
    snap = Snapshot(mini_company.write(data_dir, fiscal_start="July", as_of="2025-08-15"))
    assert fiscal_years(snap) == [(date(2023, 7, 1), date(2024, 6, 30)), (date(2024, 7, 1), date(2025, 6, 30)),
                                  (date(2025, 7, 1), date(2026, 6, 30))]
    labels = [op.key for op in planmod.build(snap).ops if op.doctype in ("Fiscal Year", "Period Closing Voucher")]
    # Only finished years are closed.
    assert labels == ["FiscalYear:2024-2025", "FiscalYear:2025-2026", "PCV:2023-2024", "PCV:2024-2025"]


def test_abbreviation():
    assert abbreviation("Sandbox Company US 391f") == "SCU3"
    assert abbreviation("!!!") == "CO"


def test_parent_with_own_postings_becomes_group_plus_other_leaf(ops):
    assert ops["Account:6"].doc["is_group"] == 1
    leaf = ops["Leaf:6"].doc
    assert leaf["account_name"] == "Services (Other)" and leaf["is_group"] == 0
    assert leaf["parent_account"] == {"$ref": "Account:6"}
    # QBO postings to the parent are stamped on the leaf.
    assert ops["Leaf:6"].qbo_ref == "Account:6"
    assert ops["Account:7"].doc["parent_account"] == {"$ref": "Account:6"}


def test_duplicate_names_are_disambiguated_by_parent_path(ops):
    names = {ops["Account:10"].doc["account_name"], ops["Account:11"].doc["account_name"]}
    assert names == {"Supplies (Job Materials)", "Supplies (Office)"}


def test_type_group_renamed_when_a_qbo_account_has_its_name(ops):
    assert ops["Group:Expense"].doc["account_name"] == "Expenses (Group)"
    assert ops["Account:14"].doc["account_name"] == "Expenses"


def test_account_types_needed_by_payments_and_reconciliation(ops):
    assert ops["Account:1"].doc["account_type"] == "Bank"
    assert ops["Account:5"].doc["account_type"] == "Cash"       # Undeposited Funds
    assert ops["Account:16"].doc["account_type"] == "Bank"      # credit card
    assert ops["Account:15"].doc["account_type"] == "Tax"
    assert ops["Account:3"].doc["account_type"] == "Receivable"
    assert ops["Account:4"].doc["account_type"] == "Payable"


def test_accounts_are_created_parents_first(plan):
    order = [op.key for op in plan.ops]
    assert order.index("Account:6") < order.index("Leaf:6") < order.index("Account:7")


def test_inactive_records_are_disabled_after_everything_else(plan):
    assert plan.ops[-1].key == "Disable:Account:21"
    assert plan.ops[-1].doc == {"target": {"$ref": "Account:21"}}


def test_parties_and_items(ops, plan):
    assert ops["Supplier:1"].doc["irs_1099"] == 1
    assert ops["Customer:1"].doc["customer_type"] == "Company"
    assert ops["Item:1"].doc["item_defaults"][0]["income_account"] == {"$ref": "Account:7"}
    assert any(u.qbo_ref == "Item:2" for u in plan.unmapped)  # inventory flagged, not dropped
