import asyncio
import json

import pytest

from eat.mcp.server import Tools, build, check_roles


@pytest.mark.parametrize("roles", [["Agent", "Auditor", "Accounts User"], ["System Manager"], ["Auditor"],
                                   ["Owner Agent"], ["Agent", "Auditor", "Owner Agent", "Personal Finance"],
                                   ["Agent", "Auditor", "Owner Agent", "Accounts Manager"]])
def test_refuses_a_key_that_is_not_a_pure_agent(roles):
    with pytest.raises(SystemExit):
        check_roles({"user": "x", "roles": roles})


def test_accepts_an_agent_key():
    assert check_roles({"user": "agent@x", "roles": ["Agent", "Auditor"]}) is False


def test_accepts_the_owners_agent_key():
    assert check_roles({"user": "owner-agent@x", "roles": ["Agent", "Auditor", "Owner Agent"]}) is True


def test_money_tools_only_for_the_owners_agent():
    asyncio.run(money_tools_only_for_the_owner())


async def money_tools_only_for_the_owner():
    accountants = {t.name for t in await build(Tools(FakeERP())).list_tools()}
    assert "owner_activity" in accountants  # the accountant's agent reads what crosses into the books and the return
    assert not any(n.startswith("money_") for n in accountants)
    erp = FakeERP()
    owners = {t.name for t in await build(Tools(erp), money=True).list_tools()}
    assert {"money_transactions", "money_categorize", "money_split", "money_set_budget", "owner_activity"} <= owners
    assert not any("bank" in n or "share" in n for n in owners - accountants)  # bank logins and sharing stay the owner's
    await server_call(erp, "money_categorize", {"lines": ["MT-1", "MT-2"], "category": "Restaurants"})
    method, path, kw = erp.calls[-1]
    assert (method, path) == ("POST", "/api/method/agent_tools.money.api.categorize")
    assert kw["json"] == {"names": ["MT-1", "MT-2"], "category": "Restaurants"}
    assert kw["headers"] == {"X-Agent-Tool": "money_categorize"}
    await server_call(erp, "money_transactions", {"start": "2026-11-13", "end": "2026-11-14"})
    method, path, kw = erp.calls[-1]
    assert (method, path) == ("GET", "/api/method/agent_tools.money.api.transactions")
    assert kw["params"] == {"start": "2026-11-13", "end": "2026-11-14", "limit": 100, "offset": 0, "with_total": 1}


async def server_call(erp, tool, args):
    return await build(Tools(erp), money=True).call_tool(tool, args)


class FakeERP:
    def __init__(self):
        self.calls = []

    def _request(self, method, path, **kw):
        self.calls.append((method, path, kw))
        return {"name": "AP-1"}


def test_tools_tag_each_call_and_propose_only():
    asyncio.run(tag_and_propose())


async def tag_and_propose():
    erp = FakeERP()
    server = build(Tools(erp))
    names = {t.name for t in await server.list_tools()}
    assert {"run_rules", "list_bank_transactions", "similar_history", "propose_categorization", "propose_bank_rule"} <= names
    assert not any(n.startswith(("create", "update", "delete", "submit")) for n in names)
    await server.call_tool("propose_categorization", {"bank_transaction": "BT-1", "account": "Fuel - SC",
                                                     "rationale": "30 of 31", "confidence": 94,
                                                     "flags": ["amount_unusual"]})
    method, path, kw = erp.calls[-1]
    assert (method, path) == ("POST", "/api/method/agent_tools.api.propose")
    assert kw["headers"] == {"X-Agent-Tool": "propose_categorization"}
    assert kw["json"]["payload"] == {"bank_transaction": "BT-1", "account": "Fuel - SC"}
    assert kw["json"]["warning_flags"] == ["amount_unusual"] and kw["json"]["confidence"] == 94


