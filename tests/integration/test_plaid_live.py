"""Bank feeds end to end: one Plaid login holding a business card and a personal card.

    EAT_ERP_URL=http://127.0.0.1:8082 EAT_SITE=loadtest.localhost uv run pytest -m integration tests/integration/test_plaid_live.py

A fake Plaid runs in this process; the site is pointed at it with site config `plaid_host` (set
and removed through `docker compose exec`), so linking, syncing and the background worker all run
for real. Scratch sites only, like the other live tests that add companies.
"""

import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from integration.test_agent_tools import admin, books, propose, status_of, word  # noqa: F401
from integration.test_company_scope_live import PERSONAL, personal, refused, scoped, scratch  # noqa: F401
from eat.erp.client import ERPError

pytestmark = pytest.mark.integration
COMPOSE = ["docker", "compose", "-f", str(Path(__file__).parents[2] / "docker" / "compose.yml")]


class FakePlaid:
	"""Just enough of Plaid: one Item, its accounts, and a transaction log read by cursor."""

	def __init__(self, tag):
		self.tag = tag
		self.item_id = f"item-{tag}"
		self.accounts = [self.account("biz", "BizCard", "1111"), self.account("per", "HomeCard", "2222")]
		self.events = []  # ("added" | "modified" | "removed", txn), read in order by cursor
		self.consented = True  # False: payment details and holdings need the person's OK
		self.liabilities, self.holdings = {}, {"holdings": [], "securities": []}
		self.unsupported = set()  # products this bank refuses in update mode, as a car lender refuses investments
		self.requests = []  # (path, body) of every call, for checking what was asked

	def account(self, key, name, mask, type="credit", subtype="credit card", balance=100.0):
		return {"account_id": f"{key}-{self.tag}", "name": f"{name} {self.tag}", "official_name": None, "mask": mask,
				"type": type, "subtype": subtype, "balances": {"current": balance, "available": None, "limit": None}}

	def txn(self, key, amount, date, name="COFFEE"):
		t = {"transaction_id": f"tx-{key}-{self.tag}-{len(self.events)}", "account_id": f"{key}-{self.tag}",
			 "amount": amount, "date": date, "name": f"{name} {self.tag}", "merchant_name": name.title(), "pending": False}
		self.events.append(("added", t))
		return t

	def handle(self, path, body):
		self.requests.append((path, body))
		if path == "/link/token/create":
			refused = sorted(set(body.get("additional_consented_products") or []) & self.unsupported)
			if body.get("access_token") and refused:
				return {"error_code": "INVALID_FIELD", "error_message": f"Update mode: {refused[0]} not supported by Bank {self.tag}"}
			return {"link_token": f"link-{self.tag}-{len(self.requests)}"}
		if path == "/link/token/get":
			return {"link_sessions": [{"results": {"item_add_results": [
				{"public_token": f"public-{self.tag}", "institution": {"name": f"Bank {self.tag}", "institution_id": "ins_1"}}]}}]}
		if path == "/item/public_token/exchange":
			return {"access_token": f"access-{self.tag}", "item_id": self.item_id}
		if path == "/item/get":
			return {"item": {"item_id": self.item_id, "institution_id": "ins_1"}}
		if path == "/accounts/get":
			return {"accounts": self.accounts}
		if path == "/item/remove":
			return {}
		if path in ("/liabilities/get", "/investments/holdings/get") and not self.consented:
			return {"error_code": "ADDITIONAL_CONSENT_REQUIRED", "error_message": "client does not have user consent"}
		if path == "/liabilities/get":
			return {"accounts": self.accounts, "liabilities": self.liabilities}
		if path == "/investments/holdings/get":
			return {"accounts": self.accounts, **self.holdings}
		if path == "/transactions/get":
			ids = set((body.get("options") or {}).get("account_ids") or [])
			got = [t for kind, t in self.events if kind == "added" and (not ids or t["account_id"] in ids)]
			return {"transactions": got, "total_transactions": len(got), "accounts": self.accounts}
		if path == "/transactions/sync":
			start = int(body.get("cursor") or 0)
			page = {"added": [], "modified": [], "removed": []}
			for kind, t in self.events[start:]:
				page[kind].append(t if kind != "removed" else {"transaction_id": t["transaction_id"], "account_id": t["account_id"]})
			return {**page, "accounts": self.accounts, "next_cursor": str(len(self.events)), "has_more": False,
					"transactions_update_status": "HISTORICAL_UPDATE_COMPLETE"}
		return {"error_code": "NOT_FAKED", "error_message": path}


