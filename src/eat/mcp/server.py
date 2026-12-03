"""stdio MCP server: domain tools for working the books in ERPNext, as a read-only agent user.

It only ever runs with an agent user's API key (Auditor plus Agent), never an admin login,
and refuses to start if that key can do more. Reads go to `agent_tools.tools`; every change to the
books is an Agent Proposal that a person approves in ERPNext. Each call is tagged with its tool
name, so the server-side Agent Action Log reads like the tool calls the agent made.

The owner's own agent holds Owner Agent as well (`eat agent provision --owner`). It gets the Money
tools too: it reads the owner's personal money and categorizes, splits and budgets there directly,
as the owner would. Personal money isn't the books, so these aren't proposals; they are logged
like every other call. The accountant's agent never holds Owner Agent; it reads owner_activity.

    claude mcp add eat -- uv run eat mcp
"""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any, Literal, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ..erp.client import ERPClient, ERPError

AGENT_ROLES = {"Agent", "Auditor"}
OWNER_AGENT = "Owner Agent"
# The warning flags the server accepts (agent_tools.logic.FLAGS). A fixed enum in the tool schemas, so a
# model can't invent one the server would reject.
Flag = Literal["possible_duplicate", "history_looks_wrong", "amount_unusual", "possibly_personal", "description_ambiguous"]
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
PROPOSE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
EDIT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

INSTRUCTIONS = """\
You work an ERPNext company's books as a read-only agent. You can't change anything directly:
every change is a proposal that a person approves in ERPNext, and every call you make is logged there.
The server scores every proposal from the evidence (same evidence, same score). Your own confidence
is recorded for reference only. You can't raise a score; flag a concern and it lowers the tier.

Working bank transactions. Every bank line is in one queue state: Not Examined, Proposed (an open
proposal covers it), Needs Person (the rules engine couldn't decide it, or a reviewer rejected its
proposal) or Reconciled. A background rules engine examines new lines as they're imported.
1. run_rules first. It examines a batch of Not Examined lines: it files proposals for every line the rules
   can decide (your bank rules, transfers and card payments, matches to existing vouchers, payee history)
   and labels the rest Needs Person, with the reason. Call it again until `remaining` is 0.
   Don't redo what it filed.
2. Work the Needs Person lines: list_needs_person, then the next page with after=<next>, until next is
   empty. Each line has its reason. For each: match_candidates, then similar_history.
   - Propose only what the evidence supports, with a rationale a bookkeeper can check.
   - A transfer between the company's own accounts, or a credit card payment, is propose_transfer.
   - A payment that's already recorded in ERPNext is propose_match. A customer or supplier paying an open
     invoice with no payment recorded yet is propose_payment.
   - No history and no match: don't guess. Leave it, and say what a person needs to decide.
3. Review what the rules engine filed in the Review and Hold tiers: review_queue, page by page. Each row says
   why it isn't Bulk, the payee it matched and the description words that payee doesn't have. If one looks
   wrong (a different business that shares a payee's words, an amount far from the payee's usual), call
   flag_proposal with the concern and what it should be. Don't re-propose the line. If you file a proposal
   with a concern of your own, pass flags.
4. Repeating payees with a consistent account are candidates for propose_bank_rule.
A bank line has at most one open proposal: filing on a line that already has one is refused. To disagree
with an open proposal, use flag_proposal; don't file a second one.
Check list_proposals for rejections and their review notes before proposing the same thing again.

The owner's personal lines the accountant sees (income, tax items such as charity, taxes paid,
medical and mortgage, and money between owner and business) are in owner_activity. Nothing else
of the owner's personal money is yours to see.
"""

MONEY_INSTRUCTIONS = """You are also the owner's agent for their personal money (Money), which is not the business books.
Here you act directly, as the owner would: each money_* change takes effect at once and is logged.
- money_transactions finds lines (dates, account, category, words, amount, review status).
- New lines wait in review with a suggested category. money_accept_suggestions takes the suggestion,
  money_categorize picks one, money_split divides a line across categories. A line paid for the
  business on a personal card is Business Expense; the business paying a personal card is Paid by
  Business.
- money_budget and money_set_budget read and set a month's budgets.
- You can't link or unlink banks, or change which categories the accountant sees: ask the owner.
"""


