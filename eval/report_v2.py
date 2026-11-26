"""Score eval/v2/raw/*.jsonl and write eval/v2/report.md and eval/v2/label_review.md.

    python eval/report.py --version v2

v2 keeps v1's scoring (the functions are imported from report.py) and adds what v1 lacked:
- every reported number comes from the held-out test split; thresholds and bands are chosen on dev;
- Wilson 95% intervals for proportions, with the case (not the call) as the unit;
- a paired bootstrap over cases for Brier and for differences between models, with a Holm check;
- the label-review list (cases where 3 or more of the 4 models agree against the label).
The method is fixed in eval/v2/PREREGISTRATION.md. The written conclusions come from FINDINGS_V2 in eval/findings.py.
"""
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import report as R
import run

HERE = Path(__file__).parent
V2 = HERE / "v2"
OUT, REVIEW, RECONCILE = V2 / "report.md", V2 / "label_review.md", V2 / "reconcile.json"
# Who made the decisions in label_review.md. Nathan chose not to adjudicate the synthetic labels himself (the true label of
# a made-up case is only what its author intended) and had the reviewing agent decide them, on one stated rule.
ADJUDICATOR = ("an AI agent (Claude Opus 5.5, the same family as the case author), on one rule: a business name that shares distinctive words in the same trade is debatable, two different personal names are not a match, and anything names alone can't settle is debatable; Nathan approved applying its calls rather than reviewing each case")
ORDER, NAMES, BAR = R.ORDER, R.NAMES, R.BAR
B, SEED = 10_000, 20261125
PAIRS = [("jev", "haiku"), ("jev", "sonnet"), ("jev", "opus"), ("haiku", "sonnet"), ("haiku", "opus"), ("sonnet", "opus")]
CASCADES = [("jev", "haiku"), ("jev", "sonnet"), ("jev", "opus"), ("haiku", "sonnet"), ("haiku", "opus")]
MAX_ESCALATED = 0.30
ADJ_SUMMARY = ""
V1_RECS = {"same_payee": ["haiku"], "account_for_new_payee": ["sonnet"], "is_transfer": ["jev", "sonnet"], "voucher_match": ["haiku"]}


# --- statistics ----------------------------------------------------------------------------------------
def wilson(p, n, z=1.96):
    """Wilson score interval for a proportion p observed over n independent units."""
    if p is None or not n:
        return None
    d = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def ci(lo_hi):
    return "" if not lo_hi else f" [{100 * lo_hi[0]:.1f}, {100 * lo_hi[1]:.1f}]"


def pct_ci(p, lo_hi):
    return R.pct(p) + ci(lo_hi)


def percentile(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(q * len(xs))))]


class Boot:
    """One set of bootstrap resamples of a judgment's test cases, shared by every model so differences are paired."""

    def __init__(self, case_ids, seed):
        self.ids = list(case_ids)
        r = random.Random(seed)
        n = len(self.ids)
        self.samples = [[r.randrange(n) for _ in range(n)] for _ in range(B)]

    def ratio(self, num, den):
        """Bootstrap distribution of sum(num)/sum(den) over resampled cases. num, den: {case_id: value}."""
        nv = [num.get(c, 0.0) for c in self.ids]
        dv = [den.get(c, 0.0) for c in self.ids]
        out = []
        for s in self.samples:
            d = sum(dv[i] for i in s)
            out.append(sum(nv[i] for i in s) / d if d else float("nan"))
        return out


def per_case(rs, cases, fn):
    """{case_id: (sum of fn over that case's calls, number of calls)}."""
    acc = defaultdict(lambda: [0.0, 0])
    for r in rs:
        acc[r["case_id"]][0] += fn(r, cases[r["case_id"]])
        acc[r["case_id"]][1] += 1
    return acc


def interval(dist):
    d = [x for x in dist if x == x]
    return percentile(d, 0.025), percentile(d, 0.975)


def boot_p(dist):
    """Two-sided bootstrap p-value for 'the difference is 0'."""
    d = [x for x in dist if x == x]
    lo = sum(x <= 0 for x in d) / len(d)
    hi = sum(x >= 0 for x in d) / len(d)
    return min(1.0, max(2 * min(lo, hi), 1 / len(d)))


def holm(pvals):
    """Holm step-down at 0.05: {key: survives}."""
    keys = sorted(pvals, key=pvals.get)
    out, m, stop = {}, len(keys), False
    for i, k in enumerate(keys):
        if stop or pvals[k] > 0.05 / (m - i):
            stop = True
            out[k] = False
        else:
            out[k] = True
    return out


# --- loading -------------------------------------------------------------------------------------------
def load_version(cases_dir, raw_dir):
    """Cases and the last good row per (case, run), as report.load() does, from any version's folders."""
    cases = {}
    for j in run.JUDGMENTS:
        rows = [json.loads(l) for l in (cases_dir / f"{j}.jsonl").read_text().splitlines() if l.strip()]
        cases[j] = {c["id"]: c for c in rows}
    rows, errors = [], Counter()
    for m in ORDER:
        path = raw_dir / f"{m}.jsonl"
        if not path.exists():
            continue
        seen = {}
        for l in path.read_text().splitlines():
            r = json.loads(l)
            if r.get("error"):
                errors[m] += 1
                continue
            seen[(r["case_id"], r["run"])] = r
        rows += seen.values()
    for r in [r for r in rows if r["model"] == "jev" and r["judgment"] == "voucher_match" and r.get("extra")]:
        lv = r["extra"]["levels"]
        top = max(lv, key=lambda k: lv[k])
        rows.append({**r, "model": "jev-score", "answer": str(top) == "2", "p": float(lv.get("2", lv.get(2, 0)))})
    by = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r["judgment"]][r["model"]].append(r)
    return cases, by, errors


def split_of(cases, j):
    return lambda r: cases[j][r["case_id"]].get("split", "test" if not cases[j][r["case_id"]]["debatable"] else "debatable")


# --- metrics with intervals ----------------------------------------------------------------------------
def full_metrics(j, rs_test, rs_all, cases, boot):
    m = R.metrics(rs_test, cases)
    runs = len(rs_test) / max(1, m["cases"])
    m["runs_per_case"] = runs
    m["accuracy_ci"] = wilson(m["accuracy"], m["cases"])
    if j in run.YES_NO:
        yes = [r for r in rs_test if r["answer"]]
        pos = [r for r in rs_test if cases[r["case_id"]]["label"]]
        m["precision_ci"] = wilson(m["precision"], len(yes) / runs) if yes else None
        m["recall_ci"] = wilson(m["recall"], len(pos) / runs) if pos else None
    cons, n_full = R.consistency(rs_test)
    m["consistency_ci"] = wilson(cons, n_full)
    if j == "account_for_new_payee":
        sq = per_case(rs_test, cases, lambda r, c: (r["p"] - R.correct(r, c)) ** 2)
    else:
        sq = per_case(rs_test, cases, lambda r, c: (r["p"] - c["label"]) ** 2)
    m["brier_ci"] = interval(boot.ratio({k: v[0] for k, v in sq.items()}, {k: v[1] for k, v in sq.items()}))
    m["cost_per_1k"] = 1000 * statistics.mean(r["cost_usd"] for r in rs_all)
    lat = [r["latency_s"] for r in rs_all]
    m["p50"], m["p95"] = R.quantile(lat, 0.5), R.quantile(lat, 0.95)
    m["in_tokens"] = statistics.mean(r["input_tokens"] + r.get("cache_read_tokens", 0) + r.get("cache_write_tokens", 0) for r in rs_all)
    m["out_tokens"] = statistics.mean(r["output_tokens"] for r in rs_all)
    m["calls_all"] = len(rs_all)
    return m


def meets(j, m):
    return R.meets(j, m)


def clears(j, m):
    """Every test in the bar passes on the lower end of its Wilson interval."""
    if not m.get("consistency_ci") or m["consistency_ci"][0] < BAR["consistency"]:
        return False
    if j in run.YES_NO:
        return (m["accuracy_ci"][0] >= BAR["yes_no_accuracy"] and m.get("precision_ci") is not None
                and m["precision_ci"][0] >= BAR["yes_no_precision"])
    return m["accuracy_ci"][0] >= BAR["choice_accuracy"]


