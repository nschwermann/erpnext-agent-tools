"""stdio MCP server: domain tools for working the books in ERPNext, as a read-only agent user.

It only ever runs with an agent user's API key (Auditor plus Agent), never an admin login,
and refuses to start if that key can do more. Reads go to `agent_tools.tools`; every change is
an Agent Proposal that a person approves in ERPNext. Each call is tagged with its tool name, so
the server-side Agent Action Log reads like the tool calls the agent made.

    claude mcp add eat -- uv run eat mcp
"""

from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ..erp.client import ERPClient, ERPError

AGENT_ROLES = {"Agent", "Auditor"}
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
PROPOSE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)

INSTRUCTIONS = """\
You work an ERPNext company's books as a read-only agent. You can't change anything directly:
every change is a proposal that a person approves in ERPNext, and every call you make is logged there.
The server scores every proposal from the evidence (same evidence, same score). Your own confidence
is recorded for reference only. You can't raise a score; flag a concern and it lowers the tier.

Working bank transactions:
1. run_rules first. It files proposals for every line the rules can decide (your bank rules, transfers
   and card payments, matches to existing vouchers, payee history) and returns the lines it couldn't,
   each with the reason. Don't redo what it filed.
2. Work only the lines it left. For each: match_candidates, then similar_history.
   - Propose only what the evidence supports, with a rationale a bookkeeper can check.
   - A transfer between the company's own accounts, or a credit card payment, is propose_transfer.
   - No history and no match: don't guess. Leave it, and say what a person needs to decide.
3. Review what run_rules filed (list_proposals status=Pending): if something looks wrong, say so in your
   summary. If you file a proposal with a concern, pass flags: possible_duplicate, history_looks_wrong,
   amount_unusual, possibly_personal or description_ambiguous.
4. Repeating payees with a consistent account are candidates for propose_bank_rule.
Check list_proposals for rejections and their review notes before proposing the same thing again.
"""


def credentials_path() -> Path:
    return Path(os.environ.get("EAT_DATA_DIR") or Path.home() / ".local/share/eat") / "agent.json"


def agent_client() -> ERPClient:
    key, secret = os.environ.get("EAT_AGENT_API_KEY"), os.environ.get("EAT_AGENT_API_SECRET")
    if not (key and secret):
        path = credentials_path()
        if not path.exists():
            raise SystemExit(f"No agent credentials: run `eat agent provision`, or set EAT_AGENT_API_KEY/SECRET ({path})")
        creds = json.loads(path.read_text())
        key, secret = creds["api_key"], creds["api_secret"]
    erp = ERPClient(url=os.environ.get("EAT_ERP_URL"), api_key=key, api_secret=secret)
    erp.http.headers["X-Agent-Client"] = os.environ.get("EAT_AGENT_CLIENT", "eat-mcp")
    check_roles(erp.call("agent_tools.api.whoami", "GET"))
    return erp


def check_roles(me: dict) -> None:
    if set(me["roles"]) - AGENT_ROLES or "Agent" not in me["roles"]:
        raise SystemExit(f"Refusing to run: {me['user']} has roles {sorted(me['roles'])}; an agent key must hold only Agent and Auditor")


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