@pytest.fixture(scope="module")
def plaid(admin, scratch):  # noqa: F811
	fake = FakePlaid(word().lower())

	class Handler(BaseHTTPRequestHandler):
		def do_POST(self):
			body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
			out = fake.handle(self.path, body)
			data = json.dumps(out).encode()
			self.send_response(400 if "error_code" in out else 200)
			self.send_header("Content-Type", "application/json")
			self.end_headers()
			self.wfile.write(data)

		def log_message(self, *a):
			pass

	server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
	threading.Thread(target=server.serve_forever, daemon=True).start()
	config = {"plaid_host": f"http://host.docker.internal:{server.server_port}", "plaid_client_id": "fake", "plaid_secret": "fake"}
	for k, v in config.items():
		bench("set-config", k, v, site=scratch)
	restart(admin)  # workers cache site config
	yield fake
	for k in config:
		bench("set-config", k, "", site=scratch)
	restart(admin)
	server.shutdown()


def restart(admin):  # noqa: F811
	subprocess.run([*COMPOSE, "restart", "backend", "queue"], check=True, capture_output=True)
	for _ in range(60):
		try:
			admin.call("frappe.ping", "GET")
			return
		except ERPError:
			time.sleep(1)


def bench(*args, site):
	subprocess.run([*COMPOSE, "exec", "-T", "backend", "bench", "--site", site, *args], check=True, capture_output=True)


def synced(admin, name, after=None, timeout=90):
	"""Wait for the background sync to finish once more than it had at `after`."""
	deadline = time.time() + timeout
	while time.time() < deadline:
		doc = admin.get_doc("Bank Connection", name)
		if doc.get("last_synced") and doc["last_synced"] != after:
			time.sleep(1)  # the job commits its last page before stamping last_synced
			return admin.get_doc("Bank Connection", name)
		time.sleep(1)
	raise AssertionError(f"{name} didn't sync within {timeout}s")


def sync(admin, conn):
	before = admin.get_doc("Bank Connection", conn)["last_synced"]
	admin.call("agent_tools.plaid.sync_now", connection=conn)
	return synced(admin, conn, before)


def lines(admin, fake, key):
	return admin.get_list("Bank Transaction", filters={"transaction_id": ["like", f"tx-{key}-{fake.tag}-%"], "docstatus": 1},
						  fields=["name", "company", "bank_account", "transaction_id", "withdrawal", "deposit", "date"])


@pytest.fixture(scope="module")
def linked(admin, plaid, books, personal):  # noqa: F811
	"""Link the login, before any account is assigned."""
	plaid.txn("biz", 49.99, "2025-12-30", "AWS")       # before the business start date
	plaid.txn("biz", 120.00, "2026-01-05", "AWS")
	plaid.txn("biz", -500.00, "2026-01-20", "PAYMENT")
	plaid.txn("per", 12.50, "2025-06-01", "GROCERY")  # personal: the whole history
	plaid.txn("per", 33.10, "2026-01-07", "GROCERY")
	got = admin.call("agent_tools.plaid.finish", link_token="link-fake")["connections"]
	assert len(got) == 1 and got[0]["unassigned"] == 2
	return synced(admin, got[0]["name"])["name"]


def assign(admin, conn, **by_key):
	doc = admin.get_doc("Bank Connection", conn)
	for row in doc["accounts"]:
		key = row["plaid_account_id"].split("-")[0]
		if key in by_key:
			row.update(by_key[key])
	return admin.update("Bank Connection", conn, {"accounts": doc["accounts"]})


