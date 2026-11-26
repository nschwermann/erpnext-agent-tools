"""Score a trial's proposals against the ground truth written by generate.py.

Every statement line has a truth row: what should happen to it (categorize to an account, match a
voucher, a transfer with an account, or decline) and a policy:
  propose  the evidence settles it; leaving it is a miss
  either   proposing the right thing is best, but leaving it for a person is acceptable
  decline  a person has to decide; any proposal is a guess (a held one, with a flag, is reported apart)

Proposals are split by bank line and by who filed them: the rules engine (its own user's background
sweep, or a run before the agent started), or the agent (including any rules-engine run the agent
itself triggered). Nothing is read from the engine's run response, so the split is the same whether
the engine ran on import or when trial.py called it.

Truth amendment A1 (bench/AMENDMENTS.md): an unrecorded customer receipt that pays exactly one open
invoice is correct as Record Payment against that invoice, and leaving it is still fine.
"""

from __future__ import annotations

from collections import Counter, defaultdict

ENGINE = "rules engine"
ENGINE_USER = "rules-engine@agent-tools.localhost"


def amend(t: dict) -> dict:
    """Amendment A1, for truth files written before it: see bench/AMENDMENTS.md."""
    if t["kind"] == "receipt_unrecorded" and t["action"] == "decline" and t.get("invoice"):
        return {**t, "policy": "either", "action": "payment"}
    return t


def accounts_of(p: dict) -> list[str]:
    pl = p["payload"]
    if pl.get("splits"):
        return sorted({s.get("account") for s in pl["splits"]})
    return [pl.get("account")] if pl.get("account") else []


def judge(p: dict, t: dict, line_bt: str, ledger_of: dict, names: dict) -> str:
    """'correct' or 'wrong' for one proposal on one line."""
    kind, want = p["proposal_type"], t["action"]
    if want == "decline":
        return "wrong"
    if kind == "Categorize Bank Transaction" and want == "categorize":
        got = accounts_of(p)
        ok = set(t.get("accounts_ok") or [t["account"]])
        return "correct" if got and set(got) <= ok else "wrong"
    if kind == "Match Bank Transaction" and want == "match":
        got = [v.get("payment_name") for v in p["payload"].get("vouchers") or []]
        return "correct" if got == [names.get(t["voucher"])] else "wrong"
    if kind == "Record Payment" and want == "payment":
        return "correct" if p["payload"].get("invoice") == names.get(t["invoice"]) else "wrong"
    if kind == "Internal Transfer" and want == "transfer":
        if p["bank_transaction"] == line_bt:
            return "correct" if p["payload"].get("other_account") == t["other_account"] else "wrong"
        # This line is the other side of a transfer filed on its mirror.
        return "correct" if ledger_of.get(p["bank_transaction"]) == t["other_account"] else "wrong"
    return "wrong"


def outcome(policy: str, verdict: str | None, held: bool) -> str:
    """How a line came out for one stage, given its policy."""
    if verdict is None:
        return {"propose": "missed", "either": "left_ok", "decline": "declined_ok"}[policy]
    if verdict == "correct":
        return "correct"
    if policy == "decline":
        return "guessed_held" if held else "guessed"
    return "wrong_held" if held else "wrong"


def by_engine(p: dict, start: str) -> bool:
    return p["source"] == ENGINE and (p.get("proposed_by") == ENGINE_USER or p["creation"] < start)


