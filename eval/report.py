"""Score eval/results/raw/*.jsonl against the labels and write eval/results/report.md.

    python eval/report.py                  # v1: eval/results/report.md
    python eval/report.py --version v2     # v2: eval/v2/report.md (report_v2.py, which reuses the scoring here)
"""
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import run
from findings import FINDINGS

HERE = Path(__file__).parent
OUT = HERE / "results" / "report.md"
ORDER = ["jev", "haiku", "sonnet", "opus"]
NAMES = {"jev": "Jev 1.14.0", "haiku": "Haiku 5.5", "sonnet": "Sonnet 5.5", "opus": "Opus 5.5", "jev-score": "Jev 1.14.0 (Score)"}
TITLES = {"same_payee": "same_payee", "account_for_new_payee": "account_for_new_payee",
          "is_transfer": "is_transfer", "voucher_match": "voucher_match"}

# The bar, fixed before the full run. A yes/no judgment must reach 95% accuracy and 95% precision on
# "yes"; the account choice must reach 90% top-1 accuracy. Either way, all 3 runs must agree on at
# least 95% of cases.
BAR = {"yes_no_accuracy": 0.95, "yes_no_precision": 0.95, "choice_accuracy": 0.90, "consistency": 0.95}
# Escalation bands for the cascade: a yes/no answer is unsure when 0.3 <= p <= 0.7 (TypeSafe's suggested
# starting bands); a choice is unsure when its top probability is below 0.6 (the research doc's gate).
UNSURE_YES_NO = (0.3, 0.7)
UNSURE_CHOICE = 0.6
LINES_LABELED, YEAR_LINES, MODEL_SHARE = 556, 300 * 12, 0.20


def load():
    cases = {j: {c["id"]: c for c in rows} for j, rows in run.load_cases().items()}
    rows = []
    for m in ORDER:
        path = run.RAW / f"{m}.jsonl"
        if not path.exists():
            continue
        seen = {}
        for l in path.read_text().splitlines():
            r = json.loads(l)
            if r.get("error"):
                continue
            seen[(r["case_id"], r["run"])] = r  # last good row wins
        rows += seen.values()
    # Jev's Score answer for voucher_match, as a separate "model".
    for r in [r for r in rows if r["model"] == "jev" and r["judgment"] == "voucher_match" and r.get("extra")]:
        lv = r["extra"]["levels"]
        p2 = float(lv.get("2", lv.get(2, 0)))
        top = max(lv, key=lambda k: lv[k])
        rows.append({**r, "model": "jev-score", "answer": str(top) == "2", "p": p2})
    errors = Counter()
    for m in ORDER:
        path = run.RAW / f"{m}.jsonl"
        if path.exists():
            for l in path.read_text().splitlines():
                if json.loads(l).get("error"):
                    errors[m] += 1
    return cases, rows, errors


def correct(r, case):
    if r["judgment"] == "account_for_new_payee":
        return r["answer"] == case["label"]
    return bool(r["answer"]) == case["label"]


def acceptable(r, case):
    if r["judgment"] == "account_for_new_payee":
        return r["answer"] in [case["label"], *case.get("acceptable", [])]
    return bool(r["answer"]) == case["label"]


def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def quantile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))
    return xs[i]


def prec_rec(rs, cases, pred=lambda r: bool(r["answer"])):
    tp = sum(pred(r) and cases[r["case_id"]]["label"] for r in rs)
    fp = sum(pred(r) and not cases[r["case_id"]]["label"] for r in rs)
    fn = sum(not pred(r) and cases[r["case_id"]]["label"] for r in rs)
    p = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    return p, rec


def brier(rs, cases):
    if rs[0]["judgment"] == "account_for_new_payee":
        return statistics.mean((r["p"] - correct(r, cases[r["case_id"]])) ** 2 for r in rs)
    return statistics.mean((r["p"] - cases[r["case_id"]]["label"]) ** 2 for r in rs)


