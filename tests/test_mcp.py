import asyncio

import pytest

from eat.mcp.server import Tools, build, check_roles


@pytest.mark.parametrize("roles", [["Agent", "Auditor", "Accounts User"], ["System Manager"], ["Auditor"]])
def test_refuses_a_key_that_is_not_a_pure_agent(roles):
    with pytest.raises(SystemExit):
        check_roles({"user": "x", "roles": roles})


def test_accepts_an_agent_key():
    check_roles({"user": "agent@x", "roles": ["Agent", "Auditor"]})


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
