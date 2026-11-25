import json

import pytest

from eat.migrate import plan as planmod
from eat.migrate.apply import Applier, PlanChanged
from fake_erp import FakeERP


@pytest.fixture
def run(snap, plan):
    out, _ = planmod.write(plan, snap)
    return out


def counts(erp):
    return {dt: len(docs) for dt, docs in erp.docs.items()}


def test_applies_every_op(run, plan):
    erp = FakeERP()
    stats = Applier(erp, run, log=lambda m: None).apply()
    assert stats == {"done": len(plan.ops), "skipped": 0, "failed": 0}
    assert len(erp.all("Sales Invoice")) == 4 and len(erp.all("Period Closing Voucher")) == 1


def test_placeholders_resolve(run):
    erp = FakeERP()
    Applier(erp, run, log=lambda m: None).apply()
    groups = {a["account_name"]: a for a in erp.all("Account")}
    assert groups["Bank Accounts"]["parent_account"] == "Application of Funds (Assets) - MC"
    assert groups["Consulting"]["parent_account"] == "Services - MC"
    je = next(d for d in erp.all("Journal Entry") if d["qbo_ref"] == "Purchase:701")
    assert {r["cost_center"] for r in je["accounts"]} == {"Main - MC"}
    assert erp.all("Customer")[0]["customer_group"] == "All Customer Groups"


def test_rerun_skips_everything(run):
    erp = FakeERP()
    Applier(erp, run, log=lambda m: None).apply()
    before = counts(erp)
    stats = Applier(erp, run, log=lambda m: None).apply()
    assert stats["done"] == 0 and counts(erp) == before


def test_rerun_without_journal_finds_documents_by_qbo_ref(run):
    erp = FakeERP()
    Applier(erp, run, log=lambda m: None).apply()
    before = counts(erp)
    (run / "journal.json").unlink()
    stats = Applier(erp, run, log=lambda m: None).apply()
    assert stats["failed"] == 0
    assert counts(erp) == before  # nothing created twice


def test_resumes_after_a_failure(run, plan):
    erp = FakeERP(fail_on={"Invoice:103"})
    first = Applier(erp, run, log=lambda m: None).apply()
    assert first["failed"] == 1
    second = Applier(erp, run, log=lambda m: None).apply()
    assert second["failed"] == 0
    assert first["done"] + second["done"] == len(plan.ops)
    assert len([d for d in erp.all("Sales Invoice") if d["qbo_ref"] == "Invoice:103"]) == 1


def test_refuses_an_edited_plan(run):
    p = run / "plan.json"
    body = json.loads(p.read_text())
    body["ops"][0]["summary"] = "tampered"
    p.write_text(json.dumps(body))
    with pytest.raises(PlanChanged):
        Applier(FakeERP(), run)


def test_disable_runs_last_and_sets_disabled(run):
    erp = FakeERP()
    Applier(erp, run, log=lambda m: None).apply()
    rent = next(a for a in erp.all("Account") if a.get("qbo_ref") == "Account:21")
    assert rent["disabled"] == 1


def test_account_named_like_an_erpnext_root_gets_a_suffix(run):
    erp = FakeERP()
    Applier(erp, run, log=lambda m: None).apply()
    expenses = next(a for a in erp.all("Account") if a.get("qbo_ref") == "Account:14")
    assert expenses["name"] == "Expenses (QBO) - MC"