def acc_diff(j, a_rows, b_rows, cases, boot):
    """Accuracy of a minus accuracy of b on the same test cases: point, 95% interval, bootstrap p."""
    ca = per_case(a_rows, cases, lambda r, c: R.correct(r, c))
    cb = per_case(b_rows, cases, lambda r, c: R.correct(r, c))
    common = set(ca) & set(cb)
    da = boot.ratio({k: ca[k][0] for k in common}, {k: ca[k][1] for k in common})
    db = boot.ratio({k: cb[k][0] for k in common}, {k: cb[k][1] for k in common})
    d = [x - y for x, y in zip(da, db)]
    point = sum(ca[k][0] for k in common) / sum(ca[k][1] for k in common) - sum(cb[k][0] for k in common) / sum(cb[k][1] for k in common)
    lo, hi = interval(d)
    return {"diff": point, "lo": lo, "hi": hi, "p": boot_p(d), "significant": lo > 0 or hi < 0}


# --- cascades ------------------------------------------------------------------------------------------
def is_unsure(r, band):
    if r["judgment"] == "account_for_new_payee":
        return r["p"] < band
    return band[0] <= r["p"] <= band[1]


def cascade(cheap_rows, strong_rows, cases, band):
    c = {(r["case_id"], r["run"]): r for r in cheap_rows}
    s = {(r["case_id"], r["run"]): r for r in strong_rows}
    keys = [k for k in c if k in s]
    if not keys:
        return None
    esc = [k for k in keys if is_unsure(c[k], band)]
    final = [s[k] if k in esc else c[k] for k in keys]
    cost = statistics.mean(c[k]["cost_usd"] + (s[k]["cost_usd"] if is_unsure(c[k], band) else 0) for k in keys)
    out = {"accuracy": statistics.mean(R.correct(r, cases[r["case_id"]]) for r in final), "escalated": len(esc) / len(keys),
           "cost_per_1k": 1000 * cost, "n_cases": len({k[0] for k in keys})}
    if final[0]["judgment"] in run.YES_NO:
        out["precision"] = R.prec_rec(final, cases)[0]
    return out


def tune_band(j, cheap_dev, strong_dev, cases):
    """The pre-registered rule: highest dev accuracy among bands escalating at most 30% of dev calls; ties to fewer."""
    if j == "account_for_new_payee":
        grid = [round(0.30 + 0.05 * i, 2) for i in range(14)]
    else:
        grid = [(round(0.05 * a, 2), round(0.05 * b, 2)) for a in range(1, 11) for b in range(10, 20)]
    best = None
    for band in grid:
        c = cascade(cheap_dev, strong_dev, cases, band)
        if not c or c["escalated"] > MAX_ESCALATED:
            continue
        key = (c["accuracy"], -c["escalated"])
        if best is None or key > best[0]:
            best = (key, band, c)
    return best and (best[1], best[2])


def band_text(j, band):
    return f"P(top) < {band:.2f}" if j == "account_for_new_payee" else f"{band[0]:.2f} <= P(yes) <= {band[1]:.2f}"


def dev_threshold(j, dev_rows, test_rows, cases):
    """v1's 95%-precision threshold, chosen on dev, applied to test."""
    b = R.at_precision(dev_rows, cases) if dev_rows else None
    if not b:
        return None
    t = b["t"]
    if j == "account_for_new_payee":
        acc = [r for r in test_rows if r["p"] >= t]
        prec = statistics.mean(R.correct(r, cases[r["case_id"]]) for r in acc) if acc else None
        return {"t": t, "dev_precision": b["precision"], "precision": prec, "coverage": len(acc) / len(test_rows)}
    p, rec = R.prec_rec(test_rows, cases, pred=lambda r: r["p"] >= t)
    accy = statistics.mean((r["p"] >= t) == cases[r["case_id"]]["label"] for r in test_rows)
    return {"t": t, "dev_precision": b["precision"], "precision": p, "recall": rec, "accuracy": accy}


# --- label review --------------------------------------------------------------------------------------
def majority(rs):
    return Counter(str(r["answer"]) for r in rs).most_common(1)[0][0]


def against(j, case, maj):
    if j == "account_for_new_payee":
        return maj not in [case["label"], *case.get("acceptable", [])]
    return (maj == "True") != case["label"]


def show(j, ans):
    if j == "account_for_new_payee":
        return ans
    return "yes" if ans in ("True", True) else "no"


def context(j, case):
    s = case["state"]
    d = f"`{s['bank_line']['description']}` ({s['bank_line']['direction']})"
    if j == "same_payee":
        return f"{d} vs past payee \"{s['past_payee']['name']}\""
    if j == "voucher_match":
        v = s["voucher"]
        what = f"{v['voucher_type']} {v.get('payment_type', '')}".strip()
        acc = f", accounts {', '.join(v['accounts'])}" if v.get("accounts") else ""
        return f"{d} vs {what} \"{v['remark'].replace(chr(10), ' / ')}\"{acc}"
    if j == "is_transfer":
        return f"{d} in {s['bank_line']['account']}; company {case.get('profile')}"
    return d


def label_review(cases, by):
    out = {}
    for j in run.JUDGMENTS:
        rows = []
        for cid, c in cases[j].items():
            votes = {}
            for m in ORDER:
                rs = [r for r in by[j].get(m, []) if r["case_id"] == cid]
                if rs:
                    votes[m] = (majority(rs), statistics.mean(r["p"] for r in rs))
            n_against = sum(against(j, c, v[0]) for v in votes.values())
            if len(votes) == 4 and n_against >= 3:
                rows.append((c, votes, n_against))
        out[j] = rows
    return out


AUDIT_PER_JUDGMENT = 10


def read_decisions():
    """Decisions already written in label_review.md's last column, kept across regenerations: {case_id: text}."""
    out = {}
    if REVIEW.exists():
        for l in REVIEW.read_text().splitlines():
            cells = [c.strip() for c in l.strip().strip("|").split("|")]
            if len(cells) > 2 and cells[0][:3] in ("sp2", "ac2", "tr2", "vm2") and cells[-1]:
                out[cells[0]] = cells[-1]
    return out


def audit_sample(cases, review):
    """A seeded random sample of all test cases, drawn without regard to the models' answers, to estimate the label
    error rate without the flagged list's bias toward disagreement. It doesn't change when the run does."""
    out = {}
    for j in run.JUDGMENTS:
        pool = sorted(c for c, x in cases[j].items() if x["split"] == "test")
        out[j] = random.Random(f"{SEED}:audit:{j}").sample(pool, min(AUDIT_PER_JUDGMENT, len(pool)))
    return out


def adjudication(decisions, review, audit):
    """Agreement between the adjudicated labels and the case author's, on the flagged list and on the audit sample."""
    def tally(ids):
        d = [decisions[i].lower() for i in ids if i in decisions]
        keep = sum(x.startswith("keep") for x in d)
        return len(ids), len(d), keep
    flagged = [c["id"] for v in review.values() for c, _, _ in v]
    audited = [i for v in audit.values() for i in v]
    return {"flagged": tally(flagged), "audit": tally(audited)}


def adj_text(adj):
    (fn, fd, fk), (an, ad, ak) = adj["flagged"], adj["audit"]
    if not fd and not ad:
        return ("Adjudication: none yet (0 of %d flagged cases and 0 of %d audit cases decided). When decisions are in, this "
                "line reports how often the adjudicated label agrees with the case author's." % (fn, an))
    parts = []
    if fd:
        parts.append(f"on the flagged list, {fk} of {fd} decided cases kept the author's label ({R.pct(fk / fd)}); this list "
                     f"is chosen for disagreement, so it overstates the error rate")
    if ad:
        lo_hi = wilson(ak / ad, ad)
        parts.append(f"on the random audit sample, {ak} of {ad} agreed ({pct_ci(ak / ad, lo_hi)}), the unbiased estimate of "
                     f"label accuracy, though not an independent one: the adjudicator is the same model family as the case author")
    return "Adjudication so far: " + "; ".join(parts) + f". Undecided: {fn - fd} flagged, {an - ad} audit."


