"""Ask every model the same judgments on the same cases and log each call to eval/results/raw/<model>.jsonl.

Keys come from the environment only and are never written anywhere:

    export TYPESAFE_API_KEY=...    # e.g. from your password manager: "$(op read 'op://<vault>/<item>/<field>')"
    export ANTHROPIC_API_KEY=...
    uv run --no-project --with anthropic --with typesafe-sdk python eval/run.py --dry-run
    uv run --no-project --with anthropic --with typesafe-sdk python eval/run.py --models jev,haiku,sonnet,opus --runs 3

Re-running resumes: a (case, run) already logged without an error is skipped.
"""
import argparse
import json
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
CASES = HERE / "cases"
RAW = HERE / "results" / "raw"
JUDGMENTS = ["same_payee", "account_for_new_payee", "is_transfer", "voucher_match"]
YES_NO = {"same_payee", "is_transfer", "voucher_match"}

# Prices per million tokens. Sources and dates are written into the report from here.
# Cache writes (5-minute TTL) cost 1.25x input; cache reads 0.05x on Opus 5.5 and Sonnet 5.5, 0.1x on Haiku 5.5.
ANTHROPIC_PRICING = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES = {
    "jev": {"input": 0.042, "output": 0.0, "cache_write": 0.0, "cache_read": 0.0, "source": "https://docs.typesafe.ai/models (output tokens are free)"},
    "haiku": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01, "source": ANTHROPIC_PRICING + " (Haiku 5.5, prompts up to 100,000 tokens)"},
    "sonnet": {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.10, "source": ANTHROPIC_PRICING},
    "opus": {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20, "source": ANTHROPIC_PRICING},
}
PRICES_CHECKED = "2026-11-25"

# The lowest-thinking setting each model accepts. None of these models accepts temperature 0: sampling
# parameters return a 400 on Opus 5.5, and non-default values return a 400 on Sonnet 5.5 and Haiku 5.5.
MODELS = {
    "jev": {"provider": "typesafe", "id": "jev-1.14.0"},
    "haiku": {"provider": "anthropic", "id": "claude-haiku-5-5", "thinking": {"type": "disabled"}, "effort": "low"},
    "sonnet": {"provider": "anthropic", "id": "claude-sonnet-5-5", "thinking": {"type": "between_tools"}, "effort": "low"},
    "opus": {"provider": "anthropic", "id": "claude-opus-5-5", "thinking": None, "effort": "low"},  # thinking can't be turned off
}

QUESTIONS = {
    "same_payee": "Is the payee in `bank_line.description` the same business as `past_payee.name`?",
    "account_for_new_payee": "Which account should the payment in `bank_line` be posted to? Pick NONE if no listed account clearly fits.",
    "is_transfer": "Is `bank_line` a transfer between the company's own accounts (listed in `company_accounts`), or a payment to a credit card account?",
    "voucher_match": ("Does the recorded `voucher` describe the same payment as `bank_line`? Code has already checked that the "
                      "amounts and dates agree; judge whether the party and the description fit."),
}
MATCH_LEVELS = ["A payment to or from a different party than the bank line names",
                "Possibly the same payment; the bank description doesn't name the party clearly",
                "The bank description names the same party as the voucher"]
SYSTEM = ("You make one small judgment for a bank-feed engine that keeps a small business's books. "
          "Use only the information given. Reply with the JSON the schema asks for.")

OPTIONS = json.loads((CASES / "account_options.json").read_text())


def load_cases(limit=None):
    out = {}
    for j in JUDGMENTS:
        rows = [json.loads(l) for l in (CASES / f"{j}.jsonl").read_text().splitlines() if l.strip()]
        out[j] = rows[:limit] if limit else rows
    return out


# --- Jev ---------------------------------------------------------------------------------------------
def jev_questions(judgment):
    from typesafe_sdk import Choice, Noul, Score
    q = QUESTIONS[judgment]
    if judgment == "account_for_new_payee":
        rev = dict(reversed(list(OPTIONS.items())))
        return {"fwd": Choice(instructions=q, criteria=OPTIONS), "rev": Choice(instructions=q, criteria=rev)}
    qs = {"q": Noul(instructions=q)}
    if judgment == "voucher_match":
        qs["score"] = Score(instructions="How does the recorded `voucher` relate to `bank_line`?", criteria=MATCH_LEVELS)
    return qs


