"""One benchmark trial, narrated for the demo video: reset, import, rules engine, agent, scorecard.

    EAT_BENCH_ANTHROPIC_OP=<1Password secret reference> python3 demo/video/record.py \\
        bench/footage/trial-sonnet-300.cast.json uv run python bench/footage/trial_demo.py

Same pipeline as bench/trial.py (and the same functions), with every step printed as it runs. It
prints no keys and no paths. The run's raw result goes to bench/footage/, not bench/results/, so the
benchmark's numbers are unchanged by it.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH))
import trial as T  # noqa: E402
from score import score  # noqa: E402

from eat.bank import import_csv  # noqa: E402

MODEL, VOLUME, SET = os.environ.get("DEMO_MODEL", "claude-sonnet-5-5"), 300, 1
NAMES = {"claude-haiku-5-5": "Haiku 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-opus-5-5": "Opus 5.5"}
B, DIM, CYAN, YEL, GRN, RED, OFF = "\033[1m", "\033[2m", "\033[1;36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"
ARG_KEYS = ("bank_transaction", "description", "account", "other_account", "status")


def step(title: str) -> None:
    print(f"\n{CYAN}== {title}{OFF}", flush=True)
    time.sleep(0.6)


def main() -> None:
    data = BENCH / "data" / f"v{VOLUME}" / f"set{SET}"
    os.environ.update({"EAT_DATA_DIR": str(T.DATA_DIR), "EAT_ERP_URL": T.URL})
    print(f"{B}Agent-loop benchmark: one month, {VOLUME} lines, {NAMES[MODEL]}{OFF}")
    print(f"{DIM}Synthetic December statements for the QBO sandbox company, every line with its answer.{OFF}")

    step("1. Reset ERPNext to the same starting point (migrated company + a year of bank history)")
    print(f"  restored in {T.restore():.0f}s")
    erp = T.admin()

    step("2. What the bookkeeper entered before the statement came: invoices, bills, payments, checks")
    docs = json.loads((data / "setup.json").read_text())
    names = T.setup(erp, docs)
    for kind, n in Counter(d["doctype"] for d in docs).items():
        print(f"  {n:>3}  {kind}")

    step("3. Import the month's statements")
    for f, acct in T.STATEMENTS.items():
        s = import_csv(erp, data / f, acct)
        print(f"  {s['added']:>3} lines  {acct.split(' - ')[0]}")

    step("4. The rules engine: no AI. Bank rules, transfers, matches, payee history; every proposal scored")
    t = time.time()
    rules = T.rules({})
    filed, left = rules["filed"], rules["left"]
    for f in filed[:12]:
        print(f"  {f['tier']:<7} {f['confidence']:>3}%  {f['decision'][:80]}")
    print(f"  {DIM}... and {len(filed) - 12} more{OFF}")
    tiers = rules["by_tier"]
    print(f"\n  {B}Filed {len(filed)} proposals in {time.time() - t:.0f}s:{OFF} "
          f"{GRN}{tiers['Bulk']} Bulk{OFF}, {YEL}{tiers['Review']} Review{OFF}, {RED}{tiers['Hold']} Hold{OFF}. "
          f"Left {len(left)} lines for the agent.")
    for line in left[:6]:
        print(f"  {DIM}left{OFF}  {line['description'][:34]:<34} {line['reason'][:60]}")

    step(f"5. Claude ({NAMES[MODEL]}) works only what the rules left, through the eat MCP tools")
    agent_start = max((r["creation"] for r in T.proposals(erp)), default="0") + "~"
    events = []
    with tempfile.TemporaryDirectory(prefix="eat-bench-") as wd:
        wd = Path(wd)
        (wd / "config").mkdir()
        mcp = {"mcpServers": {"eat": {"command": "uv", "args": ["run", "--quiet", "--directory", str(T.REPO), "eat", "mcp"],
                                      "env": {"EAT_AGENT_CLIENT": "claude-code", "EAT_DATA_DIR": str(T.DATA_DIR), "EAT_ERP_URL": T.URL}}}}
        (wd / "mcp.json").write_text(json.dumps(mcp))
        cmd = ["claude", "-p", T.RUNBOOK, "--bare", "--model", MODEL, "--mcp-config", str(wd / "mcp.json"), "--strict-mcp-config",
               "--tools", "", "--allowedTools", "mcp__eat", "--output-format", "stream-json", "--verbose", "--max-budget-usd", "5"]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE"))}
        env.update({"ANTHROPIC_API_KEY": T.api_key(), "CLAUDE_CONFIG_DIR": str(wd / "config"), "DISABLE_AUTOUPDATER": "1"})
        t = time.time()
        p = subprocess.Popen(cmd, cwd=wd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for raw in p.stdout:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            events.append(e)
            if e.get("type") == "assistant":
                for part in e["message"].get("content", []):
                    if part.get("type") == "tool_use":
                        name = part["name"].removeprefix("mcp__eat__")
                        args = ", ".join(str(part["input"][k])[:40] for k in ARG_KEYS if part["input"].get(k))
                        color = YEL if name.startswith("propose") else DIM
                        print(f"  {color}{name}{OFF}({args})", flush=True)
        p.wait()
        seconds = time.time() - t
        events = [json.loads(T.scrub(json.dumps(e), [str(wd), os.path.realpath(wd)])) for e in events]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    print("\n" + "\n".join("  " + x for x in (result.get("result") or "").splitlines()[:14]))
    print(f"  {DIM}...{OFF}")

    step("6. Scorecard: the run, against the ground truth")
    run = {"agent_start": agent_start, "setup_names": names, "rules": rules,
           "agent": T.summarize_stream(events), "proposals": T.proposals(erp), "bank_transactions": T.bank_transactions(erp)}
    truth = [json.loads(x) for x in (data / "truth.jsonl").read_text().splitlines()]
    s = score(run, truth)
    h = s["headline"]
    bulk = s["engine_tier_accuracy"].get("Bulk", {"correct": 0, "lines": 0})
    u = result.get("usage") or {}
    print(f"  Statement lines              {h['lines']}")
    print(f"  Rules engine filed           {h['engine_filed_lines']} lines ({h['engine_filed_share']:.0%}), "
          f"right on {h['engine_accuracy']:.0%} {DIM}(Bulk tier: {bulk['correct']} of {bulk['lines']}){OFF}")
    print(f"  Left for the agent           {h['leftover_lines']} lines")
    print(f"  Agent proposed               {h['agent_proposed_lines']}: {GRN}{h['agent_correct']} right{OFF}, "
          f"{RED if h['agent_wrong'] else ''}{h['agent_wrong']} wrong{OFF}")
    print(f"  Agent left for a person      {h['agent_declined_when_should']} of {h['agent_should_decline']} lines "
          f"that need one; missed {h['agent_missed']} of {h['agent_must_propose']} it should have done")
    print(f"  Tokens                       {u.get('input_tokens', 0) + u.get('cache_read_input_tokens', 0) + u.get('cache_creation_input_tokens', 0):,} in "
          f"({u.get('cache_read_input_tokens', 0):,} from cache), {u.get('output_tokens', 0):,} out")
    print(f"  Model calls / tool calls     {len(run['agent']['requests'])} / {len(run['agent']['tool_calls'])}, {seconds:.0f}s")
    cost = result.get("total_cost_usd") or 0
    print(f"\n  {B}Cost of this month: ${cost:.2f}   (${cost * 12:.2f} a year){OFF}   "
          f"{DIM}billed to: {run['agent']['init'].get('apiKeySource')}{OFF}")
    out = HERE / f"trial-{MODEL.split('-')[1]}-{VOLUME}.json.gz"
    with gzip.open(out, "wt") as f:
        f.write(T.scrub(json.dumps({**run, "score": s, "seconds": seconds}, separators=(",", ":"), default=str)))


if __name__ == "__main__":
    main()
