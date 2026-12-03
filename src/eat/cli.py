"""`eat` command line: QBO -> ERPNext migration and the agent MCP server."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date


def cmd_qbo_check(args: argparse.Namespace) -> int:
    from .qbo.client import QBOClient
    c = QBOClient()
    env = "sandbox" if c.creds.sandbox else "production"
    print(f"Connected to {c.company_info().get('CompanyName')} ({env}, realm {c.realm_id})")
    return 0


def cmd_auth_url(args: argparse.Namespace) -> int:
    from .qbo.auth import auth_url
    print(json.dumps(auth_url(), indent=2))
    return 0


def cmd_exchange(args: argparse.Namespace) -> int:
    from .qbo.auth import exchange
    print(json.dumps(exchange(args.code, args.realm_id, args.state, args.returned_state, args.env), indent=2))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    from .qbo.client import QBOClient
    from .qbo.extract import extract
    c = QBOClient()
    if not c.creds.sandbox and not args.production:
        print("Refusing to snapshot a production company without --production.", file=sys.stderr)
        return 2
    out = extract(c, as_of=date.fromisoformat(args.as_of) if args.as_of else None)
    print(f"Snapshot written to {out}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    from .migrate import plan as planmod
    from .migrate.snapshot import Snapshot
    snap = Snapshot(args.snapshot) if args.snapshot else Snapshot.latest()
    p = planmod.build(snap, timezone=args.timezone, include_transactions=not args.masters_only,
                      company_name=args.company_name, abbr=args.abbr)
    out, digest = planmod.write(p, snap)
    print(f"{len(p.ops)} operations, {len(p.unmapped)} unmapped. Review {out}/plan.md (hash {digest[:12]})")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    from .erp.client import ERPClient
    from .migrate import plan as planmod
    from .migrate.apply import Applier
    from .migrate.snapshot import Snapshot
    snap = Snapshot(args.snapshot) if args.snapshot else Snapshot.latest()
    stats = Applier(ERPClient(), planmod.run_dir(snap)).apply(stop_on_error=not args.keep_going)
    print(stats)
    return 1 if stats["failed"] else 0


def cmd_verify(args: argparse.Namespace) -> int:
    from .erp.client import ERPClient
    from .migrate import plan as planmod
    from .migrate.snapshot import Snapshot
    from .migrate.verify import Verifier
    snap = Snapshot(args.snapshot) if args.snapshot else Snapshot.latest()
    ok, out = Verifier(ERPClient(), snap, planmod.run_dir(snap)).verify()
    print(f"{'PASS' if ok else 'FAIL'}: see {out}")
    return 0 if ok else 1


def cmd_company_group(args: argparse.Namespace) -> int:
    from .company import group
    from .erp.client import ERPClient
    group(ERPClient(), parent=args.parent, parent_abbr=args.parent_abbr, business=args.business,
          personal=args.personal, personal_abbr=args.personal_abbr)
    return 0


def cmd_agent_provision(args: argparse.Namespace) -> int:
    import os
    from .erp.client import ERPClient
    from .mcp.server import credentials_path
    admin = ERPClient()
    keys = admin.call("agent_tools.api.provision_agent", email=args.email, full_name=args.name,
                      company=args.company, owner=int(args.owner))
    companies = keys.pop("companies", "all")
    roles = keys.pop("roles", ["Auditor", "Agent"])
    keys["url"] = admin.url  # the MCP server talks to the site the key belongs to
    path = credentials_path(owner=args.owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)  # an existing file keeps its mode through O_CREAT
    with os.fdopen(fd, "w") as f:
        json.dump(keys, f)
    seen = "every company" if companies == "all" else ", ".join(companies)
    print(f"Agent user {keys['user']} ({' + '.join(roles)}), sees {seen}. Key saved to {path}")
    if args.owner:
        print(f"Run its MCP server with EAT_AGENT_CREDENTIALS={path}")
    return 0


def cmd_agent_rules(args: argparse.Namespace) -> int:
    """Run the engine a batch at a time until no line is left to examine."""
    from .mcp.server import agent_client
    erp = agent_client()
    filed, left, recheck, stalled = 0, 0, int(args.recheck), 0
    while True:
        out = erp._request("POST", "/api/method/agent_tools.engine.run",
                           json={"bank_account": args.bank_account, "limit": args.batch, "recheck": recheck},
                           headers={"X-Agent-Tool": "eat agent rules"})
        recheck = 0
        filed, left = filed + len(out["filed"]), left + len(out["left"])
        if args.verbose:
            for f in out["filed"]:
                print(f"  {f['tier']:<7} {f['confidence']:>3}%  {f['decision']}")
            for line in out["left"]:
                print(f"  left    {(line.get('description') or '')[:40]:<40}  {line['reason']}")
        tiers = ", ".join(f"{n} {t}" for t, n in out["by_tier"].items())
        print(f"Examined {out['examined']}: filed {len(out['filed'])} ({tiers}), {len(out['left'])} need a person. "
              f"{out['remaining']:,} left to examine.", flush=True)
        if not out["remaining"] or args.once:
            break
        # Lines another run is examining right now are skipped here; the background sweep finishes them.
        stalled = stalled + 1 if not out["examined"] else 0
        if stalled >= 3:
            print("Nothing examined in three batches: the background sweep is working the same lines. "
                  "Check with `eat agent queue-health`.")
            break
    print(f"Filed {filed} in all. {out['needs_person']:,} lines need a person: `eat agent needs-person`.")
    return 0


def cmd_agent_queue_health(args: argparse.Namespace) -> int:
    from .mcp.server import agent_client
    h = agent_client().call("agent_tools.bank_queue.health", "GET", bank_account=args.bank_account)
    if args.json:
        print(json.dumps(h, indent=1))
    else:
        print(f"{h['site']}: {h['in_no_state']:,} unreconciled lines in no state"
              + (f", the oldest {h['oldest_age_seconds'] // 60:,} min ({h['oldest_in_no_state']})" if h["in_no_state"] else "")
              + f". Sweep: {h['sweep'] or 'idle'}.")
        print("  " + ", ".join(f"{s} {n:,}" for s, n in h["by_state"].items()) + f", mislabeled {h['mislabeled']:,}")
    return 0 if h["ok"] else 1


def cmd_agent_needs_person(args: argparse.Namespace) -> int:
    from .mcp.server import agent_client
    erp, after, shown = agent_client(), args.after, 0
    while True:
        page = erp.call("agent_tools.bank_queue.needs_person", "GET", bank_account=args.bank_account, after=after, limit=100)
        for line in page["lines"]:
            print(f"  {line['bank_transaction']}  {line['date']}  {line['amount']:>11,.2f}  "
                  f"{(line['description'] or '')[:40]:<40}  {line['reason']}")
        shown += len(page["lines"])
        after = page["next"]
        if not after or (args.limit and shown >= args.limit):
            break
    print(f"{shown:,} of {page['total']:,} lines that need a person" + (f"; continue with --after {after}" if after else ""))
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp.server import main as serve
    serve()
    return 0


def cmd_bank_import(args: argparse.Namespace) -> int:
    from pathlib import Path
    from .bank import import_csv
    from .erp.client import ERPClient
    stats = import_csv(ERPClient(), Path(args.csv), args.account)
    print(f"{stats['added']} added, {stats['skipped']} already imported, into {stats['bank_account']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="eat", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    qbo = sub.add_parser("qbo", help="QuickBooks Online (read-only)").add_subparsers(dest="qbo_cmd", required=True)
    qbo.add_parser("check", help="Test the QBO connection").set_defaults(func=cmd_qbo_check)
    qbo.add_parser("auth-url", help="Print an OAuth consent URL and state").set_defaults(func=cmd_auth_url)
    exc = qbo.add_parser("exchange", help="Exchange an OAuth code and store tokens in 1Password")
    exc.add_argument("--code", required=True)
    exc.add_argument("--realm-id", required=True)
    exc.add_argument("--state", required=True, help="State printed by auth-url")
    exc.add_argument("--returned-state", required=True, help="State on the redirect URL")
    exc.add_argument("--env", choices=["sandbox", "production"], default="sandbox")
    exc.set_defaults(func=cmd_exchange)

    mig = sub.add_parser("migrate", help="QBO -> ERPNext migration").add_subparsers(dest="mig_cmd", required=True)
    ex = mig.add_parser("extract", help="Snapshot the QBO company to $EAT_DATA_DIR")
    ex.add_argument("--as-of", help="Snapshot date for reports (default today)")
    ex.add_argument("--production", action="store_true", help="Allow snapshotting a production company")
    ex.set_defaults(func=cmd_extract)

    pl = mig.add_parser("plan", help="Build the migration plan (dry run) from a snapshot")
    pl.add_argument("--snapshot", help="Snapshot directory (default: latest)")
    pl.add_argument("--timezone", default="America/Chicago")
    pl.add_argument("--masters-only", action="store_true", help="Company, accounts, parties and items only")
    pl.add_argument("--company-name", help="Name the ERPNext company this instead of QBO's company name")
    pl.add_argument("--abbr", help="The company's abbreviation, the suffix on its accounts (default: initials)")
    pl.set_defaults(func=cmd_plan)
    ap = mig.add_parser("apply", help="Apply the reviewed plan to ERPNext (idempotent, resumable)")
    ap.add_argument("--snapshot", help="Snapshot directory (default: latest)")
    ap.add_argument("--keep-going", action="store_true", help="Continue past failed operations")
    ap.set_defaults(func=cmd_apply)

    ve = mig.add_parser("verify", help="Compare QBO and ERPNext trial balances at every month-end")
    ve.add_argument("--snapshot", help="Snapshot directory (default: latest)")
    ve.set_defaults(func=cmd_verify)

    co = sub.add_parser("company", help="Companies on the site").add_subparsers(dest="company_cmd", required=True)
    gr = co.add_parser("group", help="Put the migrated business and a personal company under a group parent (run after the migration)")
    gr.add_argument("--parent", required=True, help="The group parent, which never posts")
    gr.add_argument("--parent-abbr", required=True)
    gr.add_argument("--business", required=True, help="The migrated company")
    gr.add_argument("--personal", required=True, help="The personal company to create")
    gr.add_argument("--personal-abbr", required=True)
    gr.set_defaults(func=cmd_company_group)

    agent = sub.add_parser("agent", help="The agent's ERPNext user").add_subparsers(dest="agent_cmd", required=True)
    pr = agent.add_parser("provision", help="Create the read-only agent user and save its API key (needs an admin login)")
    pr.add_argument("--email", default="agent@eat.localhost")
    pr.add_argument("--name", default="Bookkeeping Agent")
    pr.add_argument("--company", help="Limit the agent to this one company; required when the site holds more than one")
    pr.add_argument("--owner", action="store_true",
                    help="The owner's own agent: also works the owner's personal Money (role Owner Agent). Saved to "
                         "owner-agent.json. Never for the accountant's agent")
    pr.set_defaults(func=cmd_agent_provision)
    ru = agent.add_parser("rules", help="Run the rules engine as the agent: a scored proposal for every line it can decide")
    ru.add_argument("--bank-account", help="Only this Bank Account")
    ru.add_argument("--batch", type=int, default=500, help="Lines per request (at most 5,000)")
    ru.add_argument("--once", action="store_true", help="One batch only")
    ru.add_argument("--recheck", action="store_true", help="First send the lines it left before back through it")
    ru.add_argument("-v", "--verbose", action="store_true", help="Print every line filed or left")
    ru.set_defaults(func=cmd_agent_rules)
    qh = agent.add_parser("queue-health", help="Unreconciled bank lines in no state (must be 0); exits 1 if any")
    qh.add_argument("--bank-account", help="Only this Bank Account")
    qh.add_argument("--json", action="store_true")
    qh.set_defaults(func=cmd_agent_queue_health)
    np = agent.add_parser("needs-person", help="List the bank lines that need a person, with the reason, oldest first")
    np.add_argument("--bank-account", help="Only this Bank Account")
    np.add_argument("--after", help="Start after this Bank Transaction (from a previous listing)")
    np.add_argument("--limit", type=int, default=0, help="Stop after this many (default: all)")
    np.set_defaults(func=cmd_agent_needs_person)
    sub.add_parser("mcp", help="Run the MCP server on stdio, as the agent user").set_defaults(func=cmd_mcp)

    bank = sub.add_parser("bank", help="Bank statements").add_subparsers(dest="bank_cmd", required=True)
    bi = bank.add_parser("import", help="Import a statement CSV as Bank Transactions (Date, Description, Amount)")
    bi.add_argument("csv")
    bi.add_argument("--account", required=True, help='Ledger account, e.g. "Checking - SCU3"')
    bi.set_defaults(func=cmd_bank_import)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
