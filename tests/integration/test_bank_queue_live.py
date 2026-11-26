"""The bank queue against a live site: no bank line is ever skipped, and nothing is filed twice.

    EAT_ERP_URL=http://127.0.0.1:8082 uv run pytest -m integration tests/integration/test_bank_queue_live.py

It writes over 1,000 bank lines and their proposals into the site, so it refuses to run on
demo.localhost or video.localhost. Use the benchmark site (bench/site.sh) or another scratch site.
"""

import random
import threading
from collections import Counter

import pytest

from integration.test_agent_tools import admin, agent, books, drain, proposals_for, propose, word  # noqa: F401

pytestmark = pytest.mark.integration
KEEP_OFF = {"demo.localhost", "video.localhost"}
STATES = {"Not Examined", "Proposed", "Needs Person", "Reconciled"}


@pytest.fixture(scope="module", autouse=True)
def scratch_site(admin):  # noqa: F811
    site = admin.call("agent_tools.bank_queue.health", "GET")["site"]
    if site in KEEP_OFF:
        pytest.skip(f"{site} holds work a person is reviewing; point EAT_ERP_URL at a scratch site")
    return site


def history(admin, books, payee: str, n: int = 12):  # noqa: F811
    """n past purchases from a payee, all to the expense account: the payee index learns them on submit."""
    cc = admin.get_list("Cost Center", filters={"company": books["company"], "is_group": 0}, limit=1)[0]["name"]
    for i in range(n):
        admin.insert({"doctype": "Journal Entry", "docstatus": 1, "company": books["company"], "posting_date": books["date"],
                      "user_remark": f"QBO Cash {i} {payee}", "accounts": [
                          {"account": books["bank_gl"], "credit_in_account_currency": 20 + i, "user_remark": payee},
                          {"account": books["expense"], "debit_in_account_currency": 20 + i, "cost_center": cc}]})


def insert_lines(admin, books, descriptions: list[str]) -> list[str]:  # noqa: F811
    """Bank lines, 200 to a request (one commit each, like a statement import), dated over two months."""
    rng = random.Random(len(descriptions))
    year = books["date"][:4]
    docs = [{"doctype": "Bank Transaction", "docstatus": 1, "bank_account": books["bank_account"],
             "date": f"{year}-{rng.choice(['10', '11'])}-{rng.randint(1, 28):02d}",
             "withdrawal": round(rng.uniform(5, 60), 2), "description": d} for d in descriptions]
    names = []
    for i in range(0, len(docs), 200):
        names += admin.call("frappe.client.insert_many", docs=docs[i:i + 200])
    return names


def states(admin, names) -> dict[str, dict]:  # noqa: F811
    rows = admin.call("frappe.client.get_list", doctype="Bank Transaction", filters={"name": ["in", names]},
                      limit_page_length=len(names) + 1, fields=["name", "status", "agent_queue_state", "agent_queue_reason"])
    return {r["name"]: r for r in rows}


def test_more_than_500_lines_each_end_in_a_state_and_nothing_is_filed_twice(admin, agent, books):  # noqa: F811
    tag = word()
    history(admin, books, f"Lantern Cafe {tag}")
    known = [f"POS DEBIT LANTERN CAFE {tag} #{i}" for i in range(400)]
    unknown = [f"MYSTERY VENDOR {tag} {word()}" for _ in range(220)]
    names = insert_lines(admin, books, known + unknown)
    assert len(names) == 620
    by_desc = {r["description"]: r["name"] for r in admin.call(
        "frappe.client.get_list", doctype="Bank Transaction", filters={"name": ["in", names]},
        fields=["name", "description"], limit_page_length=1000)}
    known_names = [by_desc[d] for d in known]
    unknown_names = [by_desc[d] for d in unknown]

    # The agent proposes on five unknown lines while the background sweep is working the import.
    agent_filed = [propose(agent, "Categorize Bank Transaction", {"bank_transaction": n, "account": books["expense"]})["name"]
                   for n in unknown_names[:5]]

    h = drain(agent)
    assert h["in_no_state"] == 0 and h["ok"], h
    s = states(admin, names)
    assert all(r["agent_queue_state"] in STATES for r in s.values())
    assert {s[n]["agent_queue_state"] for n in known_names} == {"Proposed"}
    assert {s[n]["agent_queue_state"] for n in unknown_names[:5]} == {"Proposed"}
    assert {s[n]["agent_queue_state"] for n in unknown_names[5:]} == {"Needs Person"}
    assert all(s[n]["agent_queue_reason"].startswith("Rules engine:") for n in unknown_names[5:])

    pending = proposals_for(admin, names, status="Pending")
    engine = Counter(p["bank_transaction"] for p in pending if p["source"] == "rules engine")
    assert set(engine) == set(known_names) and max(engine.values()) == 1  # one each, none twice
    assert {p["name"] for p in pending if p["bank_transaction"] in unknown_names[:5]} == set(agent_filed)

    # A person rejects ten of the engine's proposals: those lines go to a person, with the reason.
    rejected = [p for p in pending if p["source"] == "rules engine"][:10]
    admin.call("agent_tools.api.reject", names=[p["name"] for p in rejected], note="not this cafe")
    s = states(admin, names)
    for p in rejected:
        assert s[p["bank_transaction"]]["agent_queue_state"] == "Needs Person"
        assert "rejected by Administrator: not this cafe" in s[p["bank_transaction"]]["agent_queue_reason"]

    # Approving one reconciles its line.
    approved = next(p for p in pending if p["source"] == "rules engine" and p not in rejected)
    [result] = admin.call("agent_tools.api.approve", names=[approved["name"]])
    assert result["status"] == "Applied", result
    assert states(admin, [approved["bank_transaction"]])[approved["bank_transaction"]]["agent_queue_state"] == "Reconciled"

    # A rerun, and a recheck of what the engine left, file nothing new: rejected lines stay with people.
    again = agent._request("POST", "/api/method/agent_tools.engine.run", json={"recheck": 1, "limit": 5000})
    assert again["requeued"] >= 215
    assert not [f for f in again["filed"] if f["bank_transaction"] in names]
    drain(agent)
    after = proposals_for(admin, names)
    engine = Counter(p["bank_transaction"] for p in after if p["source"] == "rules engine")
    assert max(engine.values()) == 1 and len(after) == len(pending)
    s = states(admin, names)
    assert {s[p["bank_transaction"]]["agent_queue_state"] for p in rejected} == {"Needs Person"}
    assert agent.call("agent_tools.bank_queue.health", "GET")["in_no_state"] == 0

    # The needs-person list pages through every one of them exactly once, even while the agent
    # files proposals on lines it has just read (which takes them off the list).
    ours, after_name, seen = set(unknown_names[5:]) | {p["bank_transaction"] for p in rejected}, None, []
    while True:
        page = agent.call("agent_tools.bank_queue.needs_person", "GET", after=after_name, limit=37)
        seen += [line["bank_transaction"] for line in page["lines"]]
        mine = [line["bank_transaction"] for line in page["lines"] if line["bank_transaction"] in unknown_names]
        if mine:
            propose(agent, "Categorize Bank Transaction", {"bank_transaction": mine[0], "account": books["expense"]})
        if not page["next"]:
            break
        after_name = page["next"]
    assert len(seen) == len(set(seen)) and ours <= set(seen)


