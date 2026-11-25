import json
from datetime import date

from eat.migrate.verify import Verifier, qbo_trial_balance
from fake_erp import FakeERP


def tb_report(rows):
    """A QBO TrialBalance report with nested sections, as the API returns it."""
    data = [{"ColData": [{"value": n, "id": i}, {"value": f"{d:.2f}" if d else ""}, {"value": f"{c:.2f}" if c else ""}]}
            for i, n, d, c in rows]
    return {"Rows": {"Row": [{"Rows": {"Row": data[:1]}}, *data[1:],
                             {"Summary": {"ColData": [{"value": "TOTAL"}]}}]}}


def test_qbo_trial_balance_reads_nested_rows_as_debit_minus_credit():
    rep = tb_report([("1", "Checking", 100.0, 0), ("6", "Services", 0, 60.0), ("2", "Retained Earnings", 0, 40.0)])
    assert qbo_trial_balance(rep) == {"1": 100.0, "6": -60.0, "2": -40.0}


def make_verifier(tmp_path, gl):
    erp = FakeERP()
    erp.docs = {
        "Account": {n: {"name": n, "root_type": rt, "is_group": 0, "qbo_ref": q, "company": "Mini Co"}
                    for n, rt, q in [("Checking - MC", "Asset", "Account:1"), ("Services - MC", "Income", "Account:6"),
                                     ("Retained Earnings - MC", "Equity", "Account:2")]},
        "Fiscal Year": {y: {"name": y, "year_start_date": f"{y}-01-01", "year_end_date": f"{y}-12-31"}
                        for y in ("2024", "2025")},
        "GL Entry": {str(i): {"name": str(i), "company": "Mini Co", "is_cancelled": 0, "party_type": None, "party": None,
                              **g} for i, g in enumerate(gl)},
    }
    (tmp_path / "journal.json").write_text("{}")
    (tmp_path / "plan.json").write_text(json.dumps({"company": "Mini Co"}))

    class Snap:
        accounts = {}
        manifest = {"reports": {}}
    return Verifier(erp, Snap(), tmp_path)


def gle(account, d, debit=0.0, credit=0.0, vt="Journal Entry"):
    return {"account": account, "posting_date": d, "debit": debit, "credit": credit, "voucher_type": vt}


def test_balances_follow_qbo_rules_across_a_year_end(tmp_path):
    v = make_verifier(tmp_path, [
        gle("Checking - MC", "2024-06-01", debit=100), gle("Services - MC", "2024-06-01", credit=100),
        # The 2024 closing, dated on the last day of the year.
        gle("Services - MC", "2024-12-31", debit=100, vt="Period Closing Voucher"),
        gle("Retained Earnings - MC", "2024-12-31", credit=100, vt="Period Closing Voucher"),
        gle("Checking - MC", "2025-02-01", debit=30), gle("Services - MC", "2025-02-01", credit=30),
    ])
    # At year-end QBO still shows the year's income, and nothing in Retained Earnings yet.
    assert v.erp_balances(date(2024, 12, 31)) == {"Checking - MC": 100.0, "Services - MC": -100.0}
    # A year later: income is year-to-date only; last year's sits in Retained Earnings.
    assert v.erp_balances(date(2025, 2, 28)) == {"Checking - MC": 130.0, "Services - MC": -30.0,
                                                  "Retained Earnings - MC": -100.0}


def test_compare_reports_differences_and_erpnext_only_balances(tmp_path):
    v = make_verifier(tmp_path, [gle("Checking - MC", "2024-06-01", debit=100), gle("Services - MC", "2024-06-01", credit=90),
                                 gle("Retained Earnings - MC", "2024-06-01", credit=10)])
    v.erp_for_qbo.pop("2")  # pretend Retained Earnings has no QBO counterpart
    diffs = v.compare(date(2024, 6, 30), {"1": 100.0, "6": -100.0})
    assert ("Services - MC", -100.0, -90.0) in [(e, q, x) for _, e, q, x in diffs]
    assert ("(ERPNext only)", "Retained Earnings - MC", 0.0, -10.0) in diffs