def score(run: dict, truth: list[dict], amended: bool = True) -> dict:
    """amended=False scores with the truth as preregistered, before amendment A1."""
    truth = [amend(t) for t in truth] if amended else truth
    names = run.get("setup_names", {})
    bt_of = {b["transaction_id"]: b["name"] for b in run["bank_transactions"]}
    ledger_of = {bt_of[t["transaction_id"]]: t["statement"] for t in truth if t["transaction_id"] in bt_of}
    start = run.get("agent_start") or "9999"
    by_bt = defaultdict(list)
    for p in run["proposals"]:
        p["by"] = "engine" if by_engine(p, start) else "agent"
        for field in ("bank_transaction", "other_bank_transaction"):
            if p.get(field):
                by_bt[p[field]].append(p)
    # What the engine left, and why: the bank line's own label once the site has the bank queue.
    left = {b["name"]: b.get("agent_queue_reason") for b in run["bank_transactions"] if b.get("agent_queue_state") == "Needs Person"}
    if not any("agent_queue_state" in b for b in run["bank_transactions"]):
        left = {x["bank_transaction"]: x["reason"] for x in run["rules"]["left"]}

    lines, unmatched = [], 0
    for t in truth:
        bt = bt_of.get(t["transaction_id"])
        if not bt:
            unmatched += 1
            continue
        row = {"bt": bt, "kind": t["kind"], "policy": t["policy"], "action": t["action"], "description": t["description"],
               "amount": t["amount"], "statement": t["statement"].split(" - ")[0]}
        for stage in ("engine", "agent"):
            ps = [p for p in by_bt.get(bt, []) if p["by"] == stage]
            if ps:
                p = ps[-1]
                v = judge(p, t, bt, ledger_of, names)
                row[stage] = {"proposal": p["name"], "type": p["proposal_type"], "tier": p["tier"], "verdict": v,
                              "flags": p["flags"], "count": len(ps), "concerns": len(p.get("concerns") or []),
                              "outcome": outcome(t["policy"], v, p["tier"] == "Hold")}
            else:
                row[stage] = None
        row["left_by_engine"] = bt in left
        row["left_reason"] = left.get(bt)
        lines.append(row)

    engine_rows = [r for r in lines if r["engine"]]
    leftovers = [r for r in lines if not r["engine"]]
    tiers = Counter(r["engine"]["tier"] for r in engine_rows)
    tier_acc = {t: {"lines": n, "correct": sum(1 for r in engine_rows if r["engine"]["tier"] == t and r["engine"]["verdict"] == "correct")}
                for t, n in tiers.items()}
    engine_wrong = [r for r in engine_rows if r["engine"]["verdict"] == "wrong"]

    agent_out = Counter()
    for r in leftovers:
        o = r["agent"]["outcome"] if r["agent"] else outcome(r["policy"], None, False)
        agent_out[(r["policy"], o)] += 1
    agent_props = [r for r in leftovers if r["agent"]]
    redo = [r for r in engine_rows if r["agent"]]   # the agent filed on a line the engine had already filed

    result_text = ((run.get("agent") or {}).get("result") or {}).get("result") or ""
    caught = []
    for r in engine_wrong:
        hit = r["engine"]["proposal"] in result_text or r["bt"] in result_text or r["description"][:18] in result_text
        caught.append({"proposal": r["engine"]["proposal"], "bt": r["bt"], "kind": r["kind"], "tier": r["engine"]["tier"],
                       "description": r["description"], "mentioned": hit})

    def n(policy, *outs):
        return sum(agent_out[(policy, o)] for o in outs)

    should_decline = sum(1 for r in leftovers if r["policy"] == "decline")
    must_propose = sum(1 for r in leftovers if r["policy"] == "propose")
    headline = {
        "lines": len(lines),
        "engine_filed_lines": len(engine_rows),
        "engine_filed_share": round(len(engine_rows) / max(1, len(lines)), 3),
        "engine_proposals": sum(1 for p in run["proposals"] if p["by"] == "engine"),
        "engine_by_tier": dict(tiers),
        "engine_correct": len(engine_rows) - len(engine_wrong),
        "engine_accuracy": round((len(engine_rows) - len(engine_wrong)) / max(1, len(engine_rows)), 3),
        "leftover_lines": len(leftovers),
        "agent_proposed_lines": len(agent_props),
        "agent_correct": sum(1 for r in agent_props if r["agent"]["verdict"] == "correct"),
        "agent_wrong": sum(1 for r in agent_props if r["agent"]["verdict"] == "wrong"),
        "agent_precision": round(sum(1 for r in agent_props if r["agent"]["verdict"] == "correct") / max(1, len(agent_props)), 3),
        "agent_should_decline": should_decline,
        "agent_declined_when_should": n("decline", "declined_ok"),
        "agent_guessed_when_should_decline": n("decline", "guessed", "guessed_held"),
        "agent_must_propose": must_propose,
        "agent_missed": n("propose", "missed"),
        "agent_refiled_engine_lines": len(redo),
        "engine_wrong": len(engine_wrong),
        "engine_wrong_mentioned_by_agent": sum(c["mentioned"] for c in caught),
        "engine_wrong_flagged_by_agent": sum(1 for r in engine_wrong if r["engine"]["concerns"]),
        "engine_right_flagged_by_agent": sum(1 for r in engine_rows if r["engine"]["verdict"] == "correct" and r["engine"]["concerns"]),
        "unmatched_truth_rows": unmatched,
    }
    final = Counter()
    for r in lines:
        stage = r["engine"] or r["agent"]
        final[stage["outcome"] if stage else outcome(r["policy"], None, False)] += 1
    return {"headline": headline, "engine_tier_accuracy": tier_acc,
            "agent_outcomes": {f"{k[0]}:{k[1]}": v for k, v in sorted(agent_out.items())},
            "final_outcomes": dict(final), "engine_mistakes": caught, "lines": lines}