def test_a_new_login_imports_nothing_until_its_accounts_are_assigned(admin, plaid, linked):
	doc = admin.get_doc("Bank Connection", linked)
	assert {r["status"] for r in doc["accounts"]} == {"Unassigned"} and doc["unassigned"] == 2
	assert not lines(admin, plaid, "biz") and not lines(admin, plaid, "per")
	assert doc["access_token"] != f"access-{plaid.tag}"  # stored encrypted, never returned


@pytest.fixture(scope="module")
def assigned(admin, plaid, linked, books, personal):  # noqa: F811
	assign(admin, linked, biz={"company": books["company"], "import_from": "2026-01-01"}, per={"company": PERSONAL})
	admin.call("agent_tools.plaid.create_ledgers", connection=linked)
	doc = sync(admin, linked)
	assert doc["unassigned"] == 0
	return {r["plaid_account_id"].split("-")[0]: r for r in doc["accounts"]}


def test_each_card_of_one_login_goes_to_its_own_company(admin, plaid, books, assigned):
	biz, per = lines(admin, plaid, "biz"), lines(admin, plaid, "per")
	assert {l["company"] for l in biz} == {books["company"]} and {l["bank_account"] for l in biz} == {assigned["biz"]["bank_account"]}
	assert {l["company"] for l in per} == {PERSONAL} and {l["bank_account"] for l in per} == {assigned["per"]["bank_account"]}
	assert sorted(l["date"] for l in biz) == ["2026-01-05", "2026-01-20"]  # the 2025 line is before the start date
	assert sorted(l["date"] for l in per) == ["2025-06-01", "2026-01-07"]
	assert {(l["withdrawal"], l["deposit"]) for l in biz} == {(120.0, 0.0), (0.0, 500.0)}


def test_syncing_again_adds_nothing(admin, plaid, assigned, linked):
	before = len(lines(admin, plaid, "biz")) + len(lines(admin, plaid, "per"))
	admin.update("Bank Connection", linked, {"sync_cursor": ""})  # a form can't reset the cursor ...
	sync(admin, linked)
	assert len(lines(admin, plaid, "biz")) + len(lines(admin, plaid, "per")) == before


def test_a_card_added_at_the_bank_is_held_until_assigned(admin, plaid, assigned, linked):
	plaid.accounts.append(plaid.account("new", "Venture", "3333"))
	plaid.txn("new", 9.99, "2026-02-01")
	doc = sync(admin, linked)
	row = next(r for r in doc["accounts"] if r["plaid_account_id"].startswith("new-"))
	assert row["status"] == "Unassigned" and not row.get("company") and doc["unassigned"] == 1
	assert not lines(admin, plaid, "new")
	assign(admin, linked, new={"company": PERSONAL})
	admin.call("agent_tools.plaid.create_ledgers", connection=linked)
	sync(admin, linked)  # assigning cleared the cursor: the held line comes in now
	assert [l["company"] for l in lines(admin, plaid, "new")] == [PERSONAL]


def test_moving_to_another_ledger_in_the_same_company_keeps_the_lines(admin, plaid, assigned, linked):
	doc = admin.get_doc("Bank Connection", linked)
	row = next(r for r in doc["accounts"] if r["plaid_account_id"].startswith("new-"))
	before = {l["name"] for l in lines(admin, plaid, "new")}
	parent = admin.get_doc("Account", row["ledger"])["parent_account"]
	other = admin.insert({"doctype": "Account", "account_name": f"Venture again {plaid.tag}", "company": PERSONAL,
						  "parent_account": parent, "account_type": "Bank"})["name"]
	moved = admin.call("agent_tools.plaid.move_account", connection=linked, row=row["name"], company=PERSONAL, ledger=other)
	assert moved == {"cancelled": 0, "kept": len(before)}
	assert {l["name"] for l in lines(admin, plaid, "new")} == before
	assert admin.get_doc("Bank Account", row["bank_account"])["account"] == other


