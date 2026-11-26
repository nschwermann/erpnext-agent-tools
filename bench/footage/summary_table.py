"""The cross-model summary the video's slide is drawn from: bench/footage/summary.csv and summary.json.

    python3 bench/footage/summary_table.py
"""

import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import report as R  # noqa: E402

OUT = Path(__file__).parent
rows, groups = [], defaultdict(list)
for r in R.load():
    if r.get("agent"):
        groups[(r["volume"], r["_variant"])].append(R.agent_row(r))
for (volume, variant), xs in sorted(groups.items(), key=lambda k: (k[0][0], k[0][1])):
    cost = [x["cost"] for x in xs]
    total = lambda f: sum(x["score"][f] for x in xs)
    proposed = total("agent_proposed_lines")
    rows.append({
        "lines_per_month": volume,
        "model": R.label(variant).split(" ")[0] + " " + R.label(variant).split(" ")[1],
        "variant": R.label(variant).split(" ", 2)[2] if len(R.label(variant).split(" ")) > 2 else "baseline",
        "runs": len(xs),
        "cost_per_month_usd": round(statistics.mean(cost), 4),
        "cost_per_month_min_usd": round(min(cost), 4),
        "cost_per_month_max_usd": round(max(cost), 4),
        "cost_per_year_usd": round(12 * statistics.mean(cost), 2),
        "leftover_lines_per_run": round(statistics.mean(x["leftovers"] for x in xs), 1),
        "agent_proposals_right": total("agent_correct"),
        "agent_proposals": proposed,
        "agent_precision": round(total("agent_correct") / max(1, proposed), 3),
        "declined_when_should": total("agent_declined_when_should"),
        "should_decline": total("agent_should_decline"),
        "missed": total("agent_missed"),
        "must_propose": total("agent_must_propose"),
        "engine_filed_share": round(statistics.mean(x["score"]["engine_filed_share"] for x in xs), 3),
        "engine_accuracy": round(statistics.mean(x["score"]["engine_accuracy"] for x in xs), 3),
    })
with open(OUT / "summary.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
(OUT / "summary.json").write_text(json.dumps({
    "source": "bench/results/raw (claude -p --bare, Claude Code 2.1.332, list prices, December 2026 synthetic statements)",
    "notes": {"limit": "run_rules asks for 5,000 lines; without it, 1,000-line runs only see about half the queue",
              "compact": "smaller tool results (no indentation, no nulls, trimmed list_accounts)",
              "effort low": "claude --effort low"},
    "rows": rows}, indent=1))
for r in rows:
    print(f"{r['lines_per_month']:>5} {r['model']:<11} {r['variant']:<10} ${r['cost_per_month_usd']:.3f}/mo  "
          f"{r['agent_proposals_right']}/{r['agent_proposals']} right  declined {r['declined_when_should']}/{r['should_decline']}")
