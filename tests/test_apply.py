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


def test_each_target_site_has_its_own_journal(run):
    scratch, production = FakeERP(), FakeERP()
    scratch.url, production.url = "http://localhost:18080", "https://erp.example.com"
    Applier(scratch, run, log=lambda m: None).apply()
    stats = Applier(production, run, log=lambda m: None).apply()
    assert stats["skipped"] == 0 and counts(production) == counts(scratch)
    assert (run / "journal-localhost_18080.json").exists() and (run / "journal-erp.example.com.json").exists()


def test_company_can_be_renamed(snap):
    renamed = planmod.build(snap, company_name="Anumatech", abbr="ANU")
    company = next(op for op in renamed.ops if op.key == "Company")
    assert renamed.company == "Anumatech" and renamed.abbr == "ANU"
    assert company.doc["args"]["company_name"] == "Anumatech" and company.doc["args"]["company_abbr"] == "ANU"


def test_a_partial_setup_without_a_country_is_cleared_first(run):
    erp = FakeERP()
    erp.installed[0]["is_setup_complete"] = 1  # Frappe's part marked done, no country saved
    logs = []
    stats = Applier(erp, run, log=logs.append).apply()
    assert stats["failed"] == 0
    assert any("cleared a partial setup flag for frappe" in m for m in logs)
