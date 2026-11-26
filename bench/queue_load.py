"""Engine-only load test of the bank queue: no model, no API spend. loadtest.localhost only.

    uv run python bench/queue_load.py --lines 50000            # restore, migrate, load, sweep, check
    uv run python bench/queue_load.py --lines 200000 --bulk    # faster loading for the big run
    uv run python bench/queue_load.py --lines 5000 --profile   # where the sweep spends its time

1. Restores the seeded backup (bench/site.sh restore) and migrates the site, which adds the queue's
   fields and indexes. The seeded site has a year of payee history (bench/seed_history.py).
2. Writes N synthetic statement lines spread over four years (a full-history import): repeat payees
   from bench/catalog.py (the engine files these), new payees and unknown vendors (left for a person),
   transfers to savings and card payments with both sides imported. Deterministic per N.
3. Inserts and submits them as Bank Transactions inside the backend container, through ERPNext's own
   insert and submit (or, with --bulk, one multi-row INSERT per 1,000 lines with the fields submit sets).
   The import hook's background sweep is switched off while loading, so the sweep is timed on its own.
4. Runs bank_queue.sweep() in the container process: time, lines a second, peak memory (ru_maxrss).
5. Runs bank_queue.health(): in_no_state must be 0. Then sweeps again: it must examine nothing.

Writes bench/results/queue_load/<N>.json. Run `bench/site.sh restore` afterwards to put the site back.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
from catalog import CHECKING, COMPANY, MASTERCARD, NEW, REPEAT, SAVINGS  # noqa: E402

SITE = "loadtest.localhost"
OUT = HERE / "results/queue_load"
START, YEARS = date(2023, 1, 1), 4


def dc(*args, **kw):
    return subprocess.run(["docker", "compose", "-f", str(REPO / "docker/compose.yml"), *args], check=True, **kw)


def generate(n: int, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    days = (YEARS * 365)
    weights = [p.per_month for p in REPEAT]
    lines = []

    def day():
        return str(START + timedelta(days=rng.randrange(days)))

    def fill(t):
        return t.replace("{n}", str(rng.randint(1000, 9999)))

    while len(lines) < n:
        kind = rng.random()
        if kind < 0.72:
            p = rng.choices(REPEAT, weights)[0]
            amount = round(rng.uniform(*p.amount), 2)
            lines.append({"ledger": p.statement, "date": day(), "description": fill(rng.choice(p.descriptions)),
                          "amount": amount if p.deposit else -amount})
        elif kind < 0.84:
            p = rng.choice(NEW)
            amount = round(rng.uniform(*p.amount), 2)
            lines.append({"ledger": p.statement, "date": day(), "description": fill(p.description),
                          "amount": amount if p.deposit else -amount})
        elif kind < 0.90:
            lines.append({"ledger": rng.choice([CHECKING, MASTERCARD]), "date": day(),
                          "description": f"ACH DEBIT VENDOR {rng.randint(10000, 99999)} SVC", "amount": -round(rng.uniform(5, 900), 2)})
        elif kind < 0.95:  # a transfer to savings, both sides imported
            d, amount = day(), round(rng.uniform(100, 5000), 2)
            lines.append({"ledger": CHECKING, "date": d, "description": "ONLINE TRANSFER TO SAVINGS", "amount": -amount})
            lines.append({"ledger": SAVINGS, "date": d, "description": "ONLINE TRANSFER FROM CHECKING", "amount": amount})
        else:  # the card payment, both sides
            d, amount = day(), round(rng.uniform(200, 4000), 2)
            lines.append({"ledger": CHECKING, "date": d, "description": "MASTERCARD ONLINE PMT", "amount": -amount})
            lines.append({"ledger": MASTERCARD, "date": d, "description": "PAYMENT THANK YOU", "amount": amount})
    return lines[:n]


# Runs inside the backend container, in the bench's own Python, against loadtest.localhost.
INSIDE = r'''
import json, os, resource, sys, time
import frappe
from frappe.utils import now_datetime

args = json.loads(sys.argv[1])
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site=args["site"], sites_path=".")
frappe.connect()
frappe.set_user("Administrator")
# The import hook's sweep is off while loading, and timed below instead; --live leaves it on, so the
# background worker sweeps while the import runs, as it would in production.
frappe.flags.agent_tools_no_kick = not args["live"]
from agent_tools import bank_queue
from erpnext.accounts.utils import get_fiscal_year

def rss_mb():
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)

def bank_account(ledger):
    found = frappe.db.get_value("Bank Account", {"account": ledger})
    if found:
        return found
    if not frappe.db.exists("Bank", "Imported Bank"):
        frappe.get_doc({"doctype": "Bank", "bank_name": "Imported Bank"}).insert()
    acc = frappe.get_doc("Account", ledger)
    return frappe.get_doc({"doctype": "Bank Account", "account_name": acc.account_name, "bank": "Imported Bank",
                           "account": ledger, "is_company_account": 1, "company": acc.company,
                           "is_credit_card": 1 if "card" in acc.account_name.lower() else 0}).insert().name

out = {"lines": 0}
if args["load"]:
    lines = json.load(open(args["file"]))
    accounts = {l: bank_account(l) for l in {x["ledger"] for x in lines}}
    currency = frappe.db.get_value("Company", args["company"], "default_currency")
    frappe.db.commit()
    t = time.time()
    if args["bulk"]:
        from frappe.model.naming import make_autoname
        cols = ["name", "creation", "modified", "owner", "modified_by", "docstatus", "naming_series", "date", "status",
                "bank_account", "company", "currency", "description", "deposit", "withdrawal", "allocated_amount",
                "unallocated_amount", "agent_queue_state"]
        now = now_datetime()
        for i in range(0, len(lines), 1000):
            rows = []
            for x in lines[i:i + 1000]:
                amt = abs(x["amount"])
                rows.append((make_autoname("ACC-BTN-.YYYY.-"), now, now, "Administrator", "Administrator", 1, "ACC-BTN-.YYYY.-",
                             x["date"], "Unreconciled", accounts[x["ledger"]], args["company"], currency, x["description"],
                             amt if x["amount"] > 0 else 0, amt if x["amount"] < 0 else 0, 0, amt, "Not Examined"))
            frappe.db.bulk_insert("Bank Transaction", cols, rows)
            frappe.db.commit()
    else:
        for i, x in enumerate(lines):
            side = "deposit" if x["amount"] > 0 else "withdrawal"
            frappe.get_doc({"doctype": "Bank Transaction", "docstatus": 1, "date": x["date"], "bank_account": accounts[x["ledger"]],
                            side: abs(x["amount"]), "description": x["description"]}).insert()
            if i % 500 == 499:
                frappe.db.commit()
                print(f"  inserted {i + 1}", file=sys.stderr, flush=True)
        frappe.db.commit()
    out["lines"] = len(lines)
    out["load_seconds"] = round(time.time() - t, 1)
    out["rss_after_load_mb"] = rss_mb()

frappe.flags.agent_tools_no_kick = False
if args["live"]:
    # Wait for the background worker to finish the queue the import hook queued.
    t, waits = time.time(), []
    while True:
        frappe.db.commit()  # a fresh snapshot each time
        h = bank_queue.health()
        waits.append({"s": round(time.time() - t), "not_examined": h["not_examined"], "sweep": h["sweep"]})
        if h["not_examined"] == 0 and h["sweep"] not in ("queued", "started"):
            break
        time.sleep(5)
    out["drain_after_load_seconds"] = round(time.time() - t, 1)
    out["drain_progress"] = waits[::max(1, len(waits) // 20)]
t = time.time()
if args["profile"]:
    import cProfile, pstats, io
    prof = cProfile.Profile()
    prof.enable()
sweep = bank_queue.sweep(batch=args["batch"])
if args["profile"]:
    prof.disable()
    s = io.StringIO()
    pstats.Stats(prof, stream=s).sort_stats("cumulative").print_stats(45)
    out["profile"] = s.getvalue()
out["sweep_seconds"] = round(time.time() - t, 1)
out["sweep"] = sweep
out["rss_peak_mb"] = rss_mb()
t = time.time()
out["health"] = bank_queue.health()
out["health_seconds"] = round(time.time() - t, 2)
t = time.time()
out["rerun"] = bank_queue.sweep(batch=args["batch"])
out["rerun_seconds"] = round(time.time() - t, 1)
out["proposals"] = {r[0]: r[1] for r in frappe.db.sql("select status, count(*) from `tabAgent Proposal` group by status")}
out["engine_proposals_per_line_max"] = frappe.db.sql(
    "select ifnull(max(c), 0) from (select bank_transaction, count(*) c from `tabAgent Proposal` "
    "where status = 'Pending' group by bank_transaction) x")[0][0]
out["tiers"] = {r[0]: r[1] for r in frappe.db.sql("select tier, count(*) from `tabAgent Proposal` group by tier")}
out["db_rows"] = frappe.db.sql("select count(*) from `tabBank Transaction`")[0][0]
print("RESULT " + json.dumps(out, default=str))
frappe.destroy()
'''


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lines", type=int, required=True)
    p.add_argument("--batch", type=int, default=200)
    p.add_argument("--bulk", action="store_true", help="multi-row INSERT instead of insert and submit per line")
    p.add_argument("--no-restore", action="store_true", help="keep the site as it is (no restore, no migrate)")
    p.add_argument("--no-load", action="store_true", help="sweep what's there; load nothing")
    p.add_argument("--profile", action="store_true")
    p.add_argument("--live", action="store_true",
                   help="leave the import hook on: the queue worker sweeps during the import; time until it's done")
    args = p.parse_args()

    # Engine-only runs time the sweep in one process, so the scheduler's 15-minute sweep is paused on this
    # site meanwhile; it would start sweeping in the queue worker halfway through a long import.
    dc("restart", "queue", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # no sweep left over from a run
    dc("exec", "-T", "backend", "bench", "--site", SITE, "set-config", "agent_tools_queue_enabled", "1")  # opt in
    dc("exec", "-T", "backend", "bench", "--site", SITE, "scheduler", "resume" if args.live else "pause")
    try:
        run_load(args)
    finally:
        dc("exec", "-T", "backend", "bench", "--site", SITE, "scheduler", "resume")


def run_load(args) -> None:
    if not args.no_restore:
        t = time.time()
        subprocess.run([str(HERE / "site.sh"), "restore"], check=True)
        dc("exec", "-T", "backend", "bench", "--site", SITE, "migrate", stdout=subprocess.DEVNULL)
        print(f"restored and migrated in {time.time() - t:.0f}s", flush=True)
    data = OUT / f"lines-{args.lines}.json"
    OUT.mkdir(parents=True, exist_ok=True)
    data.write_text(json.dumps(generate(args.lines)))
    dc("cp", str(data), f"backend:/tmp/{data.name}")
    script = OUT / "inside.py"
    script.write_text(INSIDE)
    dc("cp", str(script), "backend:/tmp/queue_load_inside.py")
    payload = json.dumps({"site": SITE, "file": f"/tmp/{data.name}", "company": COMPANY, "bulk": args.bulk,
                          "load": not args.no_load, "batch": args.batch, "profile": args.profile,
                          "live": args.live})
    t = time.time()
    samples, done = [], []

    def sample_worker():  # the queue worker's memory, when it does the sweeping
        while not done:
            r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", "eat-queue-1"],
                               capture_output=True, text=True)
            samples.append(r.stdout.split("/")[0].strip())
            time.sleep(10)

    import threading
    threading.Thread(target=sample_worker, daemon=True).start()
    run = dc("exec", "-T", "-w", "/home/frappe/frappe-bench/sites", "backend", "/home/frappe/frappe-bench/env/bin/python",
             "/tmp/queue_load_inside.py", payload, capture_output=True, text=True)
    result = json.loads(next(l for l in run.stdout.splitlines() if l.startswith("RESULT "))[7:])
    done.append(1)
    def mib(x):
        x = x.strip()
        for unit, f in (("GiB", 1024), ("MiB", 1), ("KiB", 1 / 1024)):
            if x.endswith(unit):
                return float(x[:-len(unit)]) * f
        return 0.0

    # The queue container's memory (all its workers): the most seen, sampled every 10 seconds.
    result["queue_container_peak_mib"] = round(max((mib(x) for x in samples), default=0), 1)
    result["wall_seconds"] = round(time.time() - t, 1)
    if args.live:  # the worker did the work during and after the import
        result["lines_per_second"] = round(result["lines"] / (result["load_seconds"] + result["drain_after_load_seconds"]), 1)
    else:
        result["lines_per_second"] = round(result["sweep"].get("examined", 0) / max(result["sweep_seconds"], 0.1), 1)
    result["bulk"] = args.bulk
    profile = result.pop("profile", None)
    name = f"{args.lines}{'-bulk' if args.bulk else ''}{'-live' if args.live else ''}{'-profile' if args.profile else ''}"
    (OUT / f"{name}.json").write_text(json.dumps(result, indent=1))
    if profile:
        (OUT / f"{name}.profile.txt").write_text(profile)
    data.unlink()
    script.unlink()
    dc("exec", "-T", "-u", "root", "backend", "rm", "-f", f"/tmp/{data.name}", "/tmp/queue_load_inside.py")
    print(json.dumps(result, indent=1))
    h = result["health"]
    if not h["ok"]:
        raise SystemExit(f"FAIL: {h['in_no_state']} lines in no state")
    if result["rerun"].get("examined"):
        raise SystemExit(f"FAIL: the second sweep examined {result['rerun']['examined']} lines")
    print(f"OK: {result['lines']:,} lines, swept in {result['sweep_seconds']}s ({result['lines_per_second']}/s), "
          f"peak {result['rss_peak_mb']} MB, in_no_state 0")


if __name__ == "__main__":
    main()
