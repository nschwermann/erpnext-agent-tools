"""Re-score every raw run with the current score.py, against the truth as preregistered and as amended.

    uv run python bench/rescore.py            # prints the table; writes results/rescore.json

The raw files are left as they are. Runs before the bank-queue fix were scored at the time from the
rules engine's run response (its filed and left lists); score.py now reads the proposals by bank line,
which gives the same split for those runs, since the engine filed only through that one call.
"""

from __future__ import annotations

import glob
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from score import score  # noqa: E402

KEYS = ("engine_proposals", "engine_correct", "engine_wrong", "agent_proposed_lines", "agent_correct", "agent_wrong",
        "agent_declined_when_should", "agent_should_decline", "agent_missed")


def main() -> None:
    groups = defaultdict(lambda: {"runs": 0, "stored": defaultdict(int), "prereg": defaultdict(int), "amended": defaultdict(int)})
    for f in sorted(glob.glob(str(HERE / "results/raw/v*/*/set*-r*.json.gz"))):
        if f.endswith(".stream.jsonl.gz"):
            continue
        run = json.load(gzip.open(f))
        truth = [json.loads(line) for line in
                 (HERE / "data" / f"v{run['volume']}" / f"set{run['set']}" / "truth.jsonl").read_text().splitlines()]
        g = groups[str(Path(f).parent.relative_to(HERE / "results/raw"))]
        g["runs"] += 1
        for label, h in (("stored", run["score"]["headline"]), ("prereg", score(run, truth, amended=False)["headline"]),
                         ("amended", score(run, truth)["headline"])):
            for k in KEYS:
                g[label][k] += h.get(k, 0)
    out = {name: {"runs": g["runs"], **{label: dict(g[label]) for label in ("stored", "prereg", "amended")}}
           for name, g in groups.items()}
    (HERE / "results/rescore.json").write_text(json.dumps(out, indent=1))
    print("| Runs | n | Engine right / wrong: stored, now, amended | Agent right / wrong: stored, now, amended "
          "| Agent declined when it should: stored, now, amended |")
    print("|---|---|---|---|---|")
    for name, g in out.items():
        s, p, a = g["stored"], g["prereg"], g["amended"]
        print(f"| {name} | {g['runs']} | {s['engine_correct']}/{s['engine_wrong']}, {p['engine_correct']}/{p['engine_wrong']}, "
              f"{a['engine_correct']}/{a['engine_wrong']} | {s['agent_correct']}/{s['agent_wrong']}, {p['agent_correct']}/"
              f"{p['agent_wrong']}, {a['agent_correct']}/{a['agent_wrong']} | {s['agent_declined_when_should']}/"
              f"{s['agent_should_decline']}, {p['agent_declined_when_should']}/{p['agent_should_decline']}, "
              f"{a['agent_declined_when_should']}/{a['agent_should_decline']} |")


if __name__ == "__main__":
    main()