def test_a_line_the_bank_removes_is_cancelled(admin, plaid, assigned, linked):
	t = plaid.txn("per", 7.00, "2026-02-03", "SNACK")
	sync(admin, linked)
	assert t["transaction_id"] in {l["transaction_id"] for l in lines(admin, plaid, "per")}
	plaid.events.append(("removed", t))
	sync(admin, linked)
	assert t["transaction_id"] not in {l["transaction_id"] for l in lines(admin, plaid, "per")}


def test_changing_an_imported_accounts_company_is_refused_on_the_form(admin, assigned, linked, books):
	with pytest.raises(ERPError) as e:
		assign(admin, linked, per={"company": books["company"], "ledger": assigned["biz"]["ledger"]})
	assert "Move Account" in str(e.value)


def test_moving_is_refused_while_a_line_has_an_open_proposal(admin, plaid, assigned, linked, books):
	line = lines(admin, plaid, "biz")[0]["name"]
	expense = admin.get_list("Account", filters={"company": books["company"], "root_type": "Expense", "is_group": 0}, limit=1)[0]["name"]
	propose(admin, "Categorize Bank Transaction", {"bank_transaction": line, "account": expense})
	with pytest.raises(ERPError) as e:
		admin.call("agent_tools.plaid.move_account", connection=linked, row=assigned["biz"]["name"], company=PERSONAL)
	assert "open proposal" in str(e.value)


def test_moving_an_account_cancels_its_lines_and_imports_them_into_the_new_company(admin, plaid, assigned, linked, books):
	assert lines(admin, plaid, "per")
	before = admin.get_doc("Bank Connection", linked)["last_synced"]
	moved = admin.call("agent_tools.plaid.move_account", connection=linked, row=assigned["per"]["name"])
	assert moved["cancelled"] >= 2
	doc = synced(admin, linked, before)
	assert not lines(admin, plaid, "per")  # unassigned again: nothing imported
	assert next(r for r in doc["accounts"] if r["name"] == assigned["per"]["name"])["status"] == "Unassigned"
	assign(admin, linked, per={"company": PERSONAL, "ledger": assigned["per"]["ledger"]})
	sync(admin, linked)
	assert {l["company"] for l in lines(admin, plaid, "per")} == {PERSONAL}


def test_the_agent_never_sees_the_connection_or_the_other_companys_lines(scoped, admin, plaid, assigned, linked):  # noqa: F811
	assert refused(scoped.get_list, "Bank Connection") == 403
	assert refused(scoped.get_doc, "Bank Connection", linked) == 403
	assert refused(scoped.call, "agent_tools.plaid.link_token") == 403
	assert refused(scoped.call, "agent_tools.plaid.sync_now") == 403
	seen = {r["name"] for r in scoped.call("agent_tools.tools.list_bank_transactions", "GET", limit=1000)}
	assert not seen & {l["name"] for l in lines(admin, plaid, "per")}
	assert {l["name"] for l in lines(admin, plaid, "biz")} <= seen


def test_accounts_come_only_from_the_bank(admin, linked):
	doc = admin.get_doc("Bank Connection", linked)
	with pytest.raises(ERPError) as e:
		admin.update("Bank Connection", linked, {"accounts": [*doc["accounts"], {"account_name": "Made up", "company": PERSONAL}]})
	assert "come from the bank" in str(e.value)



