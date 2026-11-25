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

Working bank transactions:
1. list_bank_transactions for what's unreconciled. Skip any with a pending_proposal.
2. match_candidates first: if an existing payment or invoice is this transaction, propose_match.
3. Otherwise similar_history on the description: how this payee was posted before.
   Propose a categorization only when the history supports it, and set confidence honestly:
   a consistent history is high; a spread across accounts or a single prior use is lower; say why.
4. A transfer between the company's own bank accounts is propose_transfer, not an expense.
5. No history and no match: don't guess. Leave it, and say what a person needs to decide.
6. Repeating payees with a consistent account are candidates for propose_bank_rule.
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

    def propose(self, tool: str, proposal_type: str, summary: str, payload: dict, rationale: str,
                confidence: float) -> dict:
        body = {"proposal_type": proposal_type, "summary": summary[:240], "payload": payload,
                "rationale": rationale, "confidence": confidence}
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

    # -- read --------------------------------------------------------------------

    @server.tool(annotations=READ)
    @call
    def list_bank_transactions(status: str = "Unreconciled", bank_account: Optional[str] = None, limit: int = 50) -> list[dict]:
        """Bank transactions (default: unreconciled), oldest first, each with its ledger account and any pending proposal."""
        return tools.get("list_bank_transactions", "agent_tools.tools.list_bank_transactions",
                         status=status, bank_account=bank_account, limit=limit)

    @server.tool(annotations=READ)
    @call
    def similar_history(description: str) -> dict:
        """How past transactions from the payee in this bank description were posted: accounts, counts, typical amounts, examples."""
        return tools.get("similar_history", "agent_tools.tools.similar_history", description=description)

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
    def propose_categorization(bank_transaction: str, rationale: str, confidence: float, account: Optional[str] = None,
                               splits: Optional[list[dict]] = None, party_type: Optional[str] = None,
                               party: Optional[str] = None, summary: Optional[str] = None) -> dict:
        """Propose posting a bank transaction to an account (or `splits` of {account, amount}), creating a bank entry
        and reconciling it on approval. confidence is 0-100. Returns the server's preview of exactly what will post."""
        payload = {"bank_transaction": bank_transaction, "account": account, "splits": splits,
                   "party_type": party_type, "party": party}
        target = account or ", ".join(s["account"] for s in splits or [])
        return tools.propose("propose_categorization", "Categorize Bank Transaction",
                             summary or f"{bank_transaction} to {target}", {k: v for k, v in payload.items() if v},
                             rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_match(bank_transaction: str, vouchers: list[dict], rationale: str, confidence: float,
                      summary: Optional[str] = None) -> dict:
        """Propose reconciling a bank transaction against existing vouchers: [{payment_doctype, payment_name, amount}]."""
        names = ", ".join(v.get("payment_name", "") for v in vouchers)
        return tools.propose("propose_match", "Match Bank Transaction", summary or f"{bank_transaction} matches {names}",
                             {"bank_transaction": bank_transaction, "vouchers": vouchers}, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_transfer(bank_transaction: str, other_account: str, rationale: str, confidence: float,
                         mirror_transaction: Optional[str] = None, summary: Optional[str] = None) -> dict:
        """Propose a transfer between the company's own accounts. other_account is the ledger account on the other side;
        mirror_transaction is the matching bank transaction in that account, if imported."""
        payload = {"bank_transaction": bank_transaction, "other_account": other_account}
        if mirror_transaction:
            payload["mirror_transaction"] = mirror_transaction
        return tools.propose("propose_transfer", "Internal Transfer", summary or f"{bank_transaction} transfer with {other_account}",
                             payload, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_journal_entry(company: str, posting_date: str, accounts: list[dict], rationale: str, confidence: float,
                              user_remark: Optional[str] = None, summary: Optional[str] = None) -> dict:
        """Propose a balanced journal entry. accounts: [{account, debit or credit, party_type?, party?}]."""
        payload = {"company": company, "posting_date": posting_date, "accounts": accounts, "user_remark": user_remark}
        return tools.propose("propose_journal_entry", "Journal Entry", summary or user_remark or f"Journal entry {posting_date}",
                             {k: v for k, v in payload.items() if v}, rationale, confidence)

    @server.tool(annotations=PROPOSE)
    @call
    def propose_bank_rule(rule_name: str, company: str, description_contains: list[str], account: str, rationale: str,
                          confidence: float, transaction_type: str = "Any", party_type: Optional[str] = None,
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
    def propose_party(party_type: str, name: str, rationale: str, confidence: float, group: Optional[str] = None,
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