def reliability(rs, cases):
    """Bins of the stated probability (P(yes), or P(top choice)) against how often that came true."""
    bins = defaultdict(list)
    choice = rs[0]["judgment"] == "account_for_new_payee"
    for r in rs:
        b = min(int(r["p"] * 5), 4)
        bins[b].append(correct(r, cases[r["case_id"]]) if choice else cases[r["case_id"]]["label"])
    return [(f"{b / 5:.1f}-{(b + 1) / 5:.1f}", len(v), statistics.mean(v)) for b, v in sorted(bins.items())]


def at_precision(rs, cases, target=0.95):
    """Yes/no: the threshold on P(yes) with the most recall at precision >= target.
    Choice: the threshold on P(top) with the most coverage at accuracy-on-accepted >= target."""
    choice = rs[0]["judgment"] == "account_for_new_payee"
    best = None
    for t in sorted({r["p"] for r in rs}):
        acc = [r for r in rs if r["p"] >= t]
        if not acc:
            continue
        if choice:
            a = statistics.mean(correct(r, cases[r["case_id"]]) for r in acc)
            if a >= target and (best is None or len(acc) > best["n"]):
                best = {"t": t, "n": len(acc), "coverage": len(acc) / len(rs), "precision": a}
        else:
            p, rec = prec_rec(rs, cases, pred=lambda r: r["p"] >= t)
            if p is not None and p >= target and (best is None or rec > best["recall"]):
                accy = statistics.mean((r["p"] >= t) == cases[r["case_id"]]["label"] for r in rs)
                best = {"t": t, "precision": p, "recall": rec, "accuracy": accy}
    return best


def consistency(rs):
    by = defaultdict(list)
    for r in rs:
        by[r["case_id"]].append(r["answer"])
    full = [v for v in by.values() if len(v) >= 2]
    return (sum(len(set(map(str, v))) == 1 for v in full) / len(full)) if full else None, len(full)


def metrics(rs, cases):
    scored = [r for r in rs if not cases[r["case_id"]]["debatable"]]
    m = {"n": len(scored), "cases": len({r["case_id"] for r in scored})}
    m["accuracy"] = statistics.mean(correct(r, cases[r["case_id"]]) for r in scored)
    if scored[0]["judgment"] in run.YES_NO:
        m["precision"], m["recall"] = prec_rec(scored, cases)
    m["brier"] = brier(scored, cases)
    m["reliability"] = reliability(scored, cases)
    m["at95"] = at_precision(scored, cases)
    m["consistency"], _ = consistency(scored)
    m["cost_per_1k"] = 1000 * statistics.mean(r["cost_usd"] for r in rs)
    lat = [r["latency_s"] for r in rs]
    m["p50"], m["p95"] = quantile(lat, 0.5), quantile(lat, 0.95)
    m["in_tokens"] = statistics.mean(r["input_tokens"] + r.get("cache_read_tokens", 0) + r.get("cache_write_tokens", 0) for r in rs)
    m["out_tokens"] = statistics.mean(r["output_tokens"] for r in rs)
    return m


def meets(j, m):
    if m["consistency"] is None or m["consistency"] < BAR["consistency"]:
        return False
    if j in run.YES_NO:
        return m["accuracy"] >= BAR["yes_no_accuracy"] and (m["precision"] or 0) >= BAR["yes_no_precision"]
    return m["accuracy"] >= BAR["choice_accuracy"]


def unsure(r):
    if r["judgment"] == "account_for_new_payee":
        return r["p"] < UNSURE_CHOICE
    return UNSURE_YES_NO[0] <= r["p"] <= UNSURE_YES_NO[1]