_jev_client = None


def call_jev(cfg, judgment, case):
    global _jev_client
    from typesafe_sdk import TypeSafeClient
    if _jev_client is None:
        _jev_client = TypeSafeClient(model=cfg["id"])
    t = time.perf_counter()
    res = _jev_client.system_one(case["state"], jev_questions(judgment))
    latency = time.perf_counter() - t
    row = {"model_id": res.model, "input_tokens": res.usage.input_tokens, "output_tokens": 0, "latency_s": latency}
    if judgment == "account_for_new_payee":
        f, r = res.choices["fwd"], res.choices["rev"]
        avg = {k: (f.probabilities.get(k, 0) + r.probabilities.get(k, 0)) / 2 for k in OPTIONS}
        top = max(avg, key=avg.get)
        row.update(answer=top, p=avg[top], extra={"fwd": f.choice, "fwd_p": f.probabilities.get(f.choice),
                                                  "rev": r.choice, "rev_p": r.probabilities.get(r.choice),
                                                  "top3": sorted(avg.items(), key=lambda kv: -kv[1])[:3]})
    else:
        p = res.nouls["q"].noul
        row.update(answer=p >= 0.5, p=p)
        if judgment == "voucher_match":
            s = res.scores["score"]
            row["extra"] = {"score": s.score, "levels": s.probabilities}
    return row


# --- Claude ------------------------------------------------------------------------------------------
ACCOUNTS_BLOCK = "Accounts you can choose from (name: description):\n" + "\n".join(f"- {k}: {v}" for k, v in OPTIONS.items())


def claude_prompt(judgment, case):
    text = f"State:\n{json.dumps(case['state'], indent=1)}\n\nQuestion: {QUESTIONS[judgment]}"
    if judgment == "account_for_new_payee":
        schema = {"type": "object", "additionalProperties": False, "required": ["account", "p"], "properties": {
            "account": {"type": "string", "enum": list(OPTIONS)},
            "p": {"type": "number", "description": "Your probability, from 0 to 1, that this account is the correct one."}}}
    else:
        schema = {"type": "object", "additionalProperties": False, "required": ["answer", "p_yes"], "properties": {
            "answer": {"type": "string", "enum": ["yes", "no"]},
            "p_yes": {"type": "number", "description": "Your probability, from 0 to 1, that the correct answer is yes."}}}
    return text, schema


_anthropic = None


def claude_request(cfg, judgment, case):
    text, schema = claude_prompt(judgment, case)
    system = [{"type": "text", "text": SYSTEM}]
    if judgment == "account_for_new_payee":
        # The chart is the same on every call, so it sits in a cached system block, as it would in production.
        system.append({"type": "text", "text": ACCOUNTS_BLOCK, "cache_control": {"type": "ephemeral"}})
    kw = {"model": cfg["id"], "max_tokens": 2048, "system": system, "messages": [{"role": "user", "content": text}],
          "output_config": {"effort": cfg["effort"], "format": {"type": "json_schema", "schema": schema}}}
    if cfg["thinking"]:
        kw["thinking"] = cfg["thinking"]
    return kw


def call_claude(cfg, judgment, case):
    global _anthropic
    import anthropic
    if _anthropic is None:
        _anthropic = anthropic.Anthropic(max_retries=6)
    kw = claude_request(cfg, judgment, case)
    t = time.perf_counter()
    msg = _anthropic.messages.create(**kw)
    latency = time.perf_counter() - t
    u = msg.usage
    row = {"model_id": msg.model, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
           "cache_write_tokens": u.cache_creation_input_tokens or 0, "cache_read_tokens": u.cache_read_input_tokens or 0,
           "latency_s": latency, "stop_reason": msg.stop_reason}
    if msg.stop_reason != "end_turn":
        row["error"] = f"stop_reason {msg.stop_reason}"
        return row
    data = json.loads(next(b.text for b in msg.content if b.type == "text"))
    if judgment == "account_for_new_payee":
        row.update(answer=data["account"], p=min(max(float(data["p"]), 0.0), 1.0))
    else:
        row.update(answer=data["answer"] == "yes", p=min(max(float(data["p_yes"]), 0.0), 1.0))
    return row


