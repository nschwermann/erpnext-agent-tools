import pytest

from eat.company import group
from fake_erp import FakeERP


def make_erp(**business):
    erp = FakeERP()
    erp._put({"doctype": "Company", "name": "Biz", "company_name": "Biz", "abbr": "B", "default_currency": "USD",
              "country": "United States", **business})
    return erp


ARGS = dict(parent="Group", parent_abbr="G", business="Biz", personal="Me", personal_abbr="ME", log=lambda m: None)


def test_parent_business_and_personal():
    erp = make_erp()
    group(erp, **ARGS)
    companies = {c["name"]: c for c in erp.all("Company")}
    assert companies["Group"]["is_group"] == 1 and not companies["Group"].get("parent_company")
    for child in ("Biz", "Me"):
        assert companies[child]["parent_company"] == "Group"
        assert companies[child]["allow_account_creation_against_child_company"] == 1
    assert companies["Me"]["default_currency"] == "USD" and companies["Me"]["abbr"] == "ME"


def test_running_again_changes_nothing():
    erp = make_erp()
    group(erp, **ARGS)
    before = {c["name"]: dict(c) for c in erp.all("Company")}
    group(erp, **ARGS)
    assert {c["name"]: dict(c) for c in erp.all("Company")} == before


def test_refuses_a_business_under_another_parent():
    erp = make_erp(parent_company="Elsewhere")
    with pytest.raises(ValueError, match="already under Elsewhere"):
        group(erp, **ARGS)


def test_refuses_a_parent_that_is_not_a_group():
    erp = make_erp()
    erp._put({"doctype": "Company", "name": "Group", "company_name": "Group", "is_group": 0})
    with pytest.raises(ValueError, match="isn't a group"):
        group(erp, **ARGS)