def credentials_path(owner: bool = False) -> Path:
    """The agent's key file: EAT_AGENT_CREDENTIALS, else agent.json (owner-agent.json for the owner's
    agent) in EAT_DATA_DIR."""
    if not owner and os.environ.get("EAT_AGENT_CREDENTIALS"):
        return Path(os.environ["EAT_AGENT_CREDENTIALS"]).expanduser()
    return Path(os.environ.get("EAT_DATA_DIR") or Path.home() / ".local/share/eat") / (
        "owner-agent.json" if owner else "agent.json")


def agent_client() -> ERPClient:
    key, secret = os.environ.get("EAT_AGENT_API_KEY"), os.environ.get("EAT_AGENT_API_SECRET")
    url = os.environ.get("EAT_ERP_URL")
    if not (key and secret):
        path = credentials_path()
        if not path.exists():
            raise SystemExit(f"No agent credentials: run `eat agent provision`, or set EAT_AGENT_API_KEY/SECRET ({path})")
        creds = json.loads(path.read_text())
        key, secret, url = creds["api_key"], creds["api_secret"], creds.get("url") or url  # the key's own site
    erp = ERPClient(url=url, api_key=key, api_secret=secret)
    erp.http.headers["X-Agent-Client"] = os.environ.get("EAT_AGENT_CLIENT", "eat-mcp")
    erp.owner_agent = check_roles(erp.call("agent_tools.api.whoami", "GET"))
    return erp


def check_roles(me: dict) -> bool:
    """Refuse a key that can do more than an agent. True for the owner's agent (Owner Agent as well)."""
    roles = set(me["roles"])
    if roles - AGENT_ROLES - {OWNER_AGENT} or "Agent" not in roles:
        raise SystemExit(f"Refusing to run: {me['user']} has roles {sorted(roles)}; an agent key must hold only Agent "
                         f"and Auditor (and Owner Agent, for the owner's own agent)")
    return OWNER_AGENT in roles


