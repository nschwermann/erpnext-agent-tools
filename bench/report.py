"""Aggregate bench/results/raw/**/set*.json.gz into the numbers the report quotes.

    python bench/report.py            # prints the tables; bench/results/report.md quotes them
    python bench/report.py --json     # the same, as JSON (bench/results/summary.json)
"""

from __future__ import annotations

import argparse
import gzip
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

RAW = Path(__file__).parent / "results" / "raw"
NAMES = {"claude-haiku-5-5": "Haiku 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-opus-5-5": "Opus 5.5"}
# List prices per million tokens (Anthropic API, 2026-11): input, output, cache write (5 min), cache read.
# Haiku 5.5 prompts over 100K tokens bill at $0.50 / $2.50.
PRICES = {"claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01), "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
          "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20)}


def load() -> list[dict]:
    runs = []
    for f in sorted(RAW.glob("v*/*/set*.json.gz")):
        r = json.loads(gzip.decompress(f.read_bytes()))
        r["_variant"] = f.parent.name
        r["_file"] = str(f.relative_to(RAW.parent.parent))
        runs.append(r)
    return runs


def spread(xs: list[float], fmt: str = "{:.2f}") -> str:
    if not xs:
        return "n/a"
    m = statistics.mean(xs)
    return fmt.format(m) if len(xs) == 1 else f"{fmt.format(m)} ({fmt.format(min(xs))} to {fmt.format(max(xs))})"


def request_costs(r: dict) -> dict:
    """Cost by token kind at list price, from the run's totals (modelUsage).

    The per-request usage in stream-json carries the output count at the start of streaming, not the
    final one, so totals come from the result. Haiku's long-prompt rate (over 100K) is applied to the
    share of prompt tokens sent in requests over 100K, which the per-request input counts do give.
    """
    out = Counter()
    for model, m in (r["agent"]["result"].get("modelUsage") or {}).items():
        pin, pout, pw, pr = PRICES.get(model, PRICES.get(r["model"]))
        long = 1.0
        if model == "claude-haiku-5-5":
            sizes = [q["usage"].get("input_tokens", 0) + q["usage"].get("cache_read_input_tokens", 0)
                     + q["usage"].get("cache_creation_input_tokens", 0) for q in r["agent"]["requests"]]
            total = sum(sizes) or 1
            long = 1 + 4 * sum(x for x in sizes if x > 100_000) / total
        out["input"] += m.get("inputTokens", 0) * pin * long / 1e6
        out["cache_read"] += m.get("cacheReadInputTokens", 0) * pr * long / 1e6
        out["cache_write"] += (m.get("cacheCreationEphemeral5mInputTokens", 0) * pw
                               + m.get("cacheCreationEphemeral1hInputTokens", 0) * pin * 2) * long / 1e6
        out["output"] += m.get("outputTokens", 0) * pout / 1e6
    return dict(out)


def agent_row(r: dict) -> dict:
    a, s = r["agent"], r["score"]["headline"]
    res = a["result"]
    u = res.get("usage") or {}
    calls = Counter(c["tool"] for c in a["tool_calls"])
    sizes = defaultdict(int)
    for c in a["tool_calls"]:
        sizes[c["tool"]] += c.get("result_chars", 0)
    prompts = [q["usage"].get("input_tokens", 0) + q["usage"].get("cache_read_input_tokens", 0)
               + q["usage"].get("cache_creation_input_tokens", 0) for q in a["requests"]]
    first = a["requests"][0]["usage"] if a["requests"] else {}
    return {
        "model": r["model"], "volume": r["volume"], "set": r["set"], "repeat": r["repeat"], "variant": r["_variant"],
        "cost": res.get("total_cost_usd") or 0, "cost_list": round(sum(request_costs(r).values()), 4),
        "cost_by_kind": request_costs(r), "subtype": res.get("subtype"), "api_key_source": a["init"].get("apiKeySource"),
        "turns": res.get("num_turns"), "requests": len(a["requests"]), "tool_calls": len(a["tool_calls"]),
        "calls": dict(calls), "result_chars": dict(sizes), "wall_s": r["timings"].get("agent_wall_s"),
        "api_s": (res.get("duration_api_ms") or 0) / 1000,
        "input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0),
        "cache_read": u.get("cache_read_input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
        "prompt_first": first.get("input_tokens", 0) + first.get("cache_read_input_tokens", 0) + first.get("cache_creation_input_tokens", 0),
        "prompt_max": max(prompts, default=0), "prompt_mean": statistics.mean(prompts) if prompts else 0,
        "leftovers": s["leftover_lines"], "score": s, "outcomes": r["score"]["agent_outcomes"],
    }


def md(rows: list[list], head: list[str]) -> str:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def label(variant: str) -> str:
    for k, v in NAMES.items():
        if variant.startswith(k):
            return v + variant[len(k):].replace("-", " ")
    return variant


def tables(out: dict) -> str:
    agents, parts = out["agent"], []
    groups = defaultdict(list)
    for a in agents:
        groups[(a["volume"], a["variant"])].append(a)
    order = sorted(groups, key=lambda k: (k[0], k[1].split("-5-5")[1] != "", list(NAMES).index(k[1][:len(k[1].split("-5-5")[0]) + 4])))
    rows = []
    for key in order:
        xs = groups[key]
        c = [x["cost"] for x in xs]
        rows.append([f"{key[0]:,}", label(key[1]), len(xs), "$" + spread(c, "{:.3f}"), "$" + spread([v * 12 for v in c]),
                     "$" + spread([x["cost"] / max(1, x["leftovers"]) for x in xs], "{:.4f}"),
                     spread([x["turns"] or 0 for x in xs], "{:.0f}"), spread([x["requests"] for x in xs], "{:.0f}"),
                     spread([x["wall_s"] or 0 for x in xs], "{:.0f}")])
    parts.append("### Cost per month\n\n" + md(rows, ["Lines/month", "Model", "Runs", "$ per month", "$ per year",
                                                       "$ per leftover line", "Turns", "Model requests", "Wall-clock s"]))
    rows = []
    for key in order:
        xs = groups[key]
        tok = lambda f: spread([x[f] for x in xs], "{:,.0f}")
        kinds = Counter()
        for x in xs:
            for k, v in x["cost_by_kind"].items():
                kinds[k] += v
        tot = sum(kinds.values()) or 1
        rows.append([f"{key[0]:,}", label(key[1]), tok("input"), tok("cache_write"), tok("cache_read"), tok("output"),
                     spread([x["prompt_max"] for x in xs], "{:,.0f}"),
                     " / ".join(f"{kinds[k] / tot:.0%}" for k in ("cache_write", "cache_read", "output", "input"))])
    parts.append("### Tokens per run\n\n" + md(rows, ["Lines/month", "Model", "Input (uncached)", "Cache write", "Cache read",
                                                      "Output", "Largest prompt", "Cost split: write / read / output / input"]))
    rows = []
    for key in order:
        xs = groups[key]
        S = lambda f: sum(x["score"][f] for x in xs)
        o = Counter()
        for x in xs:
            o.update(x["outcomes"])
        prop = S("agent_proposed_lines")
        rows.append([f"{key[0]:,}", label(key[1]), spread([x["leftovers"] for x in xs], "{:.0f}"),
                     f"{S('agent_correct')}/{prop} ({S('agent_correct') / max(1, prop):.0%})",
                     f"{S('agent_wrong')}", f"{S('agent_declined_when_should')}/{S('agent_should_decline')}",
                     f"{S('agent_guessed_when_should_decline')} ({o.get('decline:guessed_held', 0)} held)",
                     f"{o.get('either:correct', 0)} / {o.get('either:wrong', 0) + o.get('either:wrong_held', 0)} / {o.get('either:left_ok', 0)}",
                     f"{S('agent_missed')}/{S('agent_must_propose')}",
                     f"{S('engine_wrong_mentioned_by_agent')}/{S('engine_wrong')}"])
    parts.append("### Agent accuracy on the lines the engine left (summed over runs)\n\n" + md(rows, [
        "Lines/month", "Model", "Leftovers per run", "Right proposals", "Wrong proposals", "Declined when it should",
        "Guessed when it should decline", "Either-lines: right / wrong / left", "Missed (evidence was there)",
        "Engine mistakes it named"]))
    rows = []
    tools = sorted({t for a in agents for t in a["result_chars"]})
    for key in order:
        xs = groups[key]
        tot = Counter()
        cnt = Counter()
        for x in xs:
            tot.update(x["result_chars"])
            cnt.update(x["calls"])
        allc = sum(tot.values()) or 1
        top = sorted(tot, key=tot.get, reverse=True)[:5]
        rows.append([f"{key[0]:,}", label(key[1]), f"{allc / len(xs):,.0f}",
                     "; ".join(f"{t} {tot[t] / allc:.0%} ({cnt[t] / len(xs):.1f} calls)" for t in top)])
    parts.append("### Tool results: characters per run, and the largest tools\n\n" + md(rows, [
        "Lines/month", "Model", "Tool-result chars per run", "Largest (share of chars, calls per run)"]))
    rows = []
    for e in out["engine"]:
        ta = e["tier_accuracy"]
        rows.append([f"{e['volume']:,}", e["set"], e["lines"], f"{e['engine_filed_share']:.1%}",
                     " / ".join(f"{ta.get(t, {}).get('lines', 0)}" for t in ("Bulk", "Review", "Hold")),
                     f"{e['engine_accuracy']:.1%}",
                     " / ".join(f"{ta[t]['correct'] / ta[t]['lines']:.0%}" if ta.get(t) else "n/a" for t in ("Bulk", "Review", "Hold")),
                     e["leftover_lines"], ", ".join(f"{k} {v}" for k, v in sorted(e["mistakes"].items(), key=lambda kv: -kv[1]))])
    parts.append("### Rules engine\n\n" + md(rows, ["Lines/month", "Set", "Lines", "Filed", "Bulk / Review / Hold lines",
                                                     "Right", "Right by tier", "Left", "Wrong, by kind"]))
    return "\n\n".join(parts)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--json", action="store_true")
    p.add_argument("--md", action="store_true", help="the report's tables, as markdown")
    args = p.parse_args()
    runs = load()
    # The engine's stage is the same in every run of a set (same restore, same setup, same import), so
    # take it once per volume and set, from whichever run has it.
    engine, seen = [], set()
    for r in sorted(runs, key=lambda r: (r["volume"], r["set"])):
        if (r["volume"], r["set"]) not in seen:
            seen.add((r["volume"], r["set"]))
            engine.append(r)
    agents = [agent_row(r) for r in runs if r.get("agent")]
    out = {"engine": [{"volume": r["volume"], "set": r["set"], **r["score"]["headline"],
                       "tier_accuracy": r["score"]["engine_tier_accuracy"],
                       "mistakes": Counter(m["kind"] for m in r["score"]["engine_mistakes"])} for r in engine],
           "agent": agents}
    if args.json:
        (RAW.parent / "summary.json").write_text(json.dumps(out, indent=1, default=str))
        return
    if args.md:
        print(tables(out))
        return

    print("## Rules engine")
    for e in out["engine"]:
        print(f"v{e['volume']} set{e['set']}: lines {e['lines']} filed {e['engine_filed_share']:.1%} tiers {e['engine_by_tier']} "
              f"acc {e['engine_accuracy']:.1%} left {e['leftover_lines']} mistakes {dict(e['mistakes'])}")
    print("\n## Agent runs")
    for a in agents:
        s = a["score"]
        print(f"{a['variant']:<24} v{a['volume']} set{a['set']} r{a['repeat']}: ${a['cost']:.3f} (list ${a['cost_list']:.3f}) "
              f"{a['subtype']} key={a['api_key_source']} turns {a['turns']} calls {a['tool_calls']} {a['wall_s']}s "
              f"in {a['input']} out {a['output']} cr {a['cache_read']} cw {a['cache_write']} prompt max {a['prompt_max']} | "
              f"left {a['leftovers']} proposed {s['agent_proposed_lines']} correct {s['agent_correct']} wrong {s['agent_wrong']} "
              f"declined_ok {s['agent_declined_when_should']}/{s['agent_should_decline']} missed {s['agent_missed']}/{s['agent_must_propose']} "
              f"refiled {s['agent_refiled_engine_lines']} caught {s['engine_wrong_mentioned_by_agent']}/{s['engine_wrong']}")
        print(f"    calls {a['calls']}\n    result chars {a['result_chars']}\n    cost by kind "
              f"{ {k: round(v, 3) for k, v in a['cost_by_kind'].items()} }\n    outcomes {a['outcomes']}")
    print("\n## Per model and volume (baseline variant = model id)")
    groups = defaultdict(list)
    for a in agents:
        groups[(a["variant"], a["volume"])].append(a)
    for (v, vol), xs in sorted(groups.items()):
        costs = [x["cost"] for x in xs]
        print(f"{v:<24} v{vol} n={len(xs)}: $/month {spread(costs)}  $/year {spread([c * 12 for c in costs])}  "
              f"$/leftover {spread([x['cost'] / max(1, x['leftovers']) for x in xs], '{:.3f}')}  "
              f"turns {spread([x['turns'] or 0 for x in xs], '{:.0f}')}  wall {spread([x['wall_s'] or 0 for x in xs], '{:.0f}')}s")


if __name__ == "__main__":
    main()