def write_label_review(cases, review, audit, decisions):
    L = []
    w = L.append
    total = sum(len(v) for v in review.values())
    w("# Label review: cases where 3 or more of the 4 models agree against the label\n")
    w("Generated by `eval/report_v2.py` from the v2 run. This is the adjudication list: every case, in any split, where the "
      "majority answer over 3 runs of at least 3 of the 4 models (Jev, Haiku, Sonnet, Opus) differs from the label. For the "
      "account choice, an answer listed as acceptable on a debatable case doesn't count as against.\n")
    w("**How to review.** Read the case as the model saw it, then decide: **keep** the label (the models are wrong), **change** "
      "it (the label is wrong; give the new one), or **debatable** (move it to the separate set). Write the decision in the "
      "last column. The report scores the labels as built until a decision is made. Models agreeing is evidence, not proof: "
      "three models from one family can share a blind spot.\n")
    sp = Counter(c["split"] for v in review.values() for c, _, _ in v)
    w(f"**{total} cases to review**: {sp['test']} test, {sp['dev']} dev and {sp['debatable']} already in the debatable set. "
      "By judgment: " + ", ".join(f"{j} {len(v)}" for j, v in review.items()) + ". A scored case that changes label moves "
      "the test numbers; a debatable one doesn't.\n")
    for j, rows in review.items():
        w(f"## {j} ({len(rows)})\n")
        if not rows:
            w("None.\n")
            continue
        w("| Case | Split | Case as given | Label | Note | " + " | ".join(NAMES[m] for m in ORDER) + " | Decision |")
        w("|---|---|---|---|---|" + "---|" * len(ORDER) + "---|")
        for c, votes, n in sorted(rows, key=lambda x: (x[0]["split"], x[0]["id"])):
            lab = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            if c.get("acceptable"):
                lab += f" (or {', '.join(c['acceptable'])})"
            cells = [f"{show(j, votes[m][0])} ({votes[m][1]:.2f})" for m in ORDER]
            w(f"| {c['id']} | {c['split']} | {context(j, c)} | {lab} | {c['note']} | " + " | ".join(cells) +
              f" | {decisions.get(c['id'], '')} |")
        w("")
    w("## Random audit sample\n")
    w(f"{AUDIT_PER_JUDGMENT} test cases per judgment, drawn at random (seed {SEED}) from all test cases, without regard to "
      "what the models answered. The list above is chosen for disagreement, so its agreement rate overstates how often labels "
      "are wrong. This sample isn't, so the share of it whose label survives review is the honest estimate of label accuracy "
      "(with only 40 cases, a rough one). The models' answers aren't shown here on purpose: decide each from the case alone. "
      "A case can appear in both lists; one decision covers both.\n")
    for j, ids in audit.items():
        w(f"**{j}**\n")
        w("| Case | Case as given | Label | Note | Decision |\n|---|---|---|---|---|")
        for i in ids:
            c = cases[j][i]
            lab = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            w(f"| {i} | {context(j, c)} | {lab} | {c['note']} | {decisions.get(i, '')} |")
        w("")
    w("Write decisions as `keep`, `change: <new label>` or `debatable`. Rerunning `python eval/report.py --version v2` keeps "
      "them and reports the agreement rate. Changing a label in the cases is a separate, deliberate edit to `cases_v2.py`.\n")
    REVIEW.write_text("\n".join(L) + "\n")
    return total


# --- verdict -------------------------------------------------------------------------------------------
JUDGMENT_NAMES = {"same_payee": "same_payee", "account_for_new_payee": "The account choice", "is_transfer": "is_transfer",
                  "voucher_match": "voucher_match"}


def adjudicated(j, cases_j, decisions):
    """The case author's labels with the adjudicator's decisions applied: `keep` keeps the label, `change: <label>` replaces it,
    `debatable` takes the case out of scoring. Returns (cases, number of labels changed, number made debatable)."""
    out, changed, dropped = {}, 0, 0
    for cid, c in cases_j.items():
        d = decisions.get(cid, "").strip()
        low = d.lower()
        if low.startswith("change"):
            new = d.split(":", 1)[1].strip() if ":" in d else ""
            if j in run.YES_NO:
                new = new.lower() in ("yes", "true", "y")
            if new != "" and new != c["label"]:
                c, changed = {**c, "label": new}, changed + 1
        elif low.startswith("debatable") and not c["debatable"]:
            c, dropped = {**c, "debatable": True, "split": "debatable"}, dropped + 1
        out[cid] = c
    return out, changed, dropped


def test_metrics(j, rows, cases_j):
    rs = [r for r in rows if cases_j[r["case_id"]]["split"] == "test" and not cases_j[r["case_id"]]["debatable"]]
    if not rs:
        return None
    m = R.metrics(rs, cases_j)
    m["accuracy_ci"] = wilson(m["accuracy"], m["cases"])
    m["runs"] = len(rs) / m["cases"]
    m["yes_calls"] = sum(1 for r in rs if r["answer"] is True)
    m["n_full"] = R.consistency(rs)[1]
    return m


def summary(j, m):
    p = f", precision {R.pct(m['precision'])}" if m.get("precision") is not None else ""
    return f"{pct_ci(m['accuracy'], m['accuracy_ci'])}{p}"