def prune(value: Any) -> Any:
    """Drop null and empty fields: they cost tokens and say nothing."""
    if isinstance(value, dict):
        return {k: prune(v) for k, v in value.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [prune(v) for v in value]
    return value


def compact(value: Any) -> str:
    """A tool result as JSON text with no indentation and no empty fields. The MCP library would
    pretty-print a dict result with indent=2; the benchmark measured this 13% cheaper on Opus."""
    return value if isinstance(value, str) else json.dumps(prune(value), separators=(",", ":"), default=str)


class Tools:
    def __init__(self, erp: ERPClient):
        self.erp = erp

    def get(self, tool: str, method: str, **params) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        return self.erp._request("GET", f"/api/method/{method}", params=params, headers={"X-Agent-Tool": tool})

    def post(self, tool: str, method: str, **body) -> Any:
        return self.erp._request("POST", f"/api/method/{method}", json=body, headers={"X-Agent-Tool": tool})

    def propose(self, tool: str, proposal_type: str, summary: str, payload: dict, rationale: str,
                confidence: Optional[float], flags: Optional[list[str]] = None) -> dict:
        body = {"proposal_type": proposal_type, "summary": summary[:240], "payload": payload,
                "rationale": rationale, "confidence": confidence, "warning_flags": flags or []}
        return self.erp._request("POST", "/api/method/agent_tools.api.propose", json=body, headers={"X-Agent-Tool": tool})


def build(tools: Tools, money: bool = False) -> MCPServer:
    """The tools. With `money` (the owner's agent), the Money tools as well."""
    server = MCPServer("erpnext-agent-tools", instructions=INSTRUCTIONS + ("\n" + MONEY_INSTRUCTIONS if money else ""))

    def call(fn):
        """Surface ERPNext's own error message to the agent, and send results as compact JSON."""
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                out = fn(*args, **kwargs)
            except ERPError as e:
                raise ToolError(re.sub(r"^\d{3} ", "", str(e).split(": ", 1)[-1])) from None
            return out if isinstance(out, str) else compact(out)
        return wrapper

    # -- the rules engine ------------------------------------------------------------

    @server.tool(annotations=PROPOSE)
    @call
    def run_rules(bank_account: Optional[str] = None, recheck: bool = False) -> str:
        """Run the rules engine on the next batch of Not Examined bank lines, oldest first. It files a scored proposal
        for each line your bank rules, transfers, matches or payee history decide, and labels the rest Needs Person
        with the reason (read them with list_needs_person). Returns counts and `remaining`, the lines still to
        examine: call again until it is 0. recheck=true first sends the lines it left before (not ones a person
        rejected) back through it. Run this first."""
        out = tools.post("run_rules", "agent_tools.engine.run", bank_account=bank_account, recheck=int(recheck))
        return {"examined": out["examined"], "filed": len(out["filed"]), "by_tier": out["by_tier"],
                "labelled_needs_person": len(out["left"]), "remaining": out["remaining"],
                "needs_person_total": out["needs_person"]}

    # -- read --------------------------------------------------------------------

    @server.tool(annotations=READ)
    @call
    def list_needs_person(bank_account: Optional[str] = None, after: Optional[str] = None, limit: int = 50) -> str:
        """Bank lines labelled Needs Person, oldest first, each with the reason, one page at a time: {lines, next,
        total}. For the next page pass after=<next>; next is empty on the last page. Filing a proposal on a line
        takes it off this list without making the next page skip any."""
        return tools.get("list_needs_person", "agent_tools.bank_queue.needs_person",
                         bank_account=bank_account, after=after, limit=limit)

    @server.tool(annotations=READ)
    @call
    def queue_health(bank_account: Optional[str] = None) -> str:
        """The bank queue's independent check: unreconciled lines in no state (must be 0 once the engine has run),
        the oldest one's age, and the count in each state."""
        return tools.get("queue_health", "agent_tools.bank_queue.health", bank_account=bank_account)

    @server.tool(annotations=READ)
    @call
    def list_bank_transactions(status: str = "Unreconciled", bank_account: Optional[str] = None, limit: int = 50,
                               queue_state: Optional[str] = None, after: Optional[str] = None) -> str:
        """Bank transactions (default: unreconciled), oldest first, each with its ledger account, queue state and any
        pending proposal. queue_state: Not Examined, Proposed, Needs Person or Reconciled. For the next page pass the
        last row's name as after."""
        return tools.get("list_bank_transactions", "agent_tools.tools.list_bank_transactions",
                         status=status, bank_account=bank_account, limit=limit, queue_state=queue_state, after=after)

    @server.tool(annotations=READ)
    @call
    def similar_history(description: str, deposit: bool = False, company: Optional[str] = None) -> str:
        """How the payee in this bank description has been posted before: accounts, uses, share, typical amounts.
        Set deposit for money in. company is needed only if you see more than one."""
        return tools.get("similar_history", "agent_tools.tools.similar_history", description=description,
                         deposit=int(deposit), company=company)

    @server.tool(annotations=READ)
    @call
    def match_candidates(bank_transaction: str) -> str:
        """Existing payments, invoices and journal entries for exactly this amount within 45 days, best first."""
        return tools.get("match_candidates", "agent_tools.tools.match_candidates", bank_transaction=bank_transaction)

    @server.tool(annotations=READ)
    @call
    def list_accounts(company: Optional[str] = None, root_type: Optional[str] = None, search: Optional[str] = None) -> str:
        """Leaf accounts you can propose posting to. root_type: Asset, Liability, Equity, Income or Expense."""
        rows = tools.get("list_accounts", "agent_tools.tools.list_accounts", company=company, root_type=root_type, search=search)
        # `company` is the same on every row and `account_name` is the name without its suffix.
        return [{k: v for k, v in r.items() if k not in ("company", "account_name")} for r in rows]

    @server.tool(annotations=READ)
    @call
    def trial_balance(company: str, as_of: str) -> str:
        """Account balances at a date (YYYY-MM-DD), debit positive; income and expenses are year to date."""
        return tools.get("trial_balance", "agent_tools.tools.trial_balance", company=company, as_of=as_of)

    @server.tool(annotations=READ)
    @call
    def general_ledger(account: str, from_date: str, to_date: str, limit: int = 100) -> str:
        """Postings to one account between two dates."""
        return tools.get("general_ledger", "agent_tools.tools.general_ledger", account=account,
                         from_date=from_date, to_date=to_date, limit=limit)

    @server.tool(annotations=READ)
    @call
    def list_proposals(status: Optional[Literal["Pending", "Applied", "Rejected", "Failed"]] = None,
                       after: Optional[str] = None, limit: int = 50) -> str:
        """Your proposals and the rules engine's, newest first, with tier, flags, concerns and their review: Pending,
        Applied, Rejected (with the reviewer's note) or Failed (with the error). JSON {proposals, next}; for the next
        page pass after=<next>."""
        return compact(tools.get("list_proposals", "agent_tools.tools.list_proposals", status=status, after=after,
                                 limit=limit))

    # -- review the engine's work ----------------------------------------------------

    @server.tool(annotations=READ)
    @call
    def review_queue(tier: Optional[Literal["Review", "Hold"]] = None, bank_account: Optional[str] = None,
                     after: Optional[str] = None, limit: int = 50) -> str:
        """The rules engine's open proposals in the Review and Hold tiers (both by default), oldest bank line first,
        each with what you need to judge it in one read: the line, the proposed action and target, the score, why it
        isn't Bulk (why_not_bulk), the payee it matched, words_not_in_payee (description words the matched payee
        doesn't have) and the payee's history. JSON {rows, next, total}; pass after=<next> until next is absent.
        If one looks wrong, flag_proposal it."""
        return compact(tools.get("review_queue", "agent_tools.tools.review_queue", tier=tier, bank_account=bank_account,
                                 after=after, limit=limit))

    @server.tool(annotations=PROPOSE)
    @call
    def flag_proposal(proposal: str, concern: str, suggested_action: Optional[str] = None,
                      flag: Optional[Flag] = None) -> str:
        """Raise a concern about an open proposal, for the person who reviews it: what looks wrong and, if you can
        tell, what it should be instead (suggested_action). The proposal itself doesn't change; the concern lowers its
        tier one step (a possible_duplicate or history_looks_wrong flag makes it Hold). It can never raise a tier, and
        only a person approves or rejects."""
        return tools.post("flag_proposal", "agent_tools.api.flag_proposal", proposal=proposal, concern=concern,
                          suggested_action=suggested_action, flag=flag)

    # -- propose ---------------------------------------------------------------

    @server.tool(annotations=PROPOSE)
    @call
    def propose_categorization(bank_transaction: str, rationale: str, account: Optional[str] = None,
                               splits: Optional[list[dict]] = None, party_type: Optional[str] = None,
                               party: Optional[str] = None, summary: Optional[str] = None,
                               confidence: Optional[float] = None, flags: Optional[list[Flag]] = None) -> str:
        """Propose posting a bank transaction to an account (or `splits` of {account, amount}), creating a bank entry
        and reconciling it on approval. Returns the server's preview, score and tier. confidence (0-100) is your own
        estimate, kept for reference; flags lower the tier."""
        payload = {"bank_transaction": bank_transaction, "account": account, "splits": splits,
                   "party_type": party_type, "party": party}
        target = account or ", ".join(s["account"] for s in splits or [])
        return tools.propose("propose_categorization", "Categorize Bank Transaction",
                             summary or f"{bank_transaction} to {target}", {k: v for k, v in payload.items() if v},
                             rationale, confidence, flags)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_match(bank_transaction: str, vouchers: list[dict], rationale: str, confidence: Optional[float] = None,
                      flags: Optional[list[Flag]] = None, summary: Optional[str] = None) -> str:
        """Propose reconciling a bank transaction against existing vouchers: [{payment_doctype, payment_name, amount}]."""
        names = ", ".join(v.get("payment_name", "") for v in vouchers)
        return tools.propose("propose_match", "Match Bank Transaction", summary or f"{bank_transaction} matches {names}",
                             {"bank_transaction": bank_transaction, "vouchers": vouchers}, rationale, confidence, flags)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_payment(bank_transaction: str, invoice_doctype: Literal["Sales Invoice", "Purchase Invoice"], invoice: str,
                        rationale: str, party: Optional[str] = None, amount: Optional[float] = None,
                        confidence: Optional[float] = None, flags: Optional[list[Flag]] = None,
                        summary: Optional[str] = None) -> str:
        """Propose recording a bank line as a payment of an open invoice: a Payment Entry (Receive for a customer's
        Sales Invoice, Pay for a supplier's Purchase Invoice), reconciled to the line on approval. Use it when the
        line pays an invoice that has no payment recorded yet; propose_match is for a payment that is already
        recorded. amount defaults to the invoice's outstanding amount (at most the line's); a part payment is
        allowed. party, if given, must be the invoice's."""
        payload = {"bank_transaction": bank_transaction, "invoice_doctype": invoice_doctype, "invoice": invoice,
                   "party": party, "amount": amount}
        return tools.propose("propose_payment", "Record Payment", summary or f"{bank_transaction} pays {invoice}",
                             {k: v for k, v in payload.items() if v}, rationale, confidence, flags)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_transfer(bank_transaction: str, other_account: str, rationale: str, confidence: Optional[float] = None,
                         mirror_transaction: Optional[str] = None, flags: Optional[list[Flag]] = None,
                         summary: Optional[str] = None) -> str:
        """Propose a transfer between the company's own accounts. other_account is the ledger account on the other side;
        mirror_transaction is the matching bank transaction in that account, if imported."""
        payload = {"bank_transaction": bank_transaction, "other_account": other_account}
        if mirror_transaction:
            payload["mirror_transaction"] = mirror_transaction
        return tools.propose("propose_transfer", "Internal Transfer", summary or f"{bank_transaction} transfer with {other_account}",
                             payload, rationale, confidence, flags)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_journal_entry(company: str, posting_date: str, accounts: list[dict], rationale: str,
                              confidence: Optional[float] = None, user_remark: Optional[str] = None,
                              summary: Optional[str] = None) -> str:
        """Propose a balanced journal entry. accounts: [{account, debit or credit, party_type?, party?}]."""
        payload = {"company": company, "posting_date": posting_date, "accounts": accounts, "user_remark": user_remark}
        return tools.propose("propose_journal_entry", "Journal Entry", summary or user_remark or f"Journal entry {posting_date}",
                             {k: v for k, v in payload.items() if v}, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_bank_rule(rule_name: str, company: str, description_contains: list[str], account: str, rationale: str,
                          confidence: Optional[float] = None, transaction_type: str = "Any", party_type: Optional[str] = None,
                          party: Optional[str] = None, summary: Optional[str] = None) -> str:
        """Propose a Bank Transaction Rule so future transactions whose description contains these words are classified
        to `account`. transaction_type: Any, Withdrawal or Deposit."""
        payload = {"rule_name": rule_name, "company": company, "transaction_type": transaction_type, "account": account,
                   "description_rules": [{"check": "Contains", "value": v} for v in description_contains],
                   "party_type": party_type, "party": party}
        return tools.propose("propose_bank_rule", "Bank Transaction Rule", summary or f"Rule: {rule_name}",
                             {k: v for k, v in payload.items() if v}, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_party(party_type: str, name: str, rationale: str, confidence: Optional[float] = None, group: Optional[str] = None,
                      email_id: Optional[str] = None) -> str:
        """Propose a new Customer or Supplier."""
        if party_type not in ("Customer", "Supplier"):
            raise ToolError("party_type must be Customer or Supplier")
        key = party_type.lower()
        payload = {f"{key}_name": name, f"{key}_group": group, "email_id": email_id}
        return tools.propose("propose_party", party_type, f"New {key}: {name}", {k: v for k, v in payload.items() if v},
                             rationale, confidence)

    # -- the owner's personal lines the accountant sees ---------------------------------

    @server.tool(annotations=READ)
    @call
    def owner_activity(from_date: Optional[str] = None, to_date: Optional[str] = None,
                       show: Optional[Literal["Income", "Tax", "Business"]] = None) -> str:
        """The owner's personal lines the accountant sees, reviewed by the owner or the owner's agent: income, tax items (charity, taxes
        paid, medical, mortgage, student loans, education) and money between owner and business (a personal card the
        business paid, an owner draw, a business purchase on a personal card), with the business bank line where it's
        known. Dates YYYY-MM-DD (default: this year to today). JSON {lines, summary, note}."""
        return tools.get("owner_activity", "agent_tools.tools.owner_activity", from_date=from_date, to_date=to_date,
                         show=show)

    if money:
        money_tools(server, tools, call)
    return server


M = "agent_tools.money.api."


def money_tools(server: MCPServer, tools: Tools, call) -> None:
    """The owner's agent in Money: reads, and the owner's own edits (not proposals; each is logged)."""

    @server.tool(annotations=READ)
    @call
    def money_transactions(start: Optional[str] = None, end: Optional[str] = None, month: Optional[str] = None,
                           account: Optional[str] = None, category: Optional[str] = None, search: Optional[str] = None,
                           status: Optional[Literal["review", "reviewed"]] = None, min_amount: Optional[float] = None,
                           max_amount: Optional[float] = None, limit: int = 100, offset: int = 0) -> str:
        """The owner's personal lines, newest first: dates (start/end YYYY-MM-DD, or month YYYY-MM), an account, a
        category, words in the payee, description or notes, the amount's size (either sign), or status review
        (waiting) / reviewed. Money out is negative. Each line has its category or splits and any suggestion.
        JSON {rows, count, total}; page with offset."""
        return tools.get("money_transactions", M + "transactions", start=start, end=end, month=month, account=account,
                         category=category, search=search, status=status, min_amount=min_amount, max_amount=max_amount,
                         limit=limit, offset=offset, with_total=1)

    @server.tool(annotations=READ)
    @call
    def money_accounts() -> str:
        """The owner's personal accounts (cash, cards, loans, investments), for filtering lines."""
        return tools.get("money_accounts", M + "money_accounts")

    @server.tool(annotations=READ)
    @call
    def money_categories() -> str:
        """The categories, by group, with kind (Spending, Bill, Fund, Income, Transfer) and whether the accountant
        sees them."""
        return tools.get("money_categories", M + "categories")

    @server.tool(annotations=READ)
    @call
    def money_overview(month: Optional[str] = None) -> str:
        """A month's figures (YYYY-MM, default this month): income, spending, money between owner and business,
        balances and what still waits in review."""
        return tools.get("money_overview", M + "overview", month=month)

    @server.tool(annotations=READ)
    @call
    def money_budget(month: Optional[str] = None) -> str:
        """A month's budgets against what was spent, per category (YYYY-MM, default this month)."""
        return tools.get("money_budget", M + "budget", month=month)

    @server.tool(annotations=EDIT)
    @call
    def money_categorize(lines: list[str], category: str) -> str:
        """Give one or more lines a category: they leave review, any split is replaced. Takes effect at once."""
        return {"categorized": tools.post("money_categorize", M + "categorize", names=lines, category=category)}

    @server.tool(annotations=EDIT)
    @call
    def money_accept_suggestions(lines: list[str]) -> str:
        """Accept each line's suggested category (lines without one are left in review)."""
        return {"accepted": tools.post("money_accept_suggestions", M + "accept", names=lines)}

    @server.tool(annotations=EDIT)
    @call
    def money_split(line: str, splits: list[dict]) -> str:
        """Split a line across categories: [{category, amount, note?}], the amounts (in the line's sign) adding up
        to the line's amount."""
        return tools.post("money_split", M + "split", name=line, splits=splits)

    @server.tool(annotations=EDIT)
    @call
    def money_note(line: str, notes: Optional[str] = None) -> str:
        """Set or clear the note on a line."""
        tools.post("money_note", M + "set_note", name=line, notes=notes)
        return {"line": line, "notes": notes}

    @server.tool(annotations=EDIT)
    @call
    def money_unreview(line: str) -> str:
        """Send a line back to review."""
        tools.post("money_unreview", M + "unreview", name=line)
        return {"line": line, "reviewed": False}

    @server.tool(annotations=EDIT)
    @call
    def money_set_budget(month: str, amounts: dict[str, Optional[float]]) -> str:
        """Budgets from `month` (YYYY-MM) on: {category: amount}. Each holds until a later month sets that category
        again; 0 budgets nothing, null ends an earlier budget. Spending, bill and fund categories only."""
        return tools.post("money_set_budget", M + "set_budget", month=month, amounts=amounts)

    @server.tool(annotations=EDIT)
    @call
    def money_add_category(category_name: str, category_group: str,
                           kind: Literal["Spending", "Bill", "Fund", "Income", "Transfer"] = "Spending") -> str:
        """Add a category. Whether the accountant sees it follows the usual rule; only the owner changes that."""
        return {"category": tools.post("money_add_category", M + "save_category", category_name=category_name,
                                       category_group=category_group, kind=kind)}


def main() -> None:
    erp = agent_client()
    build(Tools(erp), money=erp.owner_agent).run("stdio")
