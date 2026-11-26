"""The agent's review of the rules engine's work, against a live site: review_queue and flag_proposal.

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_review_queue_live.py

Refuses to run on demo.localhost or video.localhost.
"""

import pytest

from integration.test_agent_tools import admin, agent, books, drain, proposals_for, status_of, word  # noqa: F401
from integration.test_bank_queue_live import history, insert_lines, scratch_site  # noqa: F401
from eat.erp.client import ERPError

pytestmark = pytest.mark.integration


def review_rows(agent, **params):  # noqa: F811
    """Every review_queue row, page by page."""
    rows, after = [], None
    while True:
        page = agent.call("agent_tools.tools.review_queue", "GET", after=after, limit=40, **params)
        rows += page["rows"]
        if not page.get("next"):
            return rows, page["total"]
        after = page["next"]


@pytest.fixture(scope="module")
def review_lines(admin, agent, books):  # noqa: F811
    """A payee with only three past uses, so the engine's proposals for it land in Review, plus a
    lookalike: the payee's words and one more ("SUPPLY"), the word-collision trap."""
    tag = word()
    history(admin, books, f"Copper Lantern {tag}", n=3)
    descriptions = [f"COPPER LANTERN {tag} #{i}" for i in range(60)] + [f"COPPER LANTERN {tag} SUPPLY CO"]
    names = insert_lines(admin, books, descriptions)
    drain(agent)
    return tag, names


def test_review_queue_pages_every_open_review_row_with_its_reasons(admin, agent, review_lines):  # noqa: F811
    tag, names = review_lines
    rows, total = review_rows(agent, tier="Review")
    mine = [r for r in rows if tag in r["description"]]
    assert len(mine) == 61  # no cap: all of them, over several pages
    assert len({r["proposal"] for r in rows}) == len(rows) == total
    assert [r["date"] for r in rows] == sorted(r["date"] for r in rows)
    r = next(r for r in mine if "SUPPLY" in r["description"])
    assert r["action"] == "categorize" and r["tier"] == "Review" and r["score"] < 90
    assert "little history" in r["why_not_bulk"] and r["words_not_in_payee"] == ["SUPPLY"]
    assert r["payee"] == f"Copper Lantern {tag}" and r["history"][0].endswith("3 of 3, median 21.00")
    assert not any(v is None or v == "" or v == [] for v in r.values())  # compact: no empty fields
    assert all(r["tier"] in ("Review", "Hold") for r in rows)


def test_flag_proposal_files_a_concern_and_can_only_lower_the_tier(admin, agent, review_lines):  # noqa: F811
    tag, names = review_lines
    rows, _ = review_rows(agent, tier="Review")
    trap = next(r for r in rows if tag in r["description"] and "SUPPLY" in r["description"])
    before = admin.get_doc("Agent Proposal", trap["proposal"])

    agent.http.headers["X-Agent-Tool"] = "flag_proposal"
    try:
        out = agent.call("agent_tools.api.flag_proposal", proposal=trap["proposal"],
                         concern="SUPPLY CO is a wholesaler, not the cafe", suggested_action="Supplies")
    finally:
        del agent.http.headers["X-Agent-Tool"]
    assert (out["tier_before"], out["tier"]) == ("Review", "Hold")

    after = admin.get_doc("Agent Proposal", trap["proposal"])
    assert after["tier"] == "Hold" and after["agent_concerns"] == 1 and "wholesaler" in after["agent_concern"]
    for field in ("payload", "preview", "evidence", "confidence", "status", "decision", "account", "modified"):
        assert after[field] == before[field], field  # the proposal is as filed
    concern = admin.get_doc("Agent Proposal Concern", out["concern"])
    assert concern["raised_by"] == "agent@eat.localhost" and concern["bank_transaction"] == trap["line"]
    assert (concern["tier_before"], concern["tier_after"]) == ("Review", "Hold")

    # A second concern keeps it at Hold: never back up.
    again = agent.call("agent_tools.api.flag_proposal", proposal=trap["proposal"], concern="still wrong",
                       flag="amount_unusual")
    assert again["tier"] == "Hold"
    assert trap["proposal"] in {r["proposal"] for r in review_rows(agent, tier="Hold")[0]}

    log = admin.get_list("Agent Action Log", filters={"user": "agent@eat.localhost", "tool": "flag_proposal"},
                         fields=["outcome", "proposal", "args"], order_by="creation desc", limit=1)[0]
    assert log["outcome"] == "OK" and log["proposal"] == trap["proposal"] and "wholesaler" in log["args"]

    # The agent can add concerns, and nothing more: no editing or deleting them, no touching the proposal.
    for attempt in (lambda: agent.update("Agent Proposal Concern", out["concern"], {"concern": "edited"}),
                    lambda: agent._request("DELETE", f"/api/resource/Agent Proposal Concern/{out['concern']}"),
                    lambda: agent.update("Agent Proposal", trap["proposal"], {"tier": "Bulk"}),
                    lambda: agent.call("agent_tools.api.approve", names=[trap["proposal"]])):
        with pytest.raises(ERPError) as e:
            attempt()
        assert status_of(e.value) == 403
    with pytest.raises(ERPError):  # Administrator can't edit one either
        admin.update("Agent Proposal Concern", out["concern"], {"concern": "edited"})

    # A person still decides: rejecting it works as before, and the concern can't be added afterwards.
    admin.call("agent_tools.api.reject", names=[trap["proposal"]], note="agent was right")
    with pytest.raises(ERPError) as e:
        agent.call("agent_tools.api.flag_proposal", proposal=trap["proposal"], concern="late")
    assert "already rejected" in str(e.value)


def test_an_invented_flag_is_refused(agent, review_lines):  # noqa: F811
    tag, _ = review_lines
    row = next(r for r in review_rows(agent, tier="Review")[0] if tag in r["description"])
    with pytest.raises(ERPError) as e:
        agent.call("agent_tools.api.flag_proposal", proposal=row["proposal"], concern="x", flag="looks_odd")
    assert "Unknown flag" in str(e.value)


def test_list_proposals_pages_with_tier_and_flags(agent, review_lines):  # noqa: F811
    seen, after = [], None
    for _ in range(3):
        page = agent.call("agent_tools.tools.list_proposals", "GET", status="Pending", after=after, limit=25)
        seen += page["proposals"]
        after = page.get("next")
        if not after:
            break
    assert len(seen) == len({p["name"] for p in seen}) and len(seen) >= 50
    assert all("tier" in p for p in seen)
    assert [p["name"] for p in seen] == sorted((p["name"] for p in seen), reverse=True)  # newest first
    flagged = agent.call("agent_tools.tools.list_proposals", "GET", status="Rejected", limit=200)["proposals"]
    assert any(p.get("agent_concerns") for p in flagged)
