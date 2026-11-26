"""Run one benchmark trial: reset the site, enter the month, run the rules engine, run the agent, score it.

    uv run python bench/trial.py --volume 300 --set 1 --model claude-sonnet-5-5
    uv run python bench/trial.py --volume 300 --set 1 --rules-only        # no model, no spend

Pipeline, every trial from the same state:
  1. bench/site.sh restore           the seeded backup (migrated sandbox company plus a year of history),
                                     migrated to the current app, with the background queue off
  2. setup                           what the bookkeeper entered before the statement came: invoices,
                                     bills, recorded payments and checks (bench/data/.../setup.json)
  3. eat bank import                 checking, Mastercard and savings statements
  4. the rules engine                agent_tools.engine.run, as the agent user (what `eat agent rules` calls),
                                     a batch at a time until nothing is left to examine
  5. the agent                       claude -p --bare with the eat MCP server and the runbook prompt
                                     (--prompt v1, the preregistered one, by default; bench/prompts/),
                                     billed to ANTHROPIC_API_KEY (read from 1Password at run time)
  6. score                           every proposal, by bank line, against bench/data/.../truth.jsonl

Writes bench/results/raw/v<volume>/<model>/set<k>-r<n>.json.gz (and the agent's stream as .stream.jsonl.gz).
Keys never touch disk; home-directory paths are scrubbed from everything written.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
from catalog import CHECKING, MASTERCARD, SAVINGS  # noqa: E402
from score import score  # noqa: E402

from eat.bank import import_csv  # noqa: E402
from eat.erp.client import ERPClient  # noqa: E402

PORT = os.environ.get("EAT_LOADTEST_PORT", "8082")
URL = f"http://127.0.0.1:{PORT}"
DATA_DIR = Path(os.environ.get("EAT_LOADTEST_DATA_DIR") or Path.home() / ".local/share/eat-loadtest")
STATEMENTS = {"checking.csv": CHECKING, "mastercard.csv": MASTERCARD, "savings.csv": SAVINGS}
RULES_LIMIT = 5000   # the engine's default is 500 lines a run; see the report
PROMPTS = HERE / "prompts"
DEFAULT_PROMPT = "v1"   # the preregistered runbook; v2 adds list_needs_person, review_queue, flag_proposal
OP_KEY = os.environ.get("EAT_BENCH_ANTHROPIC_OP", "")   # a 1Password secret reference, set by the caller; never stored


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def scrub(text: str, extra: list[str] = ()) -> str:
    for s in sorted([*extra, str(Path.home())], key=len, reverse=True):
        if s:
            text = text.replace(s, "~" if s == str(Path.home()) else "<run-dir>")
    return re.sub(r"/(Users|home)/[^/\"'\s]+", "/<user>", text)


def admin() -> ERPClient:
    return ERPClient(url=URL, user="Administrator", password="admin")


def restore() -> float:
    t = time.time()
    subprocess.run([str(HERE / "site.sh"), "restore"], check=True, capture_output=True)
    return time.time() - t


def resolve(value, names):
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            return names[value["$ref"]]
        return {k: resolve(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, names) for v in value]
    return value


def setup(erp: ERPClient, docs: list[dict]) -> dict[str, str]:
    names = {}
    for d in docs:
        body = {**resolve(d["doc"], names), "docstatus": 1}
        names[d["key"]] = erp.insert(body)["name"]
    return names


def prompt(version: str) -> tuple[str, dict]:
    """The runbook text for a prompt version (bench/prompts/work-the-bank-queue.<version>.md), and what to record."""
    path = PROMPTS / f"work-the-bank-queue.{version}.md"
    text = path.read_text()
    return text, {"version": version, "file": str(path.relative_to(REPO)),
                  "sha256": hashlib.sha256(text.encode()).hexdigest()[:16]}


def bank_transactions(erp: ERPClient) -> list[dict]:
    fields = ["name", "transaction_id", "bank_account", "date", "description", "deposit", "withdrawal", "status"]
    try:
        return erp.get_list("Bank Transaction", filters=[["docstatus", "=", 1]], limit=10000,
                            fields=fields + ["agent_queue_state", "agent_queue_reason"])
    except Exception:  # a site without the bank queue's fields
        return erp.get_list("Bank Transaction", filters=[["docstatus", "=", 1]], limit=10000, fields=fields)


def proposals(erp: ERPClient) -> list[dict]:
    rows = erp.get_list("Agent Proposal", limit=10000,
                        fields=["name", "proposal_type", "source", "status", "bank_transaction", "other_bank_transaction",
                                "account", "decision", "confidence", "tier", "agent_confidence", "payload", "evidence",
                                "rationale", "summary", "creation", "proposed_by"])
    concerns = {}
    for c in erp.get_list("Agent Proposal Concern", limit=10000,
                          fields=["name", "proposal", "concern", "suggested_action", "flag", "tier_before", "tier_after"]):
        concerns.setdefault(c["proposal"], []).append(c)
    for r in rows:
        r["payload"] = json.loads(r["payload"] or "{}")
        ev = json.loads(r.pop("evidence") or "{}")
        r["flags"] = ev.get("flags") or []
        r["reasons"] = ev.get("reasons") or []
        r["concerns"] = concerns.get(r["name"], [])
    return rows


def action_log(erp: ERPClient, since: str) -> list[dict]:
    return erp.get_list("Agent Action Log", filters=[["creation", ">=", since]], limit=100000,
                        fields=["tool", "outcome", "status_code", "duration_ms", "creation"])


def rules(volume_note: dict) -> dict:
    """The rules engine on every line, as the agent user: batches until nothing is left to examine, then
    waits for the background sweep if the site runs one. What it filed is read from the proposals by
    bank line (score.py), not from this response, so a sweep filing on import is counted the same."""
    from eat.mcp.server import agent_client
    erp = agent_client()
    t = time.time()
    out = {"filed": [], "left": [], "by_tier": {}, "batches": 0}
    while True:
        batch = erp._request("POST", "/api/method/agent_tools.engine.run", json={"limit": RULES_LIMIT},
                             headers={"X-Agent-Tool": "eat agent rules"})
        out["batches"] += 1
        out["filed"] += batch["filed"]
        out["left"] += batch["left"]
        for k, n in batch["by_tier"].items():
            out["by_tier"][k] = out["by_tier"].get(k, 0) + n
        if not batch.get("remaining"):
            break
    while True:
        h = erp.call("agent_tools.bank_queue.health", "GET")
        if h["not_examined"] == 0 and h["sweep"] not in ("queued", "started"):
            break
        time.sleep(2)
    out["seconds"] = round(time.time() - t, 1)
    return out


def api_key() -> str:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    if not OP_KEY:
        raise SystemExit("Set ANTHROPIC_API_KEY, or EAT_BENCH_ANTHROPIC_OP to the 1Password secret reference of the key")
    for attempt in range(5):   # the desktop-app integration occasionally refuses a read; it passes on retry
        p = subprocess.run(["op", "read", OP_KEY], capture_output=True, text=True)
        if p.returncode == 0:
            return p.stdout.strip()
        log(f"op read failed ({p.stderr.strip()[:120]}); retrying")
        time.sleep(10 * (attempt + 1))
    raise SystemExit("op read failed five times")


def agent(model: str, workdir: Path, budget: float, effort: str | None, variant: str = "",
          runbook: str = "") -> tuple[list[dict], float]:
    serve = ["python", str(HERE / "variant_mcp.py")] if variant else ["eat", "mcp"]
    mcp = {"mcpServers": {"eat": {"command": "uv", "args": ["run", "--quiet", "--directory", str(REPO), *serve],
                                  "env": {"EAT_AGENT_CLIENT": "claude-code", "EAT_DATA_DIR": str(DATA_DIR), "EAT_ERP_URL": URL,
                                          "EAT_BENCH_VARIANT": variant}}}}
    cfg = workdir / "mcp.json"
    cfg.write_text(json.dumps(mcp))
    cmd = ["claude", "-p", runbook, "--bare", "--model", model, "--mcp-config", str(cfg), "--strict-mcp-config",
           "--tools", "", "--allowedTools", "mcp__eat", "--output-format", "stream-json", "--verbose",
           "--max-budget-usd", str(budget)]
    if effort:
        cmd += ["--effort", effort]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE"))}
    env.update({"ANTHROPIC_API_KEY": api_key(), "CLAUDE_CONFIG_DIR": str(workdir / "config"), "DISABLE_AUTOUPDATER": "1"})
    t = time.time()
    p = subprocess.run(cmd, cwd=workdir, env=env, capture_output=True, text=True, timeout=3 * 3600)
    seconds = time.time() - t
    events = []
    for line in p.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    if p.returncode and not any(e.get("type") == "result" for e in events):
        raise SystemExit(f"claude exited {p.returncode}: {scrub(p.stderr[-2000:], [str(workdir)])}")
    return events, seconds


def summarize_stream(events: list[dict]) -> dict:
    """Per-request usage, tool calls with result sizes, and the final result, from a stream-json run."""
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    requests, seen, calls, names = [], set(), [], {}
    for e in events:
        if e.get("type") == "assistant":
            m = e["message"]
            if m.get("id") not in seen:
                seen.add(m.get("id"))
                requests.append({"id": m.get("id"), "model": m.get("model"), "usage": m.get("usage", {})})
            for part in m.get("content", []):
                if part.get("type") == "tool_use":
                    names[part["id"]] = part["name"].removeprefix("mcp__eat__")
                    calls.append({"id": part["id"], "tool": names[part["id"]], "input": part["input"], "request": len(requests)})
        elif e.get("type") == "user":
            for part in (e.get("message") or {}).get("content", []) if isinstance((e.get("message") or {}).get("content"), list) else []:
                if part.get("type") == "tool_result":
                    content = part.get("content")
                    text = content if isinstance(content, str) else "".join(c.get("text", "") for c in content or [])
                    for c in calls:
                        if c["id"] == part.get("tool_use_id"):
                            c["result_chars"] = len(text)
                            c["is_error"] = bool(part.get("is_error"))
                            c["result_head"] = text[:240]
    return {"init": {k: init.get(k) for k in ("model", "apiKeySource", "claude_code_version", "tools", "permissionMode",
                                              "mcp_servers")},
            "result": {k: result.get(k) for k in ("subtype", "is_error", "num_turns", "duration_ms", "duration_api_ms",
                                                  "total_cost_usd", "usage", "modelUsage", "result", "stop_reason")},
            "requests": requests, "tool_calls": calls}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--volume", type=int, default=300)
    p.add_argument("--set", type=int, default=1, dest="k")
    p.add_argument("--model")
    p.add_argument("--rules-only", action="store_true")
    p.add_argument("--repeat", type=int, default=1, help="trial number for this model and set")
    p.add_argument("--budget", type=float, default=15.0, help="--max-budget-usd for the agent run")
    p.add_argument("--effort", help="--effort for claude (default: the CLI's default)")
    p.add_argument("--tag", default="", help="suffix for the result file, e.g. a tool-output variant")
    p.add_argument("--variant", default="", help="serve the tools through bench/variant_mcp.py: compact, limit or both")
    p.add_argument("--prompt", default=DEFAULT_PROMPT,
                   help="runbook version in bench/prompts (default v1, the preregistered one; v2 reviews with review_queue)")
    args = p.parse_args()
    if not (args.model or args.rules_only):
        p.error("--model or --rules-only")
    data = HERE / "data" / f"v{args.volume}" / f"set{args.k}"
    label = "rules-only" if args.rules_only else args.model
    out = HERE / "results" / "raw" / f"v{args.volume}" / (label + (f"-{args.tag}" if args.tag else ""))
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"set{args.k}-r{args.repeat}"

    os.environ.update({"EAT_DATA_DIR": str(DATA_DIR), "EAT_ERP_URL": URL})
    runbook, run_prompt = prompt(args.prompt)
    run = {"volume": args.volume, "set": args.k, "repeat": args.repeat, "model": args.model, "effort": args.effort,
           "mcp": args.variant or "baseline",
           "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "timings": {}, "prompt": run_prompt}
    log(f"v{args.volume} set{args.k} {label} r{args.repeat}: restore")
    run["timings"]["restore_s"] = round(restore(), 1)
    erp = admin()
    t = time.time()
    names = setup(erp, json.loads((data / "setup.json").read_text()))
    run["timings"]["setup_s"] = round(time.time() - t, 1)
    t = time.time()
    run["import"] = {f: import_csv(erp, data / f, acct) for f, acct in STATEMENTS.items() if (data / f).exists()}
    run["timings"]["import_s"] = round(time.time() - t, 1)
    log(f"setup {len(names)} docs, imported {sum(s['added'] for s in run['import'].values())} lines; rules engine")
    run["rules"] = rules({})
    run["timings"]["rules_s"] = run["rules"].pop("seconds")
    log(f"rules: filed {len(run['rules']['filed'])} {run['rules']['by_tier']}, left {len(run['rules']['left'])}")
    # Everything the engine filed so far is the engine's; anything newer is the agent's session.
    agent_start = max((r["creation"] for r in proposals(erp)), default="0") + "~"
    if not args.rules_only:
        with tempfile.TemporaryDirectory(prefix="eat-bench-") as wd:
            wd = Path(wd)
            (wd / "config").mkdir()
            log(f"agent {args.model}")
            events, seconds = agent(args.model, wd, args.budget, args.effort, args.variant, runbook)
            raw = scrub("\n".join(json.dumps(e) for e in events), [str(wd), os.path.realpath(wd)])
        with gzip.open(f"{stem}.stream.jsonl.gz", "wt") as f:
            f.write(raw + "\n")
        run["agent"] = summarize_stream([json.loads(line) for line in raw.splitlines()])
        run["timings"]["agent_wall_s"] = round(seconds, 1)
        run["action_log"] = action_log(erp, agent_start)
        r = run["agent"]["result"]
        log(f"agent: {r.get('subtype')} ${r.get('total_cost_usd')} turns {r.get('num_turns')} "
            f"calls {len(run['agent']['tool_calls'])} in {seconds:.0f}s")
    run["agent_start"] = agent_start
    run["setup_names"] = names
    run["proposals"] = proposals(erp)
    run["bank_transactions"] = bank_transactions(erp)
    truth = [json.loads(line) for line in (data / "truth.jsonl").read_text().splitlines()]
    run["score"] = score(run, truth)
    with gzip.open(f"{stem}.json.gz", "wt") as f:
        f.write(scrub(json.dumps(run, separators=(",", ":"), default=str)))
    s = run["score"]
    log(f"score: {json.dumps(s['headline'])}")


if __name__ == "__main__":
    main()