class FakeEngine(FakeERP):
    def _request(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path.endswith("engine.run"):
            return {"examined": 500, "filed": [{"name": "AP-1"}] * 440, "left": [{"bank_transaction": "BT-9"}] * 60,
                    "by_tier": {"Bulk": 400, "Review": 40, "Hold": 0}, "remaining": 12000, "needs_person": 60}
        return {"lines": [], "next": None, "total": 0}


def test_run_rules_returns_counts_and_the_leftovers_are_paged():
    asyncio.run(counts_and_pages())


async def counts_and_pages():
    erp = FakeEngine()
    server = build(Tools(erp))
    names = {t.name for t in await server.list_tools()}
    assert {"list_needs_person", "queue_health"} <= names
    result = await server.call_tool("run_rules", {})
    out = json.loads(result.content[0].text)
    assert out == {"examined": 500, "filed": 440, "by_tier": {"Bulk": 400, "Review": 40, "Hold": 0},
                   "labelled_needs_person": 60, "remaining": 12000, "needs_person_total": 60}
    await server.call_tool("list_needs_person", {"after": "BT-9", "limit": 50})
    method, path, kw = erp.calls[-1]
    assert (method, path) == ("GET", "/api/method/agent_tools.bank_queue.needs_person")
    assert kw["params"] == {"after": "BT-9", "limit": 50} and kw["headers"] == {"X-Agent-Tool": "list_needs_person"}


def test_flags_are_a_fixed_enum_matching_the_server():
    asyncio.run(flags_enum())


async def flags_enum():
    from typing import get_args

    from agent_tools import logic
    from eat.mcp.server import Flag

    assert set(get_args(Flag)) == set(logic.FLAGS)
    tools = {t.name: t for t in await build(Tools(FakeERP())).list_tools()}
    for name in ("propose_categorization", "propose_match", "propose_transfer", "propose_payment"):
        flags = tools[name].input_schema["properties"]["flags"]
        items = next(o for o in flags["anyOf"] if o.get("type") == "array")["items"]
        assert set(items["enum"]) == set(logic.FLAGS), name
    assert set(next(o for o in tools["flag_proposal"].input_schema["properties"]["flag"]["anyOf"] if "enum" in o)["enum"]) \
        == set(logic.FLAGS)


class FakeReview(FakeERP):
    def _request(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path.endswith("review_queue"):
            return {"rows": [{"proposal": "AP-7", "tier": "Review", "why_not_bulk": ["amount outside the usual range"],
                              "words_not_in_payee": ["SUPPLY"]}], "next": "AP-7", "total": 9}
        return {"name": "AP-7", "concern": "APC-1", "tier_before": "Review", "tier": "Hold"}


def test_review_queue_is_compact_and_flag_proposal_only_files_a_concern():
    asyncio.run(review_and_flag())


async def review_and_flag():
    erp = FakeReview()
    server = build(Tools(erp))
    result = await server.call_tool("review_queue", {"tier": "Review"})
    text = result.content[0].text
    assert "\n" not in text and ": " not in text  # no indentation
    assert json.loads(text)["rows"][0]["words_not_in_payee"] == ["SUPPLY"]
    method, path, kw = erp.calls[-1]
    assert (method, path, kw["params"]) == ("GET", "/api/method/agent_tools.tools.review_queue", {"tier": "Review", "limit": 50})
    await server.call_tool("flag_proposal", {"proposal": "AP-7", "concern": "a supply wholesaler, not the cafe",
                                             "suggested_action": "Supplies", "flag": "history_looks_wrong"})
    method, path, kw = erp.calls[-1]
    assert (method, path) == ("POST", "/api/method/agent_tools.api.flag_proposal")
    assert kw["headers"] == {"X-Agent-Tool": "flag_proposal"} and kw["json"]["flag"] == "history_looks_wrong"


class FakeAccounts(FakeERP):
    def _request(self, method, path, **kw):
        self.calls.append((method, path, kw))
        return [{"name": "Fuel - SC", "account_name": "Fuel", "company": "Sandbox Co", "parent_account": "Expenses - SC",
                 "root_type": "Expense", "account_type": None}]


def test_results_are_compact_json_without_empty_fields():
    asyncio.run(compact_results())


async def compact_results():
    server = build(Tools(FakeAccounts()))
    text = (await server.call_tool("list_accounts", {})).content[0].text
    assert text == '[{"name":"Fuel - SC","parent_account":"Expenses - SC","root_type":"Expense"}]'