def cascade(by_model, cheap, strong, cases):
    c = {(r["case_id"], r["run"]): r for r in by_model.get(cheap, [])}
    s = {(r["case_id"], r["run"]): r for r in by_model.get(strong, [])}
    keys = [k for k in c if k in s and not cases[k[0]]["debatable"]]
    if not keys:
        return None
    esc = [k for k in keys if unsure(c[k])]
    final = [s[k] if k in esc else c[k] for k in keys]
    allk = [k for k in c if k in s]
    cost = statistics.mean(c[k]["cost_usd"] + (s[k]["cost_usd"] if unsure(c[k]) else 0) for k in allk)
    return {"accuracy": statistics.mean(correct(r, cases[r["case_id"]]) for r in final),
            "escalated": len(esc) / len(keys), "cost_per_1k": 1000 * cost,
            "precision": prec_rec(final, cases)[0] if final[0]["judgment"] in run.YES_NO else None}


def majority(answers):
    return Counter(map(str, answers)).most_common(1)[0][0]


def money(x):
    return f"${x:.4f}" if x < 0.01 else f"${x:.2f}"


def main():
    cases, rows, errors = load()
    by = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by[r["judgment"]][r["model"]].append(r)
    models_present = [m for m in ORDER if any(by[j].get(m) for j in run.JUDGMENTS)]
    M = {j: {m: metrics(rs, cases[j]) for m, rs in by[j].items() if rs} for j in run.JUDGMENTS}
    L = []
    w = L.append

    w("# Judgment eval: Jev against Claude Haiku, Sonnet and Opus\n")
    w("Generated by `eval/report.py` from `eval/results/raw/*.jsonl`. Cases: `eval/cases/` (synthetic, built by "
      "`eval/build_cases.py` from the Intuit QBO sandbox company's vendors, customers, voucher formats and chart). "
      "Every case ran 3 times per model with the same state and the same question wording.\n")
    n_cases = {j: (sum(not c["debatable"] for c in cases[j].values()), sum(c["debatable"] for c in cases[j].values())) for j in run.JUDGMENTS}
    w("| Judgment | Scored cases | Debatable (scored separately) |\n|---|---|---|")
    for j in run.JUDGMENTS:
        w(f"| {j} | {n_cases[j][0]} | {n_cases[j][1]} |")
    w("")
    if errors:
        w("Calls that errored and were retried: " + ", ".join(f"{NAMES[m]} {n}" for m, n in errors.items()) + ".\n")

    w("## How to read this report\n")
    w("**What it's for.** The rules engine calls no model. It decides a bank line from bank rules, transfers it can "
      "pair, exact voucher matches and the payee's own history, and the server scores each decision. This eval covers "
      "the four questions code can't settle alone. It picks which model, if any, to call for them:\n")
    w("| Judgment | The question | When code can't settle it |\n|---|---|---|")
    w("| same_payee | Is this bank line from the payee in the history row? (EDD vs EDDIE BAUER) | The payee index "
      "matched only some of the words. A wrong yes merges two payees' histories, so this is a veto. |")
    w("| account_for_new_payee | Which account does this line belong to? | The payee has no bank rule and no history. "
      "Payees with history are scored from their history, not by a model, and aren't tested here. |")
    w("| is_transfer | Is this a transfer between the company's own accounts, or a card payment? | The other side "
      "isn't imported, so there's no mirror line to pair. The wording is ambiguous (CAPITAL ONE CRCARDPMT vs "
      "CAPITAL ONE AUTO LOAN PMT). |")
    w("| voucher_match | Code found a voucher with the same amount and date. Is it the same transaction? | Look-alike "
      "names (Hall of Fame vs Hall Properties). |")
    w("")
    w("**The headline columns:**\n")
    w("- **Accuracy:** the share of answers that were right, over every scored case and all 3 runs.")
    w("- **P / R:** precision and recall on \"yes\".")
    w("  - **Precision** is how often a \"yes\" was right. A wrong yes proposes a wrong action: merged payees, a "
      "wrong match, a false transfer.")
    w("  - **Recall** is how many of the real yeses were found. A missed yes only sends the line to a person. The bar "
      "is on precision, not recall, for this reason.")
    w("- **Brier:** the mean of (stated probability - outcome)^2, where the outcome is 1 for yes and 0 for no. 0 is "
      "perfect, and 0.25 is what you'd get by always saying 50%. Lower is better. It measures whether the "
      "probabilities can be trusted for thresholds.")
    w("- **Cons. (consistency):** the share of cases where all 3 runs gave the same answer.")
    w("- **$ / 1k:** the cost of 1,000 calls at list price (see Prices).")
    w("- **p50 / p95 latency:** the median and 95th-percentile time per call.")
    w("")
    w(f"**The bar.** It was set before the full run, and it's a project choice, not an industry standard. A row "
      f"meets it only if every test passes, so missing any one fails the row:\n")
    w(f"- **Yes/no judgments:** accuracy of at least {pct(BAR['yes_no_accuracy'])}, precision of at least "
      f"{pct(BAR['yes_no_precision'])}, and consistency of at least {pct(BAR['consistency'])}.")
    w(f"- **The account choice:** top-1 accuracy of at least {pct(BAR['choice_accuracy'])}, and consistency of at "
      f"least {pct(BAR['consistency'])}.")
    w("- **High numbers can still fail.** A 98% consistency fails if accuracy is short. A 96% accuracy fails if "
      "precision is below 95%.")
    w("")
    w("**Sample size.** There are about 50 scored cases per judgment, so one case moves a number by about 2 points. "
      "Treat gaps under 4 points as noise. The labels were set by the case author (an AI agent) and haven't been reviewed by a person yet; the arguable ones are scored "
      "separately under Debatable cases.\n")
    w("**Costs.** Costs are the token counts each API reported, multiplied by the published list price. They weren't "
      "reconciled with either provider's billing. At the volumes here, every option costs a few dollars a year at "
      "most, so price doesn't decide the choice.\n")

    w("## How each model was asked\n")
    w("- **Jev** (`jev-1.14.0`, TypeSafe System One API through `typesafe-sdk`): yes/no judgments as a **Noul** (P(yes)); "
      "the account as a **Choice** over the options, asked forward and reversed in one request and averaged per option; "
      "voucher_match also as a 3-level **Score** (reported as its own row, yes = level 2 most likely).")
    w("- **Claude** (Messages API, structured output via `output_config.format` JSON schema): the same state as JSON plus "
      "the same question, answering `yes`/`no` with a self-reported P(yes), or an account from an enum with a "
      "self-reported probability. The chart sits in a cached system block.")
    w("- **Sampling:** temperature 0 was not possible. Sampling parameters return a 400 on Opus 5.5, and non-default "
      "values return a 400 on Sonnet 5.5 and Haiku 5.5. All three ran at default sampling with the lowest thinking "
      "setting each accepts: Haiku `thinking: disabled`, Sonnet `thinking: between_tools` (no tools, so no thinking), "
      "Opus adaptive thinking (it can't be turned off) at `effort: low`, all at `effort: low`.")
    w("- **Claude probabilities are self-reported numbers in the JSON, not token probabilities.** Their calibration "
      "rows are shown for comparison, but they are a different kind of number from Jev's.\n")

    w("## Headline\n")
    w("Accuracy on scored cases, all runs pooled. P/R = precision and recall on \"yes\". Cons. = share of cases "
      "where all 3 runs agree. Cost per 1,000 calls at published list prices (see Prices).\n")
    w("| Judgment | Model | Accuracy | P / R | Brier | Cons. | $ / 1k | p50 / p95 latency | Meets bar |")
    w("|---|---|---|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m in [*ORDER, "jev-score"]:
            if m not in M[j]:
                continue
            x = M[j][m]
            pr = f"{pct(x['precision'])} / {pct(x['recall'])}" if "precision" in x else "n/a"
            w(f"| {j} | {NAMES[m]} | {pct(x['accuracy'])} | {pr} | {x['brier']:.3f} | {pct(x['consistency'])} | "
              f"{money(x['cost_per_1k'])} | {x['p50'] * 1000:.0f} / {x['p95'] * 1000:.0f} ms | {'yes' if meets(j, x) else 'no'} |")
    w("")
    w(f"The bar (set before the full run): yes/no judgments need accuracy and precision of at least "
      f"{pct(BAR['yes_no_accuracy'])}; the account choice needs top-1 accuracy of at least {pct(BAR['choice_accuracy'])}; "
      f"all need the 3 runs to agree on at least {pct(BAR['consistency'])} of cases.\n")

    w("## When each comes into play\n")
    w(FINDINGS.strip() + "\n")
    w("### Cheapest model that meets the bar\n")
    w(f"Costs assume one call of that judgment per line that needs a model. The labeled set is {LINES_LABELED} lines; "
      f"a small business is {YEAR_LINES:,} lines a year (300 a month). About {MODEL_SHARE:.0%} of lines need a model, "
      f"so {LINES_LABELED * MODEL_SHARE:.0f} and {YEAR_LINES * MODEL_SHARE:.0f} calls.\n")
    w("| Judgment | Cheapest model meeting the bar | $ / 1k | 556-line set (20%) | 556-line set (every line) | A year (20%) |")
    w("|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        ok = sorted([(x["cost_per_1k"], m) for m, x in M[j].items() if m in ORDER and meets(j, x)])
        if not ok:
            w(f"| {j} | none of the four | | | | |")
            continue
        c, m = ok[0]
        w(f"| {j} | {NAMES[m]} | {money(c)} | {money(c / 1000 * LINES_LABELED * MODEL_SHARE)} | "
          f"{money(c / 1000 * LINES_LABELED)} | {money(c / 1000 * YEAR_LINES * MODEL_SHARE)} |")
    w("")
    w("### Cost of every model at the same volumes\n")
    w("| Judgment | " + " | ".join(f"{NAMES[m]}: year (20%)" for m in models_present) + " |")
    w("|---|" + "---|" * len(models_present))
    for j in run.JUDGMENTS:
        w(f"| {j} | " + " | ".join(money(M[j][m]["cost_per_1k"] / 1000 * YEAR_LINES * MODEL_SHARE) if m in M[j] else "" for m in models_present) + " |")
    w("")
    w("### Escalation: cheap model first, strong model only when the cheap one is unsure\n")
    w(f"Unsure means {UNSURE_YES_NO[0]} <= P(yes) <= {UNSURE_YES_NO[1]} for yes/no, or a top probability below "
      f"{UNSURE_CHOICE} for the account. Simulated from the logged runs: each (case, run) takes the strong model's answer "
      "from the same run index when the cheap one is unsure. For Claude the trigger is its self-reported number.\n")
    w("| Judgment | Cascade | Accuracy | Precision | Escalated | $ / 1k |\n|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for cheap, strong in [("jev", "haiku"), ("jev", "sonnet"), ("jev", "opus"), ("haiku", "sonnet"), ("haiku", "opus")]:
            c = cascade(by[j], cheap, strong, cases[j])
            if c:
                w(f"| {j} | {NAMES[cheap]} then {NAMES[strong]} | {pct(c['accuracy'])} | {pct(c['precision'])} | "
                  f"{pct(c['escalated'])} | {money(c['cost_per_1k'])} |")
    w("")

    w("## Calibration\n")
    w("Brier score (lower is better) is in the headline. Below: the threshold that keeps precision at 95% or more. "
      "For yes/no: answer yes only when P(yes) >= t. For the account: accept the suggestion only when its probability "
      ">= t, and report the share of lines accepted (coverage).\n")
    w("| Judgment | Model | t | Precision | Recall or coverage | Accuracy at t |\n|---|---|---|---|---|---|")
    for j in run.JUDGMENTS:
        for m, x in M[j].items():
            b = x["at95"]
            if not b:
                w(f"| {j} | {NAMES[m]} | none reaches 95% | | | |")
            elif j in run.YES_NO:
                w(f"| {j} | {NAMES[m]} | {b['t']:.2f} | {pct(b['precision'])} | recall {pct(b['recall'])} | {pct(b['accuracy'])} |")
            else:
                w(f"| {j} | {NAMES[m]} | {b['t']:.2f} | {pct(b['precision'])} | coverage {pct(b['coverage'])} | {pct(b['precision'])} on accepted |")
    w("")
    w("Reliability (stated probability bin: calls, how often it came true; for yes/no the probability is P(yes) and "
      "\"came true\" means the label is yes; for the account it is P(top choice) and \"came true\" means it was right):\n")
    for j in run.JUDGMENTS:
        w(f"**{j}**\n")
        w("| Model | " + " | ".join(f"{b / 5:.1f}-{(b + 1) / 5:.1f}" for b in range(5)) + " |")
        w("|---|" + "---|" * 5)
        for m, x in M[j].items():
            cells = {k: (n, f) for k, n, f in x["reliability"]}
            w(f"| {NAMES[m]} | " + " | ".join(
                (f"{cells[k][0]}: {cells[k][1]:.2f}" if k in cells else "") for k in [f"{b / 5:.1f}-{(b + 1) / 5:.1f}" for b in range(5)]) + " |")
        w("")

    jev_acc = by["account_for_new_payee"].get("jev", [])
    if jev_acc:
        scored = [r for r in jev_acc if not cases["account_for_new_payee"][r["case_id"]]["debatable"]]
        lab = lambda r: cases["account_for_new_payee"][r["case_id"]]["label"]
        fa = statistics.mean(r["extra"]["fwd"] == lab(r) for r in scored)
        ra = statistics.mean(r["extra"]["rev"] == lab(r) for r in scored)
        dis = statistics.mean(r["extra"]["fwd"] != r["extra"]["rev"] for r in jev_acc)
        w("### Jev option order\n")
        w(f"On the account Choice, forward order alone scored {pct(fa)}, reversed alone {pct(ra)}, averaged "
          f"{pct(M['account_for_new_payee']['jev']['accuracy'])}. The forward and reversed top choice differed on "
          f"{pct(dis)} of calls.\n")

    w("## Debatable cases\n")
    w("Not in the scores above. The lean is my label; for the account, \"ok\" means the majority answer is the lean or "
      "one of the listed alternatives. Each cell is the majority answer over 3 runs and the mean probability.\n")
    for j in run.JUDGMENTS:
        deb = [c for c in cases[j].values() if c["debatable"]]
        if not deb:
            continue
        w(f"**{j}**\n")
        w("| Case | Bank line | Lean | Why debatable | " + " | ".join(NAMES[m] for m in models_present) + " |")
        w("|---|---|---|---|" + "---|" * len(models_present))
        for c in deb:
            cells = []
            for m in models_present:
                rs = [r for r in by[j].get(m, []) if r["case_id"] == c["id"]]
                if not rs:
                    cells.append("")
                    continue
                maj = majority([r["answer"] for r in rs])
                ok = acceptable({**rs[0], "answer": maj if j == "account_for_new_payee" else maj == "True"}, c)
                p = statistics.mean(r["p"] for r in rs)
                a = maj if j == "account_for_new_payee" else ("yes" if maj == "True" else "no")
                cells.append(f"{a} ({p:.2f}){' ok' if ok and j == 'account_for_new_payee' else ''}")
            lean = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            extra = f" (or {', '.join(c['acceptable'])})" if c.get("acceptable") else ""
            w(f"| {c['id']} | `{c['state']['bank_line']['description']}` | {lean}{extra} | {c['note']} | " + " | ".join(cells) + " |")
        w("")

    w("## Illustrative errors\n")
    w("The most confident wrong answers per model on scored cases (first run of each case).\n")
    for m in models_present:
        errs = []
        for j in run.JUDGMENTS:
            for r in by[j].get(m, []):
                c = cases[j][r["case_id"]]
                if r["run"] == 0 and not c["debatable"] and not correct(r, c):
                    conf = r["p"] if j == "account_for_new_payee" or r["answer"] else 1 - r["p"]
                    errs.append((conf, j, r, c))
        errs.sort(key=lambda e: -e[0])
        w(f"**{NAMES[m]}**: {len(errs)} wrong on the first run.\n")
        for conf, j, r, c in errs[:5]:
            st = c["state"]
            ctx = {"same_payee": lambda: f" vs past payee \"{st['past_payee']['name']}\"",
                   "voucher_match": lambda: f" vs {st['voucher']['voucher_type']} \"{st['voucher']['remark'].splitlines()[0]}\"",
                   "is_transfer": lambda: "", "account_for_new_payee": lambda: ""}[j]()
            exp = c["label"] if j == "account_for_new_payee" else ("yes" if c["label"] else "no")
            got = r["answer"] if j == "account_for_new_payee" else ("yes" if r["answer"] else "no")
            w(f"- {j} `{st['bank_line']['description']}`{ctx}: expected {exp}, got {got} at {conf:.2f}.")
        w("")

    w("## Prices\n")
    w(f"Checked {run.PRICES_CHECKED}. Per million tokens.\n")
    w("| Model | Input | Output | Cache write (5 min) | Cache read | Source |\n|---|---|---|---|---|---|")
    for m in ORDER:
        p = run.PRICES[m]
        w(f"| {NAMES[m]} | ${p['input']} | ${p['output']} | ${p['cache_write']} | ${p['cache_read']} | {p['source']} |")
    w("")
    w("Cost per call is computed from each response's own token counts (`usage.input_tokens` for Jev; input, output, "
      "cache-write and cache-read tokens for Claude) at these prices. It was not reconciled with either console's "
      "billing. A Jev account call carries both option orders. Average tokens per call:\n")
    w("| Judgment | " + " | ".join(f"{NAMES[m]} in / out" for m in models_present) + " |")
    w("|---|" + "---|" * len(models_present))
    for j in run.JUDGMENTS:
        w(f"| {j} | " + " | ".join(f"{M[j][m]['in_tokens']:.0f} / {M[j][m]['out_tokens']:.0f}" if m in M[j] else "" for m in models_present) + " |")
    w("")
    total = sum(r["cost_usd"] for r in rows if r["model"] in ORDER)
    per = Counter()
    for r in rows:
        if r["model"] in ORDER:
            per[r["model"]] += r["cost_usd"]
    w(f"**Total spend for the logged calls: {money(total)}** (" + ", ".join(f"{NAMES[m]} {money(per[m])}" for m in models_present) + ").\n")

    w("## Data custody\n")
    w("- **TypeSafe (Jev).** Standard Master Customer Agreement (updated Sep 23, 2026), §4.1: TypeSafe may use Customer "
      "Data \"in perpetuity ... (i) to derive and generate Telemetry, (ii) to monitor for fraud and abuse of the "
      "Services, and (iii) as necessary to comply with applicable Laws\", and will not put Customer Data in a training "
      "dataset without consent. §4.3: Telemetry, which includes \"technical logs, hashes, summary statistics and "
      "classifications\", may be processed \"without restriction\". Zero data retention is for enterprise customers, by "
      "request. Sources: https://typesafe.ai/legal/mca, https://docs.typesafe.ai/legal.")
    w("- **Anthropic (Claude API).** Commercial Terms §B: \"Anthropic may not train models on Customer Content from "
      "Services.\" Default retention: \"we automatically delete inputs and outputs on our backend within 30 days of "
      "receipt or generation\", with longer retention for Usage Policy enforcement or legal requirements; zero data "
      "retention by agreement. Sources: https://www.anthropic.com/legal/commercial-terms, "
      "https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data.")
    w("- **What this means here.** The agent already sends bank lines to Anthropic, so a Claude judgment adds no new "
      "processor. Jev adds a second one whose standard terms keep derived data indefinitely. For a company whose "
      "reason to leave QuickBooks is custody, Jev needs an enterprise zero-retention agreement first. These are "
      "summaries of public terms, not legal advice.\n")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(L) + "\n")
    print(f"wrote {OUT.relative_to(HERE.parent)}; total spend {money(total)}")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--version", "v2"]:
        import report_v2
        report_v2.main()
    else:
        main()