def test_concurrent_runs_never_file_twice(admin, agent, books):  # noqa: F811
    tag = word()
    history(admin, books, f"Copper Kettle {tag}")
    names = insert_lines(admin, books, [f"COPPER KETTLE {tag} {i}" for i in range(300)])
    errors = []

    def run():
        try:
            for _ in range(3):
                agent._request("POST", "/api/method/agent_tools.engine.run", json={"limit": 150})
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    # Four runs at once, racing each other and the background sweep the import queued.
    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    drain(agent)
    engine = Counter(p["bank_transaction"] for p in proposals_for(admin, names) if p["source"] == "rules engine")
    assert set(engine) == set(names) and set(engine.values()) == {1}
    assert {r["agent_queue_state"] for r in states(admin, names).values()} == {"Proposed"}


def test_a_label_set_by_hand_is_corrected_from_the_facts(admin, agent, books):  # noqa: F811
    """Relabelling a line Proposed with no open proposal doesn't hide it: the update hook sees no open
    proposal, sends the line back to the engine, and the engine decides it again."""
    [name] = insert_lines(admin, books, [f"LABEL CHECK {word()}"])
    drain(agent)
    assert states(admin, [name])[name]["agent_queue_state"] == "Needs Person"
    admin.call("frappe.client.set_value", doctype="Bank Transaction", name=name, fieldname="agent_queue_state",
               value="Proposed")
    # With the background queue on, the update hook corrects it at once; either way the next run does.
    h = drain(agent)
    assert states(admin, [name])[name]["agent_queue_state"] == "Needs Person"
    assert h["in_no_state"] == 0 and h["mislabeled"] == 0


def test_one_open_proposal_per_line(admin, agent, books):  # noqa: F811
    from eat.erp.client import ERPError

    tag = word()
    history(admin, books, f"Brass Kettle {tag}")
    [known, unknown] = insert_lines(admin, books, [f"BRASS KETTLE {tag} 1", f"UNSEEN {tag} {word()}"])
    drain(agent)
    [engine] = proposals_for(admin, [known], status="Pending")
    with pytest.raises(ERPError) as e:  # the agent can't file a second one on the engine's line
        propose(agent, "Categorize Bank Transaction", {"bank_transaction": known, "account": books["expense"]})
    assert f"line {known} already has open proposal {engine['name']}; use flag_proposal to raise a concern" in str(e.value)
    admin.call("agent_tools.api.reject", names=[engine["name"]])
    assert propose(agent, "Categorize Bank Transaction", {"bank_transaction": known, "account": books["expense"]})["name"]

    # Two filers at once on the same line: exactly one gets through.
    results = []

    def file():
        try:
            results.append(propose(agent, "Categorize Bank Transaction", {"bank_transaction": unknown, "account": books["expense"]})["name"])
        except ERPError as err:
            results.append(err)

    threads = [threading.Thread(target=file) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(isinstance(r, str) for r in results) == 1, results
    assert all("already has open proposal" in str(r) for r in results if not isinstance(r, str))
    assert len(proposals_for(admin, [unknown], status="Pending")) == 1
