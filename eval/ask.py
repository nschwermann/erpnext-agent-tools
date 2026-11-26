"""Ask every model a few named cases once and print the answers. Logs nothing; results/ is untouched.

Same requests as run.py. Keys come from the environment (TYPESAFE_API_KEY, ANTHROPIC_API_KEY).
    uv run --no-project --with anthropic --with typesafe-sdk python eval/ask.py tr-10 tr-42 sp-49
With no ids, it asks the cases the demo video shows.
"""
import sys

import run

NAMES = {"jev": "Jev 1.14.0", "haiku": "Haiku 5.5", "sonnet": "Sonnet 5.5", "opus": "Opus 5.5"}


def describe(judgment, case):
    s = case["state"]
    line = s["bank_line"]["description"]
    if judgment == "same_payee":
        return f'{line}  vs past payee "{s["past_payee"]["name"]}"'
    if judgment == "voucher_match":
        return f'{line}  vs voucher "{s["voucher"].get("remark") or s["voucher"].get("party")}"'
    return line


def label(judgment, case):
    if judgment == "account_for_new_payee":
        return case["label"]
    return "yes" if case["label"] else "no"


def main(ids):
    cases = {c["id"]: (j, c) for j, rows in run.load_cases().items() for c in rows}
    for cid in ids:
        judgment, case = cases[cid]
        print(f"\n{judgment}  {describe(judgment, case)}   label: {label(judgment, case)}", flush=True)
        for m, cfg in run.MODELS.items():
            fn = run.call_jev if cfg["provider"] == "typesafe" else run.call_claude
            row = fn(cfg, judgment, case)
            price = run.PRICES[m]
            cost = sum(row.get(f"{k}_tokens", 0) * price[k] for k in ("input", "output", "cache_write", "cache_read")) / 1e6
            if judgment == "account_for_new_payee":
                answer = f"{row['answer']}  P {row['p']:.2f}"
            else:
                answer = f"{'yes' if row['answer'] else 'no ':3s}  P(yes) {row['p']:.2f}"
            print(f"  {NAMES[m]:11s} {answer}   {row['latency_s'] * 1000:5.0f} ms   ${cost:.5f}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or ["tr-10", "tr-42", "sp-49"])