def build_verdict(cases, by, test, review, decisions, DIFF, boots):
    """The plan in one line per decision, generated from the test numbers and recomputed from the decisions in label_review.md."""
    L, w = [], None
    w = L.append
    year = R.YEAR_LINES * R.MODEL_SHARE
    adj = {j: adjudicated(j, cases[j], decisions) for j in run.JUDGMENTS}
    n_changed = sum(v[1] for v in adj.values())
    n_dropped = sum(v[2] for v in adj.values())
    A = {j: {m: test_metrics(j, by[j][m], adj[j][0]) for m in ORDER if by[j].get(m)} for j in run.JUDGMENTS}
    cost = {j: {m: 1000 * statistics.mean(r["cost_usd"] for r in by[j][m]) for m in ORDER if by[j].get(m)} for j in run.JUDGMENTS}
    if decisions:  # significance on the adjudicated labels, so "no model is significantly better" stays true after review
        DIFF = {}
        for j in run.JUDGMENTS:
            cj = adj[j][0]
            keep = lambda rs: [r for r in rs if cj[r["case_id"]]["split"] == "test" and not cj[r["case_id"]]["debatable"]]
            DIFF[j] = {(a, b): acc_diff(j, keep(by[j][a]), keep(by[j][b]), cj, boots[j]) for a, b in PAIRS
                       if by[j].get(a) and by[j].get(b)}

    def better_than(j, m):
        return [b for (x, y), d in DIFF[j].items() for b in ([y] if x == m and d["significant"] and d["diff"] < 0 else
                                                             [x] if y == m and d["significant"] and d["diff"] > 0 else [])]

    # The pick: among models meeting the bar with no model significantly more accurate, the cheapest.
    pick = {}
    for j in run.JUDGMENTS:
        ok = [m for m in ORDER if A[j].get(m) and R.meets(j, A[j][m]) and not better_than(j, m)]
        pick[j] = min(ok, key=lambda m: cost[j][m]) if ok else None

    w("## Verdict\n")
    basis = (f"labels as the case author set them, with {sum(1 for _ in decisions)} decisions applied "
             f"({n_changed} changed, {n_dropped} made debatable) by {ADJUDICATOR}" if decisions else "labels as the case author set them; "
             "adjudication is still pending")
    w(f"For someone who reads only this section. Test set, 95% intervals in brackets; {basis}. The volume is "
      f"{R.YEAR_LINES:,} bank lines a year with {R.MODEL_SHARE:.0%} needing a model, so {year:.0f} calls per judgment.\n")
    w("**What the plan uses:**\n")
    for j in run.JUDGMENTS:
        m = pick[j]
        if m:
            how = "clears the bar with confidence" if clears_simple(j, A[j][m]) else "meets the bar"
            w(f"- **{JUDGMENT_NAMES[j]}: {NAMES[m]}.** {summary(j, A[j][m])}; {how}, and no model is significantly more accurate.")
        else:
            best = max((x for x in ORDER if A[j].get(x)), key=lambda x: A[j][x]["accuracy"])
            w(f"- **{JUDGMENT_NAMES[j]}: no model for now; look-alike matches go to a person.** No model meets the bar; the best, "
              f"{NAMES[best]}, scores {summary(j, A[j][best])}.")
    w("")
    w("**What is ruled out:**\n")
    jev_ok = [j for j in run.JUDGMENTS if A[j].get("jev") and R.meets(j, A[j]["jev"])]
    jev_prec = ", ".join(f"{j} {R.pct(A[j]['jev']['precision'])}" for j in run.JUDGMENTS if j in run.YES_NO and A[j].get("jev"))
    if not jev_ok:
        w(f"- **Jev, for all four.** It meets the bar on none. Its precision on \"yes\" is too low for a veto or a match "
          f"({jev_prec}), and its account choice scores {R.pct(A['account_for_new_payee']['jev']['accuracy'])} against a 90% bar.")
    else:
        w(f"- **Jev** meets the bar on {', '.join(jev_ok)}; it is ruled out elsewhere on precision ({jev_prec}).")
    opus_wins = [j for j in run.JUDGMENTS if ("sonnet", "opus") in DIFF[j] and DIFF[j][("sonnet", "opus")]["significant"]
                 and DIFF[j][("sonnet", "opus")]["diff"] < 0]
    ratio = statistics.mean(cost[j]["opus"] / cost[j]["sonnet"] for j in run.JUDGMENTS)
    if not opus_wins:
        w(f"- **Opus 5.5.** Never significantly more accurate than Sonnet, at about {ratio:.1f} times the cost.")
    else:
        w(f"- **Opus 5.5** is significantly better than Sonnet on {', '.join(opus_wins)}; reconsider it there.")
    lines = []
    for j in run.JUDGMENTS:
        m = pick[j]
        if m != "sonnet" or "haiku" not in test[j]:
            continue
        cj = adj[j][0]
        keep = lambda rs: [r for r in rs if cj[r["case_id"]]["split"] == "test" and not cj[r["case_id"]]["debatable"]]
        c = cascade(keep(by[j]["haiku"]), keep(by[j]["sonnet"]), cj, R.UNSURE_CHOICE if j == "account_for_new_payee" else R.UNSURE_YES_NO)
        save = (cost[j]["sonnet"] - c["cost_per_1k"]) / 1000 * year
        lines.append((j, c, save, c["accuracy"] < A[j]["sonnet"]["accuracy"]))
    if lines and all(worse for *_, worse in lines):
        w("- **Haiku first, escalating to Sonnet when unsure.** It scores below Sonnet alone on every judgment it could "
          "serve (" + "; ".join(f"{j} {R.pct(c['accuracy'])} against {R.pct(A[j]['sonnet']['accuracy'])}" for j, c, _, _ in lines) +
          f") and would save about {R.money(sum(s for _, _, s, _ in lines))} a year in all. Not worth a second code path.")
    elif lines:
        keep = [j for j, c, s, worse in lines if not worse]
        w(f"- **Haiku first** matches or beats Sonnet alone on {', '.join(keep)}; it stays an option there, and is ruled out "
          f"elsewhere.")
    w("")
    total = sum(cost[j][pick[j]] / 1000 * year for j in run.JUDGMENTS if pick[j])
    w("**What it costs:** " + ", ".join(f"{JUDGMENT_NAMES[j] if j != 'account_for_new_payee' else 'account choice'} "
                                         f"{R.money(cost[j][pick[j]] / 1000 * year)}" for j in run.JUDGMENTS if pick[j]) +
      f": about **{R.money(total)} a year** at list price"
      + ("" if all(pick.values()) else ", with voucher_match costing a person's review time instead of model calls") + ".\n")
    w("**What is still provisional, and what would change it:**\n")
    pos = sum(1 for c in adj["is_transfer"][0].values() if c["split"] == "test" and not c["debatable"] and c["label"])
    need = math.ceil(0.95 * 1.96 ** 2 / 0.05)
    if pos < need:
        w(f"- **is_transfer** can't clear the bar with confidence yet: precision is measured on {pos} real transfer cases, "
          f"and even a perfect score needs about 75 (at least {need}) for its interval to clear 95%. Adding own-account "
          f"cases would settle it.")
    vm = "voucher_match"
    open_flags = [c["id"] for c, _, _ in review[vm] if c["split"] == "test" and c["id"] not in decisions]
    if open_flags and A[vm].get("sonnet"):
        flipped = {k: ({**v, "label": not v["label"]} if k in open_flags else v) for k, v in adj[vm][0].items()}
        fm = test_metrics(vm, by[vm]["sonnet"], flipped)
        res = "meets the bar" if R.meets(vm, fm) else "still misses the bar"
        w(f"- **voucher_match** depends on the label review: if the {len(open_flags)} flagged test labels still undecided "
          f"are reversed, Sonnet reaches {R.pct(fm['accuracy'])} / {R.pct(fm['precision'])} and {res}.")
    elif A[vm].get("sonnet"):
        w(f"- **voucher_match**: every flagged test label has been decided; the line above already uses the adjudicated labels.")
    undecided = sum(1 for v in review.values() for c, _, _ in v if c["id"] not in decisions)
    if undecided:
        w(f"- **All labels** were set by the case author, an AI agent; {undecided} flagged cases and the 40-case audit sample "
          f"await a decision in `label_review.md`. This section recomputes from the decisions.")
    w("- **The agent loop's own cost** (the agent that works the queue, not these judgments) is measured separately, in "
      "`bench/`.")
    w("")
    return L


def clears_simple(j, m):
    """The bar on the lower end of each Wilson interval (cases as the unit), as `clears` does."""
    if m["consistency"] is None or wilson(m["consistency"], m["n_full"])[0] < BAR["consistency"]:
        return False
    if j in run.YES_NO:
        prec_ci = wilson(m["precision"], m["yes_calls"] / m["runs"]) if m.get("precision") is not None else None
        return m["accuracy_ci"][0] >= BAR["yes_no_accuracy"] and prec_ci is not None and prec_ci[0] >= BAR["yes_no_precision"]
    return m["accuracy_ci"][0] >= BAR["choice_accuracy"]