def test_loans_and_investments_are_tracked_by_balance_with_payments_and_holdings(admin, plaid, assigned, linked):
	plaid.accounts += [plaid.account("home", "Mortgage", "5555", "loan", "mortgage", 250000.00),
					   plaid.account("car", "Installment Loan", "6666", "loan", "loan", 8000.00),
					   plaid.account("ira", "SEP-IRA", "7777", "investment", "sep ira", 100000.00)]
	plaid.txn("car", -400.00, "2026-10-30", "PAYMENT")  # a car loan Plaid has no payment details for
	plaid.liabilities = {"mortgage": [{"account_id": f"home-{plaid.tag}", "next_monthly_payment": 1800.00,
									   "next_payment_due_date": "2026-12-01", "interest_rate": {"percentage": 3.25}}]}
	plaid.holdings = {"holdings": [{"account_id": f"ira-{plaid.tag}", "security_id": "s1", "quantity": 100, "institution_price": 1000.00,
									"institution_value": 100000.00, "cost_basis": 80000.0}],
					  "securities": [{"security_id": "s1", "name": "Total Market Index", "ticker_symbol": "FSKAX", "type": "mutual fund"}]}
	plaid.consented = False
	sync(admin, linked)  # lists the new accounts, Unassigned
	assign(admin, linked, home={"company": PERSONAL, "balance_only": 1}, car={"company": PERSONAL, "balance_only": 1},
		   ira={"company": PERSONAL, "balance_only": 1})
	doc = refreshed(admin, linked)
	assert "Allow loans and investments" in (doc.get("details_error") or "") and doc.get("needs_consent") == 1
	waiting = admin.call("agent_tools.money.api.overview", "GET")["banks"]
	assert {"name": linked, "action": "consent"}.items() <= next(b for b in waiting if b["name"] == linked).items()
	rows = {r["plaid_account_id"].split("-")[0]: r for r in doc["accounts"]}
	assert {rows[k]["status"] for k in ("home", "car", "ira")} == {"Balance Only"}
	assert rows["home"]["balance"] == 250000.00  # balances need no consent
	assert rows["car"]["minimum_payment"] == 400.00 and rows["car"]["payment_source"] == "Estimated from payments"

	plaid.consented = True  # the person clicked Allow loans and investments
	doc = refreshed(admin, linked)
	assert not doc.get("details_error") and not doc.get("needs_consent")
	assert linked not in {b["name"] for b in admin.call("agent_tools.money.api.overview", "GET")["banks"]}
	asked = [b["options"]["account_ids"] for p, b in plaid.requests if p == "/liabilities/get"][-1]
	assert f"home-{plaid.tag}" in asked and f"car-{plaid.tag}" not in asked  # Plaid has no details for a car loan

	plaid.unsupported = {"investments"}  # Allow asks only for what the bank offers
	assert admin.call("agent_tools.plaid.link_token", connection=linked, consent=1)["link_token"]
	asks = [b["additional_consented_products"] for p, b in plaid.requests if p == "/link/token/create" and b.get("access_token")]
	assert asks[-2:] == [["liabilities", "investments"], ["liabilities"]]
	plaid.unsupported = set()
	rows = {r["plaid_account_id"].split("-")[0]: r for r in doc["accounts"]}
	assert (rows["home"]["minimum_payment"], rows["home"]["next_payment_due"], rows["home"]["interest_rate"]) == (1800.00, "2026-12-01", 3.25)
	held = admin.get_list("Bank Holding", filters={"connection": linked}, fields=["security", "ticker", "value", "gain", "company"])
	assert held == [{"security": "Total Market Index", "ticker": "FSKAX", "value": 100000.00, "gain": 20000.00, "company": PERSONAL}]
	assert not lines(admin, plaid, "car")  # balance only: no bank lines

	payments = admin.call("frappe.desk.query_report.run", "GET", report_name="Upcoming Payments", filters='{"company": "%s"}' % PERSONAL)
	due = {r["account"]: r["minimum_payment"] for r in payments["result"] if isinstance(r, dict) and plaid.tag in (r.get("account") or "")}
	assert due[f"Mortgage {plaid.tag} 5555"] == 1800.00 and due[f"Installment Loan {plaid.tag} 6666"] == 400.00


def refreshed(admin, conn, timeout=60):
	before = admin.get_doc("Bank Connection", conn).get("details_refreshed")
	admin.call("agent_tools.plaid.refresh_balances", connection=conn)
	deadline = time.time() + timeout
	while time.time() < deadline:
		doc = admin.get_doc("Bank Connection", conn)
		if doc.get("details_refreshed") and doc["details_refreshed"] != before:
			return doc
		time.sleep(1)
	raise AssertionError("balances weren't refreshed")