# --- Dry run -----------------------------------------------------------------------------------------
def dry_run(models, cases, runs):
    """Count input tokens (Anthropic's free count endpoint when a key is set, else chars/3.5) and price the run."""
    out_guess = {"jev": 0, "haiku": 30, "sonnet": 30, "opus": 150}  # Opus can't turn thinking off
    total = 0.0
    for m in models:
        cfg, price = MODELS[m], PRICES[m]
        tokens = 0
        for j, rows in cases.items():
            sample = rows[:3]
            if cfg["provider"] == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
                import anthropic
                c = anthropic.Anthropic()
                per = []
                for case in sample:
                    kw = claude_request(cfg, j, case)
                    kw.pop("max_tokens")
                    per.append(c.messages.count_tokens(**kw).input_tokens)
                avg = sum(per) / len(per)
                how = "count_tokens"
            else:
                chars = []
                for case in sample:
                    if cfg["provider"] == "typesafe":
                        n = len(json.dumps(case["state"])) + len(QUESTIONS[j])
                        n = n * 2 + 2 * len(json.dumps(OPTIONS)) if j == "account_for_new_payee" else n
                    else:
                        text, schema = claude_prompt(j, case)
                        n = len(SYSTEM) + len(text) + len(json.dumps(schema)) + 1000  # structured-output overhead guess
                        n += len(ACCOUNTS_BLOCK) if j == "account_for_new_payee" else 0
                    chars.append(n)
                avg = sum(chars) / len(chars) / 3.5
                how = "chars/3.5"
            tokens_j = avg * len(rows) * runs
            cost_j = (tokens_j * price["input"] + out_guess[m] * len(rows) * runs * price["output"]) / 1e6
            print(f"  {m:7s} {j:22s} {len(rows):3d} cases x{runs}  ~{avg:6.0f} in-tokens/call ({how})  ~${cost_j:.3f}")
            tokens += tokens_j
            total += cost_j
    print(f"  estimated total: ${total:.2f}")
    return total


# --- Runner ------------------------------------------------------------------------------------------
_lock = threading.Lock()


def done_keys(model):
    path = RAW / f"{model}.jsonl"
    keys = set()
    if path.exists():
        for l in path.read_text().splitlines():
            r = json.loads(l)
            if not r.get("error"):
                keys.add((r["case_id"], r["run"]))
    return keys


def run_model(model, cases, runs, workers):
    cfg = MODELS[model]
    fn = call_jev if cfg["provider"] == "typesafe" else call_claude
    done = done_keys(model)
    jobs = [(j, c, k) for k in range(runs) for j, rows in cases.items() for c in rows if (c["id"], k) not in done]
    random.Random(7).shuffle(jobs)
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / f"{model}.jsonl"
    price = PRICES[model]
    spent = [0.0, 0]

    def one(job):
        j, c, k = job
        row = {"model": model, "judgment": j, "case_id": c["id"], "run": k, "ts": datetime.now(timezone.utc).isoformat()}
        try:
            row.update(fn(cfg, j, c))
        except Exception as e:  # logged and retried on the next invocation
            row["error"] = f"{type(e).__name__}: {e}"[:500]
        row["cost_usd"] = sum(row.get(f"{k}_tokens", 0) * price[k] for k in ("input", "output", "cache_write", "cache_read")) / 1e6
        with _lock:
            with path.open("a") as f:
                f.write(json.dumps(row) + "\n")
            spent[0] += row["cost_usd"]
            spent[1] += 1
            if spent[1] % 50 == 0 or row.get("error"):
                print(f"  {model}: {spent[1]}/{len(jobs)} ${spent[0]:.4f}" + (f"  ERROR {row['error'][:120]}" if row.get("error") else ""), flush=True)

    print(f"{model}: {len(jobs)} calls to make ({len(done)} already logged)", flush=True)
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, jobs))
    print(f"{model}: done, ${spent[0]:.4f} this invocation", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="jev,haiku,sonnet,opus")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--limit", type=int, help="first N cases per judgment (pilot)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    models = a.models.split(",")
    cases = load_cases(a.limit)
    if a.dry_run:
        dry_run(models, cases, a.runs)
        return
    for m in models:
        key = "TYPESAFE_API_KEY" if MODELS[m]["provider"] == "typesafe" else "ANTHROPIC_API_KEY"
        if not os.environ.get(key):
            sys.exit(f"{key} is not set (see the docstring)")
    for m in models:
        run_model(m, cases, a.runs, a.workers)


if __name__ == "__main__":
    main()