# --- report --------------------------------------------------------------------------------------------
def main():
    run.use_version("v2")
    cases, by, errors = load_version(run.CASES, run.RAW)
    v1_cases, v1_by, _ = load_version(HERE / "cases", HERE / "results" / "raw")
    models_present = [m for m in ORDER if any(by[j].get(m) for j in run.JUDGMENTS)]
    S = {j: split_of(cases, j) for j in run.JUDGMENTS}
    test = {j: {m: [r for r in rs if S[j](r) == "test"] for m, rs in by[j].items()} for j in run.JUDGMENTS}
    dev = {j: {m: [r for r in rs if S[j](r) == "dev"] for m, rs in by[j].items()} for j in run.JUDGMENTS}
    boots = {j: Boot(sorted({c for c, x in cases[j].items() if x["split"] == "test"}), f"{SEED}:{j}") for j in run.JUDGMENTS}
    M = {j: {m: full_metrics(j, test[j][m], by[j][m], cases[j], boots[j]) for m in by[j] if test[j].get(m)} for j in run.JUDGMENTS}
    V1M = {j: {m: R.metrics(rs, v1_cases[j]) for m, rs in v1_by[j].items() if rs} for j in run.JUDGMENTS}
    DIFF = {j: {(a, b): acc_diff(j, test[j][a], test[j][b], cases[j], boots[j]) for a, b in PAIRS if a in M[j] and b in M[j]}
            for j in run.JUDGMENTS}
    HOLM = {j: holm({k: v["p"] for k, v in DIFF[j].items()}) for j in run.JUDGMENTS}
    review = label_review(cases, by)
    decisions = read_decisions()
    audit = audit_sample(cases, review)
    n_review = write_label_review(cases, review, audit, decisions)
    global ADJ_SUMMARY, DECIDED
    ADJ_SUMMARY = adj_text(adjudication(decisions, review, audit))
    DECIDED = bool(decisions)

    def sig_better(j, m):
        """Models significantly more accurate than m on test."""
        out = []
        for (a, b), d in DIFF[j].items():
            if a == m and d["significant"] and d["diff"] < 0:
                out.append(b)
            if b == m and d["significant"] and d["diff"] > 0:
                out.append(a)
        return out

    L = []
    w = L.append
    n = {j: Counter(c["split"] for c in cases[j].values()) for j in run.JUDGMENTS}
    w("# Judgment eval v2: Jev against Claude Haiku, Sonnet and Opus\n")
    w("Generated by `eval/report.py --version v2` from `eval/v2/raw/*.jsonl`. Cases: `eval/v2/cases/` (synthetic, built by "
      "`eval/build_cases.py --version v2` from `eval/cases_v2.py`: the Intuit QBO sandbox company's vendors, customers, voucher "
      "formats and chart, plus invented local businesses and national chains). Every case ran 3 times per model. The method "
      "was fixed before the run in [`PREREGISTRATION.md`](PREREGISTRATION.md); two later changes, neither touching cases, labels "
      "or analysis rules, are in [`AMENDMENTS.md`](AMENDMENTS.md). v1 is unchanged in [`../results/report.md`](../results/report.md).\n")
    w("| Judgment | Scored cases | Dev (choose thresholds) | Test (every number below) | Debatable (scored separately) |")
    w("|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        w(f"| {j} | {n[j]['dev'] + n[j]['test']} | {n[j]['dev']} | {n[j]['test']} | {n[j]['debatable']} |")
    w("")
    if errors:
        w("Calls that errored and were retried: " + ", ".join(f"{NAMES[m]} {k}" for m, k in errors.items()) + ".\n")
    short = {m: sum(1 for j in run.JUDGMENTS for c in cases[j] if len([r for r in by[j].get(m, []) if r["case_id"] == c]) < 3)
             for m in models_present}
    if any(short.values()):
        w("Cases with fewer than 3 logged runs: " + ", ".join(f"{NAMES[m]} {k}" for m, k in short.items() if k) + ".\n")

    w("## How to read this report\n")
    w("**What it's for.** The rules engine calls no model. It decides a bank line from bank rules, transfers it can pair, exact "
      "voucher matches and the payee's own history, and the server scores each decision. This eval covers the four questions "
      "code can't settle alone, and picks which model, if any, to call for them:\n")
    w("| Judgment | The question | When code can't settle it |\n|---|---|---|")
    w("| same_payee | Is this bank line from the payee in the history row? (EDD vs EDDIE BAUER) | The payee index matched only "
      "some of the words. A wrong yes merges two payees' histories, so this is a veto. |")
    w("| account_for_new_payee | Which account does this line belong to? | The payee has no bank rule and no history. |")
    w("| is_transfer | Is this a transfer between the company's own accounts, or a payment to one of its cards? | The other side "
      "isn't imported, so there's no mirror line to pair, and the description doesn't name an account code can match. |")
    w("| voucher_match | Code found a voucher with the same amount and date. Is it the same transaction? | Look-alike names "
      "(Hall of Fame vs Hall Properties). |")
    w("")
    w("**The headline columns:**\n")
    w("- **Accuracy:** the share of answers that were right, over every scored test case and all 3 runs.")
    w("- **P / R:** precision and recall on \"yes\".")
    w("  - **Precision** is how often a \"yes\" was right. A wrong yes proposes a wrong action: merged payees, a wrong match, a "
      "false transfer.")
    w("  - **Recall** is how many of the real yeses were found. A missed yes only sends the line to a person. The bar is on "
      "precision, not recall, for this reason.")
    w("- **Brier:** the mean of (stated probability - outcome)^2. 0 is perfect; 0.25 is what always saying 50% gets. Lower is better.")
    w("- **Cons. (consistency):** the share of cases where all 3 runs gave the same answer.")
    w("- **$ / 1k:** the cost of 1,000 calls at list price (see Prices). **p50 / p95:** median and 95th-percentile time per call.")
    w("")
    w("**The numbers in brackets are 95% confidence intervals.** v1 showed none; this is the main thing v2 adds.\n")
    w("- **What one means.** If the eval were rerun on a fresh set of cases drawn the same way, the true accuracy would fall "
      "inside the interval about 95 times in 100. A wide interval means the set is too small to pin the number down.")
    w("- **Why the sample size is the number of cases, not calls.** The 3 runs of a case aren't independent: most models give "
      "the same answer every time. 150 cases asked 3 times carry about as much information as 150 cases, not 450. Treating "
      "calls as independent would make the intervals look about 1.7 times narrower than they are.")
    w("- **Proportions** (accuracy, precision, recall, consistency) use the **Wilson** interval, which behaves well near 0% and "
      "100%, where most of these numbers sit. (The textbook p +/- 1.96 x sqrt(p(1-p)/n) collapses to zero width at 100%.)")
    w("- **Brier** has no simple formula for its interval. It uses a **bootstrap**: draw the test cases again with replacement "
      "10,000 times, recompute the score each time, and take the middle 95% of the results.")
    w("- **Two models' intervals overlapping doesn't mean their difference is noise**, and not overlapping isn't the test either. "
      "The test is the interval of the *difference*, from a *paired* bootstrap: both models are rescored on the same resampled "
      "cases, which cancels out how hard the drawn cases happen to be. See Significance.\n")
    w("**The dev/test split.** v1 chose its escalation bands on the same cases it then reported, which flatters the bands: a band "
      "picked to fit 50 cases will look better on those 50 than on new ones. v2 splits the cases before any model runs:\n")
    w("- **Dev (about 30%)** is only for choosing thresholds and bands.")
    w("- **Test (about 70%)** is for every number reported.")
    w("- The split is by whole group (a payee and its variants, or one description across three companies), so a near-copy of "
      "a test case is never in dev.")
    w("- It's fixed by a seed and stored in each case file.\n")
    w("**The bar** is v1's, fixed before either run. It's a project choice, not an industry standard. A row meets it only if every "
      "test passes on the test set:\n")
    w(f"- **Yes/no judgments:** accuracy of at least {R.pct(BAR['yes_no_accuracy'])}, precision of at least "
      f"{R.pct(BAR['yes_no_precision'])}, and consistency of at least {R.pct(BAR['consistency'])}.")
    w(f"- **The account choice:** top-1 accuracy of at least {R.pct(BAR['choice_accuracy'])}, and consistency of at least "
      f"{R.pct(BAR['consistency'])}.")
    w("- **Clears with confidence** is the stricter reading v2 adds: the lower end of each interval also clears the bar. A "
      "model that meets the bar but doesn't clear it with confidence could be below the bar in truth.\n")
    w(f"**Labels.** The case author, an AI agent (a Claude subagent running Opus 5.5, the same family as three of the four "
      f"models scored), set each label by construction when it wrote the case, before any model run. No person has reviewed "
      f"them case by case. [`label_review.md`](label_review.md) lists the {n_review} cases where 3 or more of the 4 models "
      f"agree against the label, plus a random audit sample, with a decision on each "
      + (f"by {ADJUDICATOR}. The tables below score the labels as the case author set them; the Verdict applies the decisions. " if DECIDED else
         "pending. Until then every score below uses the labels as the case author set them. ") + f"{ADJ_SUMMARY}\n")
    w("**Costs.** Costs are the token counts each API reported, multiplied by the published list price. See Prices for the "
      "reconciliation.\n")

    w("## How each model was asked\n")
    w("Exactly as in v1 (same model IDs, settings and request shapes), with one change: the is_transfer question.\n")
    w("- **Jev** (`jev-1.14.0`, TypeSafe System One API through `typesafe-sdk`): yes/no judgments as a **Noul** (P(yes)); the "
      "account as a **Choice** over the options, asked forward and reversed in one request and averaged; voucher_match also as "
      "a 3-level **Score** (its own row).")
    w("- **Claude** (Messages API, structured output via `output_config.format`): the same state as JSON plus the same question, "
      "answering `yes`/`no` with a self-reported P(yes), or an account from an enum with a self-reported probability. The "
      "chart sits in a cached system block.")
    w("- **Sampling:** temperature 0 isn't possible on these models. Haiku `thinking: disabled`; Sonnet `thinking: "
      "between_tools` (no tools, so no thinking); Opus adaptive thinking (it can't be turned off); all at `effort: low`.")
    w("- **Claude's probabilities are self-reported numbers in the JSON**, not token probabilities.")
    w("- **The is_transfer change.** v1 gave `company_accounts` as four names and didn't say what a card not on the list was. "
      "v2 gives each case a company's complete list of accounts, with banks and issuers, says which account the line is in, "
      "and states the rule in the question:\n")
    w(f"  > {run.QUESTIONS_V2['is_transfer']}\n")
    w("  The cases use three companies' account lists, so the same `AMEX EPAYMENT` is a transfer for the company with an Amex "
      "card and not for the two without one.\n")

    w("## Headline (test set)\n")
    w("Accuracy on scored test cases, all runs pooled, with 95% intervals in brackets. Meets = the bar on the point estimate; "
      "Confident = the bar on the interval's lower end.\n")
    w("| Judgment | Model | Accuracy | Precision | Recall | Brier | Cons. | $ / 1k | p50 / p95 | Meets | Confident |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m in [*ORDER, "jev-score"]:
            if m not in M[j]:
                continue
            x = M[j][m]
            p = pct_ci(x["precision"], x.get("precision_ci")) if "precision" in x else "n/a"
            rc = pct_ci(x["recall"], x.get("recall_ci")) if "recall" in x else "n/a"
            w(f"| {j} | {NAMES[m]} | {pct_ci(x['accuracy'], x['accuracy_ci'])} | {p} | {rc} | {x['brier']:.3f} "
              f"[{x['brier_ci'][0]:.3f}, {x['brier_ci'][1]:.3f}] | {pct_ci(x['consistency'], x['consistency_ci'])} | "
              f"{R.money(x['cost_per_1k'])} | {x['p50'] * 1000:.0f} / {x['p95'] * 1000:.0f} ms | {'yes' if meets(j, x) else 'no'} | "
              f"{'yes' if clears(j, x) else 'no'} |")
    w("")
    w(f"Test cases per judgment: " + ", ".join(f"{j} {n[j]['test']}" for j in run.JUDGMENTS) + ". With about 150 to 250 "
      "cases, an accuracy near 95% carries an interval about 3 to 4 points either side; one case moves it by 0.4 to 0.7 points.\n")

    w("## Significance: which differences are real\n")
    w("Accuracy of the first model minus the second, on the same test cases, with the 95% interval of the difference from a "
      "paired bootstrap. **Significant** means the interval excludes 0. With 24 comparisons, about one would look significant "
      "by chance at this level, so **Holm** marks the ones that survive a correction for the 6 comparisons within each "
      "judgment.\n")
    w("| Judgment | Comparison | Difference | 95% interval | Significant | Survives Holm |\n|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for (a, b), d in DIFF[j].items():
            w(f"| {j} | {NAMES[a]} - {NAMES[b]} | {100 * d['diff']:+.1f} pts | [{100 * d['lo']:+.1f}, {100 * d['hi']:+.1f}] | "
              f"{'yes' if d['significant'] else 'no'} | {'yes' if HOLM[j][(a, b)] else 'no'} |")
    w("")

    w("## When each comes into play\n")
    from findings import FINDINGS_V2
    ftext = FINDINGS_V2
    f_now, _, f_v1 = ftext.partition("<!-- v1 -->")
    w(f_now.strip() + "\n")

    w("## What changed from v1, and did the conclusions hold?\n")
    if f_v1.strip():
        w(f_v1.strip() + "\n")
    w("**What changed:**\n")
    w("| | v1 | v2 |\n|---|---|---|")
    w("| Scored cases | " + ", ".join(f"{j} {sum(not c['debatable'] for c in v1_cases[j].values())}" for j in run.JUDGMENTS) +
      " | " + ", ".join(f"{j} {n[j]['dev'] + n[j]['test']}" for j in run.JUDGMENTS) + " |")
    w("| Cases | Hand-written, mostly from the sandbox company | Generated by fixed rules from a hand-written spec: sandbox "
      "parties, invented local businesses and chains, each wrapped the way real feeds print them (SQ \\*, TST\\*, PAYPAL \\*, "
      "IN \\*, POS and CHECKCARD prefixes, BofA's DES:/ID:/INDN: ACH detail, store numbers, cities, truncation). Each case "
      "is tagged easy or hard by a fixed definition. |")
    w("| is_transfer context | 4 account names; the rule for an unlisted card unstated | A complete list with banks and issuers, "
      "for 3 companies; the rule stated; cases on both sides of it |")
    w("| voucher_match | Included opposite-direction vouchers | Only same-direction vouchers, since ERPNext never offers the "
      "others; adds easy unrelated-party cases, as real coincidences mostly are |")
    w("| Thresholds and bands | Chosen on the reported data | Chosen on dev, reported on test |")
    w("| Uncertainty | None shown | Wilson and bootstrap intervals, paired differences, Holm |")
    w("| Labels | Set by construction | The same, plus a review list for human adjudication |")
    w("")
    w("**Accuracy, v1 against v2 (test).** v1's intervals are computed the same way, to show how much v1 could and couldn't tell.\n")
    w("| Judgment | Model | v1 accuracy | v2 accuracy | v1 meets bar | v2 meets bar | v2 confident |")
    w("|---|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m in ORDER:
            if m not in M[j] or m not in V1M[j]:
                continue
            a, b = V1M[j][m], M[j][m]
            w(f"| {j} | {NAMES[m]} | {pct_ci(a['accuracy'], wilson(a['accuracy'], a['cases']))} | "
              f"{pct_ci(b['accuracy'], b['accuracy_ci'])} | {'yes' if R.meets(j, a) else 'no'} | {'yes' if meets(j, b) else 'no'} | "
              f"{'yes' if clears(j, b) else 'no'} |")
    w("")
    w("**v1's recommendations, tested by the pre-registered rule.** A recommendation holds if the model meets the bar on test and "
      "no other model is significantly more accurate. It holds with confidence if it also clears the bar on the interval.\n")
    w("| v1 recommendation | v2 result | Significantly more accurate | Verdict |\n|---|---|---|---|")
    for j, recs in V1_RECS.items():
        for m in recs:
            x = M[j].get(m)
            if not x:
                continue
            better = sig_better(j, m)
            verdict = ("fails" if not meets(j, x) else ("holds, with confidence" if clears(j, x) and not better
                                                         else "holds" if not better else "meets the bar, but another model is better"))
            p = f", precision {R.pct(x['precision'])}" if "precision" in x else ""
            w(f"| {j}: {NAMES[m]} | accuracy {pct_ci(x['accuracy'], x['accuracy_ci'])}{p} | "
              f"{', '.join(NAMES[b] for b in better) or 'none'} | {verdict} |")
    sonnet_all = all(meets(j, M[j]["sonnet"]) for j in run.JUDGMENTS if "sonnet" in M[j])
    others_all = [m for m in ORDER if m != "sonnet" and all(m in M[j] and meets(j, M[j][m]) for j in run.JUDGMENTS)]
    w(f"| Sonnet 5.5 is the only model meeting the bar on all four | Sonnet meets all four: {'yes' if sonnet_all else 'no'}; "
      f"others meeting all four: {', '.join(NAMES[m] for m in others_all) or 'none'} | | "
      f"{'holds' if sonnet_all and not others_all else 'fails'} |")
    opus_better = [j for j in run.JUDGMENTS if ("sonnet", "opus") in DIFF[j] and DIFF[j][("sonnet", "opus")]["significant"]
                   and DIFF[j][("sonnet", "opus")]["diff"] < 0]
    w(f"| Opus 5.5 at low effort is no better than Sonnet | Opus significantly more accurate on: {', '.join(opus_better) or 'none'} | | "
      f"{'holds' if not opus_better else 'fails'} |")
    w("")

    w("### Cheapest model that meets the bar\n")
    w(f"Costs assume one call of that judgment per line that needs a model: {R.YEAR_LINES:,} lines a year (300 a month), about "
      f"{R.MODEL_SHARE:.0%} needing a model, so {R.YEAR_LINES * R.MODEL_SHARE:.0f} calls.\n")
    w("| Judgment | Cheapest meeting the bar | Cheapest clearing it with confidence | $ / 1k | A year (20%) |\n|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        ok = sorted([(x["cost_per_1k"], m) for m, x in M[j].items() if m in ORDER and meets(j, x)])
        conf = sorted([(x["cost_per_1k"], m) for m, x in M[j].items() if m in ORDER and clears(j, x)])
        if not ok:
            w(f"| {j} | none of the four | | | |")
            continue
        c, m = ok[0]
        w(f"| {j} | {NAMES[m]} | {NAMES[conf[0][1]] if conf else 'none'} | {R.money(c)} | "
          f"{R.money(c / 1000 * R.YEAR_LINES * R.MODEL_SHARE)} |")
    w("")
    w("### Cost of every model at the same volume\n")
    w("| Judgment | " + " | ".join(f"{NAMES[m]}: year (20%)" for m in models_present) + " |")
    w("|---|" + "---|" * len(models_present))
    for j in run.JUDGMENTS:
        w(f"| {j} | " + " | ".join(R.money(M[j][m]["cost_per_1k"] / 1000 * R.YEAR_LINES * R.MODEL_SHARE) if m in M[j] else ""
                                   for m in models_present) + " |")
    w("")

    w("### Escalation: cheap model first, strong model only when the cheap one is unsure\n")
    w("Simulated from the logged runs: each (case, run) takes the strong model's answer from the same run index when the cheap "
      "one is unsure. Two bands, both reported on test:\n")
    w(f"- **Fixed:** v1's band, untuned: {R.UNSURE_YES_NO[0]} <= P(yes) <= {R.UNSURE_YES_NO[1]}, or top probability below "
      f"{R.UNSURE_CHOICE} for the account.")
    w(f"- **Tuned on dev:** the band with the highest dev accuracy among those passing at most {MAX_ESCALATED:.0%} of dev calls "
      f"on, ties to fewer escalations. Its test numbers are what that choice is worth on new cases.\n")
    w("| Judgment | Cascade | Band | Test accuracy | Test precision | Escalated | $ / 1k | Dev accuracy (tuned) |")
    w("|---|---|---|---|---|---|---|---|")
    TUNED = {}
    for j in run.JUDGMENTS:
        for cheap, strong in CASCADES:
            if cheap not in test[j] or strong not in test[j]:
                continue
            fixed = R.UNSURE_CHOICE if j == "account_for_new_payee" else R.UNSURE_YES_NO
            c = cascade(test[j][cheap], test[j][strong], cases[j], fixed)
            ci_ = wilson(c["accuracy"], c["n_cases"])
            w(f"| {j} | {NAMES[cheap]} then {NAMES[strong]} | fixed {band_text(j, fixed)} | {pct_ci(c['accuracy'], ci_)} | "
              f"{R.pct(c.get('precision'))} | {R.pct(c['escalated'])} | {R.money(c['cost_per_1k'])} | |")
            tb = tune_band(j, dev[j][cheap], dev[j][strong], cases[j])
            if tb:
                band, cdev = tb
                c = cascade(test[j][cheap], test[j][strong], cases[j], band)
                TUNED[(j, cheap, strong)] = (band, cdev, c)
                w(f"| {j} | {NAMES[cheap]} then {NAMES[strong]} | tuned {band_text(j, band)} | "
                  f"{pct_ci(c['accuracy'], wilson(c['accuracy'], c['n_cases']))} | {R.pct(c.get('precision'))} | "
                  f"{R.pct(c['escalated'])} | {R.money(c['cost_per_1k'])} | {R.pct(cdev['accuracy'])} |")
    w("")

    w("## Calibration\n")
    w("The threshold that keeps precision at 95% or more, **chosen on dev and applied to test**. For yes/no: answer yes only when "
      "P(yes) >= t. For the account: accept the suggestion only when its probability >= t (coverage = share accepted). A test "
      "precision below 95% is the price of choosing t on one set and using it on another.\n")
    w("| Judgment | Model | t (from dev) | Dev precision | Test precision | Test recall or coverage |\n|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m in [*ORDER, "jev-score"]:
            if m not in M[j]:
                continue
            b = dev_threshold(j, dev[j].get(m, []), test[j][m], cases[j])
            if not b:
                w(f"| {j} | {NAMES[m]} | none reaches 95% on dev | | | |")
            elif j in run.YES_NO:
                w(f"| {j} | {NAMES[m]} | {b['t']:.2f} | {R.pct(b['dev_precision'])} | {R.pct(b['precision'])} | recall {R.pct(b['recall'])} |")
            else:
                w(f"| {j} | {NAMES[m]} | {b['t']:.2f} | {R.pct(b['dev_precision'])} | {R.pct(b['precision'])} | coverage {R.pct(b['coverage'])} |")
    w("")
    w("Reliability on test (stated probability bin: calls, how often it came true):\n")
    for j in run.JUDGMENTS:
        w(f"**{j}**\n")
        w("| Model | " + " | ".join(f"{b / 5:.1f}-{(b + 1) / 5:.1f}" for b in range(5)) + " |")
        w("|---|" + "---|" * 5)
        for m, x in M[j].items():
            cells = {k: (k2, f) for k, k2, f in x["reliability"]}
            w(f"| {NAMES[m]} | " + " | ".join((f"{cells[k][0]}: {cells[k][1]:.2f}" if k in cells else "")
                                             for k in [f"{b / 5:.1f}-{(b + 1) / 5:.1f}" for b in range(5)]) + " |")
        w("")

    w("## Accuracy by difficulty (test)\n")
    w("Each case is tagged by a fixed definition before the run (see `eval/README.md`). A yes is hard when the payee's name is "
      "abbreviated, truncated, squashed or buried in a processor format; a no is hard when it shares a distinctive word or a "
      "trade with the payee; an is_transfer case is hard when it reads like a transfer but the other side isn't on the "
      "company's list. Intervals are Wilson, over cases.\n")
    w("| Judgment | Difficulty | Test cases | " + " | ".join(NAMES[m] for m in ORDER) + " |")
    w("|---|---|---|" + "---|" * len(ORDER))
    for j in run.JUDGMENTS:
        for diff in ("easy", "hard"):
            ids = {c for c, x in cases[j].items() if x["split"] == "test" and x["difficulty"] == diff}
            cells = []
            for m in ORDER:
                rs = [r for r in test[j].get(m, []) if r["case_id"] in ids]
                if not rs:
                    cells.append("")
                    continue
                a = statistics.mean(R.correct(r, cases[j][r["case_id"]]) for r in rs)
                cells.append(pct_ci(a, wilson(a, len(ids))))
            w(f"| {j} | {diff} | {len(ids)} | " + " | ".join(cells) + " |")
    w("")
    w("The case mix, by split and label, is in `eval/v2/cases/manifest.json`. Hard cases are the majority on purpose: the "
      "engine only asks a model when its rules can't decide, so the lines a model sees skew hard. same_payee is asked when "
      "the payee index matched some of the words, so almost every \"no\" shares a word with the payee.\n")

    jev_acc = test["account_for_new_payee"].get("jev", [])
    if jev_acc:
        lab = lambda r: cases["account_for_new_payee"][r["case_id"]]["label"]
        fa = statistics.mean(r["extra"]["fwd"] == lab(r) for r in jev_acc)
        ra = statistics.mean(r["extra"]["rev"] == lab(r) for r in jev_acc)
        dis = statistics.mean(r["extra"]["fwd"] != r["extra"]["rev"] for r in jev_acc)
        w("### Jev option order\n")
        w(f"On the account Choice (test), forward order alone scored {R.pct(fa)}, reversed alone {R.pct(ra)}, averaged "
          f"{R.pct(M['account_for_new_payee']['jev']['accuracy'])}. The forward and reversed top choice differed on {R.pct(dis)} of calls.\n")

    w("## Label review\n")
    sp = Counter(c["split"] for v in review.values() for c, _, _ in v)
    w(f"**{n_review} cases** have at least 3 of the 4 models agreeing against the label ({sp['test']} test, {sp['dev']} dev, "
      f"{sp['debatable']} debatable): " + ", ".join(f"{j} {len(v)}" for j, v in review.items()) + ". They are listed with each model's answer in "
      "[`label_review.md`](label_review.md), each kept, changed or marked debatable. No label was changed just because "
      "models disagreed. The file also holds a random audit sample of "
      f"{AUDIT_PER_JUDGMENT} test cases per judgment, drawn without regard to the models' answers, for an unbiased estimate "
      "of label accuracy.\n")
    w(ADJ_SUMMARY + "\n")
    for j, rows in review.items():
        sc = [c for c, v, k in rows if c["split"] == "test"]
        if sc:
            w(f"- **{j}:** {len(sc)} of them are test cases. If every one were relabeled, each model's test accuracy would shift "
              f"by up to {100 * len(sc) / n[j]['test']:.1f} points.")
    w("")

    w("## Debatable cases\n")
    w("Not in the scores above. The lean is the label as built; for the account, \"ok\" means the majority answer is the lean "
      "or one of the listed alternatives. Each cell is the majority answer over 3 runs and the mean probability.\n")
    for j in run.JUDGMENTS:
        deb = [c for c in cases[j].values() if c["debatable"]]
        if not deb:
            continue
        w(f"**{j}**\n")
        w("| Case | Case as given | Lean | Why debatable | " + " | ".join(NAMES[m] for m in models_present) + " |")
        w("|---|---|---|---|" + "---|" * len(models_present))
        for c in deb:
            cells = []
            for m in models_present:
                rs = [r for r in by[j].get(m, []) if r["case_id"] == c["id"]]
                if not rs:
                    cells.append("")
                    continue
                maj = majority(rs)
                ok = j == "account_for_new_payee" and not against(j, c, maj)
                cells.append(f"{show(j, maj)} ({statistics.mean(r['p'] for r in rs):.2f}){' ok' if ok else ''}")
            lean = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            extra = f" (or {', '.join(c['acceptable'])})" if c.get("acceptable") else ""
            w(f"| {c['id']} | {context(j, c)} | {lean}{extra} | {c['note']} | " + " | ".join(cells) + " |")
        w("")

    w("## Illustrative errors (test)\n")
    w("The most confident wrong answers per model on scored test cases (first run of each case).\n")
    for m in models_present:
        errs = []
        for j in run.JUDGMENTS:
            for r in test[j].get(m, []):
                c = cases[j][r["case_id"]]
                if r["run"] == 0 and not R.correct(r, c):
                    conf = r["p"] if j == "account_for_new_payee" or r["answer"] else 1 - r["p"]
                    errs.append((conf, j, r, c))
        errs.sort(key=lambda e: -e[0])
        w(f"**{NAMES[m]}**: {len(errs)} wrong on the first run.\n")
        for conf, j, r, c in errs[:8]:
            exp = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            got = r["answer"] if j == "account_for_new_payee" else ("yes" if r["answer"] else "no")
            w(f"- {j} {c['id']} {context(j, c)}: expected {exp}, got {got} at {conf:.2f}.")
        w("")

    w("## Prices and cost reconciliation\n")
    w(f"Checked {run.PRICES_CHECKED}. Per million tokens.\n")
    w("| Model | Input | Output | Cache write (5 min) | Cache read | Source |\n|---|---|---|---|---|---|")
    for m in ORDER:
        p = run.PRICES[m]
        w(f"| {NAMES[m]} | ${p['input']} | ${p['output']} | ${p['cache_write']} | ${p['cache_read']} | {p['source']} |")
    w("")
    w("Average tokens per call, as each API reported them (all splits):\n")
    w("| Judgment | " + " | ".join(f"{NAMES[m]} in / out" for m in models_present) + " |")
    w("|---|" + "---|" * len(models_present))
    for j in run.JUDGMENTS:
        w(f"| {j} | " + " | ".join(f"{M[j][m]['in_tokens']:.0f} / {M[j][m]['out_tokens']:.0f}" if m in M[j] else ""
                                   for m in models_present) + " |")
    w("")
    rows_all = [r for j in run.JUDGMENTS for m in ORDER for r in by[j].get(m, [])]
    per, tok = Counter(), defaultdict(Counter)
    for r in rows_all:
        per[r["model"]] += r["cost_usd"]
        for k in ("input", "output", "cache_write", "cache_read"):
            tok[r["model"]][k] += r.get(f"{k}_tokens", 0)
    total = sum(per.values())
    w("| Model | Calls | Input tokens | Output tokens | Cache write | Cache read | Cost at list price |\n|---|---|---|---|---|---|---|")
    for m in models_present:
        calls = sum(1 for r in rows_all if r["model"] == m)
        t = tok[m]
        w(f"| {NAMES[m]} | {calls:,} | {t['input']:,} | {t['output']:,} | {t['cache_write']:,} | {t['cache_read']:,} | {R.money(per[m])} |")
    w(f"| **Total** | | | | | | **{R.money(total)}** |")
    w("")
    w("How far these numbers can be trusted:\n")
    w("- **The method.** Cost per call is that call's own token counts times list price.")
    w("- **Anthropic's usage and cost API wasn't available.** The Admin API (`/v1/organizations/usage_report/messages` and "
      "`/v1/organizations/cost_report`) returned `authentication_error: The Admin API requires an Admin API key or an "
      "organization-scoped API key`. The eval's key is a standard API key, so Claude's billed cost couldn't be pulled "
      "independently. The Claude Console's usage page for 2026-11-25 is the place to check it.")
    if RECONCILE.exists():
        rec = json.loads(RECONCILE.read_text())
        w("- **What was checked instead: input tokens, recounted.** For a seeded sample of logged calls, the identical request "
          "was sent to Anthropic's free `count_tokens` endpoint, and its count was compared with the input tokens the "
          "Messages API logged (input plus cache reads plus cache writes). This checks the input side independently. It "
          "can't check output or thinking tokens, which only the Messages response reports.\n")
        w("| Model | Judgment | Calls sampled | Logged input / call | count_tokens / call | Ratio |\n|---|---|---|---|---|---|")
        for row in rec["rows"]:
            w(f"| {NAMES[row['model']]} | {row['judgment']} | {row['n']} | {row['logged']:.1f} | {row['counted']:.1f} | {row['ratio']:.3f} |")
        w("")
        w(f"Over the sample, `count_tokens` came to {rec['overall_ratio']:.3f} times the logged input tokens. {rec['note']}\n")
    else:
        w("- The `count_tokens` recount hasn't been run (`eval/reconcile.py --version v2`).\n")
    w("- **TypeSafe.** Nathan saw TypeSafe's console charge less than list price for Jev. The costs here use the published "
      "list price ($0.042 per million input tokens, output free) on the input tokens `usage.input_tokens` reported. Jev's "
      "cost is therefore an upper bound on what was billed. The SDK has no billing endpoint to reconcile against.\n")
    w(f"**Total spend for the logged v2 calls: {R.money(total)}** at list price (" + ", ".join(
        f"{NAMES[m]} {R.money(per[m])}" for m in models_present) + "). The budget was $30.\n")

    w("## Data custody\n")
    w("Unchanged from v1; see [`../results/report.md`](../results/report.md#data-custody). In short: the agent already sends "
      "bank lines to Anthropic, so a Claude judgment adds no processor. Jev adds one whose standard terms keep derived data "
      "indefinitely, unless an enterprise zero-retention agreement is in place.\n")

    w("## Appendix: the dev set\n")
    w("For transparency, the headline on dev. Nothing above is reported from it; it is where the bands and thresholds came from.\n")
    w("| Judgment | Model | Dev cases | Dev accuracy |\n|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m in ORDER:
            rs = dev[j].get(m, [])
            if rs:
                a = statistics.mean(R.correct(r, cases[j][r["case_id"]]) for r in rs)
                k = len({r["case_id"] for r in rs})
                w(f"| {j} | {NAMES[m]} | {k} | {pct_ci(a, wilson(a, k))} |")
    w("")

    L += build_verdict(cases, by, test, review, decisions, DIFF, boots)

    OUT.write_text("\n".join(L) + "\n")
    print(f"wrote {OUT.relative_to(HERE.parent)} and {REVIEW.relative_to(HERE.parent)} ({n_review} cases to review); "
          f"total spend {R.money(total)}")


if __name__ == "__main__":
    main()
