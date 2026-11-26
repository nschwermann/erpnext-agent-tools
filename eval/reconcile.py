"""Recount the input tokens of a sample of logged Claude calls with Anthropic's free count_tokens endpoint.

The report prices every call from the token counts the Messages API returned. This is an independent check on the input
side: the identical request goes to count_tokens, and the two counts are compared. It can't check output or thinking
tokens, which only the Messages response reports. Writes eval/<version>/reconcile.json, which the report reads.

    export ANTHROPIC_API_KEY=...
    uv run --no-project --with anthropic python eval/reconcile.py --version v2 --sample 20
"""
import argparse
import json
import random
import statistics

import run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v2", choices=["v2"])
    ap.add_argument("--sample", type=int, default=20, help="calls per model and judgment")
    a = ap.parse_args()
    run.use_version(a.version)
    import anthropic
    client = anthropic.Anthropic(max_retries=6)
    cases = {j: {c["id"]: c for c in rows} for j, rows in run.load_cases().items()}
    out = []
    for m, cfg in run.MODELS.items():
        if cfg["provider"] != "anthropic":
            continue
        logged = [json.loads(l) for l in (run.RAW / f"{m}.jsonl").read_text().splitlines()]
        logged = [r for r in logged if not r.get("error")]
        for j in run.JUDGMENTS:
            rows = [r for r in logged if r["judgment"] == j]
            sample = random.Random(f"20261125:{m}:{j}").sample(rows, min(a.sample, len(rows)))
            pairs = []
            for r in sample:
                kw = run.claude_request(cfg, j, cases[j][r["case_id"]])
                kw.pop("max_tokens")
                counted = client.messages.count_tokens(**kw).input_tokens
                pairs.append((r["input_tokens"] + r.get("cache_read_tokens", 0) + r.get("cache_write_tokens", 0), counted))
            lg, ct = statistics.mean(p[0] for p in pairs), statistics.mean(p[1] for p in pairs)
            out.append({"model": m, "judgment": j, "n": len(pairs), "logged": lg, "counted": ct, "ratio": ct / lg})
            print(f"{m:7s} {j:22s} n={len(pairs)} logged {lg:.1f} counted {ct:.1f} ratio {ct / lg:.3f}", flush=True)
    overall = sum(r["counted"] * r["n"] for r in out) / sum(r["logged"] * r["n"] for r in out)
    note = ("A ratio of 1 means the logged input counts, and so the input side of the cost, match what Anthropic counts "
            "for the same request. count_tokens is documented as an estimate, so a small gap would not by itself mean an error.")
    (run.RAW.parent / "reconcile.json").write_text(json.dumps({"rows": out, "overall_ratio": overall, "note": note}, indent=1) + "\n")
    print(f"overall ratio {overall:.3f}; wrote {run.RAW.parent / 'reconcile.json'}")


if __name__ == "__main__":
    main()