def build(tools: Tools) -> MCPServer:
    server = MCPServer("erpnext-agent-tools", instructions=INSTRUCTIONS)

    def call(fn):
        """Surface ERPNext's own error message to the agent."""
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ERPError as e:
                raise ToolError(re.sub(r"^\d{3} ", "", str(e).split(": ", 1)[-1])) from None
        return wrapper

    # -- the rules engine ------------------------------------------------------------

    @server.tool(annotations=PROPOSE)
    @call
    def run_rules(bank_account: Optional[str] = None) -> dict:
        """Run the rules engine over unreconciled bank lines: it files a scored proposal for each line your bank
        rules, transfers, matches or payee history decide, and returns the lines it left, with why. Run this first."""
        return tools.post("run_rules", "agent_tools.engine.run", bank_account=bank_account)

    # -- read --------------------------------------------------------------------

    @server.tool(annotations=READ)
    @call
    def list_bank_transactions(status: str = "Unreconciled", bank_account: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Bank transactions (default: unreconciled), oldest first, each with its ledger account and any pending proposal."""
        return tools.get("list_bank_transactions", "agent_tools.tools.list_bank_transactions",
                         status=status, bank_account=bank_account, limit=limit)

    @server.tool(annotations=READ)
    @call
    def similar_history(description: str, deposit: bool = False) -> dict:
        """How the payee in this bank description has been posted before: accounts, uses, share, typical amounts.
        Set deposit for money in."""
        return tools.get("similar_history", "agent_tools.tools.similar_history", description=description, deposit=int(deposit))

    @server.tool(annotations=READ)
    @call
    def match_candidates(bank_transaction: str) -> list[dict]:
        """Existing payments, invoices and journal entries for exactly this amount within 45 days, best first."""
        return tools.get("match_candidates", "agent_tools.tools.match_candidates", bank_transaction=bank_transaction)

    @server.tool(annotations=READ)
    @call
    def list_accounts(company: Optional[str] = None, root_type: Optional[str] = None, search: Optional[str] = None) -> list[dict]:
        """Leaf accounts you can propose posting to. root_type: Asset, Liability, Equity, Income or Expense."""
        return tools.get("list_accounts", "agent_tools.tools.list_accounts", company=company, root_type=root_type, search=search)

    @server.tool(annotations=READ)
    @call
    def trial_balance(company: str, as_of: str) -> list[dict]:
        """Account balances at a date (YYYY-MM-DD), debit positive; income and expenses are year to date."""
        return tools.get("trial_balance", "agent_tools.tools.trial_balance", company=company, as_of=as_of)

    @server.tool(annotations=READ)
    @call
    def general_ledger(account: str, from_date: str, to_date: str, limit: int = 100) -> list[dict]:
        """Postings to one account between two dates."""
        return tools.get("general_ledger", "agent_tools.tools.general_ledger", account=account,
                         from_date=from_date, to_date=to_date, limit=limit)

    @server.tool(annotations=READ)
    @call
    def list_proposals(status: Optional[str] = None) -> list[dict]:
        """Your proposals and their review: Pending, Applied, Rejected (with the reviewer's note) or Failed (with the error)."""
        return tools.get("list_proposals", "agent_tools.tools.list_proposals", status=status)

    # -- propose ---------------------------------------------------------------

    @server.tool(annotations=PROPOSE)
    @call
    def propose_categorization(bank_transaction: str, rationale: str, account: Optional[str] = None,
                               splits: Optional[list[dict]] = None, party_type: Optional[str] = None,
                               party: Optional[str] = None, summary: Optional[str] = None,
                               confidence: Optional[float] = None, flags: Optional[list[str]] = None) -> dict:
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
                      flags: Optional[list[str]] = None, summary: Optional[str] = None) -> dict:
        """Propose reconciling a bank transaction against existing vouchers: [{payment_doctype, payment_name, amount}]."""
        names = ", ".join(v.get("payment_name", "") for v in vouchers)
        return tools.propose("propose_match", "Match Bank Transaction", summary or f"{bank_transaction} matches {names}",
                             {"bank_transaction": bank_transaction, "vouchers": vouchers}, rationale, confidence, flags)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_transfer(bank_transaction: str, other_account: str, rationale: str, confidence: Optional[float] = None,
                         mirror_transaction: Optional[str] = None, flags: Optional[list[str]] = None,
                         summary: Optional[str] = None) -> dict:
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
                              summary: Optional[str] = None) -> dict:
        """Propose a balanced journal entry. accounts: [{account, debit or credit, party_type?, party?}]."""
        payload = {"company": company, "posting_date": posting_date, "accounts": accounts, "user_remark": user_remark}
        return tools.propose("propose_journal_entry", "Journal Entry", summary or user_remark or f"Journal entry {posting_date}",
                             {k: v for k, v in payload.items() if v}, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_bank_rule(rule_name: str, company: str, description_contains: list[str], account: str, rationale: str,
                          confidence: Optional[float] = None, transaction_type: str = "Any", party_type: Optional[str] = None,
                          party: Optional[str] = None, summary: Optional[str] = None) -> dict:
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
                      email_id: Optional[str] = None) -> dict:
        """Propose a new Customer or Supplier."""
        if party_type not in ("Customer", "Supplier"):
            raise ToolError("party_type must be Customer or Supplier")
        key = party_type.lower()
        payload = {f"{key}_name": name, f"{key}_group": group, "email_id": email_id}
        return tools.propose("propose_party", party_type, f"New {key}: {name}", {k: v for k, v in payload.items() if v},
                             rationale, confidence)

    return server


def main() -> None:
    build(Tools(agent_client())).run("stdio")
