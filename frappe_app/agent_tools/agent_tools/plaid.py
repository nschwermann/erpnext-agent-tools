"""Bank feeds through Plaid: link bank logins, assign each account to a company, pull the lines.

**Linking** (`link_token`, `finish`) uses Plaid Link in Multi-Item mode, so several banks are linked
in one session. It gives Plaid the person's email, so a returning Plaid user (someone who saved
these banks to a Plaid Passport) can pick their saved connections instead of
signing in to each bank again. It asks for 730 days of history, the most Plaid gives, which is
fixed when a login is linked.

**Each login is a Bank Connection** that belongs to the site, not to a company. Its access token is
encrypted in Frappe's password store. Only the owner (Personal Finance) can open the record or call
anything here, since a login can hold personal accounts; System Manager alone can't. Every account
it shares is listed on it, starting Unassigned. A person assigns each account a company and a
ledger account (see `feeds.py` for what then happens to its lines). Nothing defaults to a company.

**Syncing** (`sync_connection`) reads /transactions/sync from the connection's saved cursor and
creates a submitted Bank Transaction per posted line of each assigned account, which puts the line
in that company's bank queue. Pending lines of personal (Money) accounts are kept as Money Pending
until Plaid settles or drops them; a business account's pending lines are skipped. A line is identified by Plaid's `transaction_id`, so a rerun adds
nothing. Assigning an account clears the cursor, so the next sync re-reads the whole history and
imports the lines held while the account was unassigned. Syncs run hourly while the site is awake
(the 6-hourly tick wakes it), after linking, and from the "Sync now" button. No webhooks: the site
sleeps when idle, and polling the cursor loses nothing.

**Moving** an account to another company (`move_account`) is refused while any of its lines is
reconciled or has an open proposal. Otherwise its lines are cancelled in the old company and
imported again into the new one.

Credentials come from the environment (`PLAID_CLIENT_ID`, `PLAID_SECRET`, `PLAID_ENV`:
production or sandbox, `PLAID_CLIENT_NAME`: the name Link shows) or the same names lowercased in
site config. Site config `plaid_host` points the site at a fake Plaid (tests/integration/test_plaid_live.py).
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import Counter

import frappe
import requests
from frappe import _
from frappe.utils import flt, now_datetime

from agent_tools import feeds
from agent_tools.feeds import ASSIGNED, BALANCE_ONLY, IMPORT, MONEY, NOT_SHARED, UNASSIGNED

DOCTYPE = "Bank Connection"
HOSTS = {"production": "https://production.plaid.com", "sandbox": "https://sandbox.plaid.com"}
DAYS_REQUESTED = 730
# Asked for at linking but read only when used (billed from the first call): payment details for cards
# and loans, and investment holdings.
CONSENTED = ["liabilities", "investments"]
USER_KEY = "agent_tools_plaid_user_id"


class PlaidError(Exception):
	def __init__(self, body: dict, status: int = 0):
		self.code = body.get("error_code") or f"HTTP_{status}"
		self.type = body.get("error_type")
		self.message = body.get("error_message") or str(body)[:300]
		self.request_id = body.get("request_id")
		super().__init__(f"{self.code}: {self.message}")


def _conf(name: str) -> str | None:
	return os.environ.get(name) or frappe.conf.get(name.lower())


def configured() -> bool:
	return bool(_conf("PLAID_CLIENT_ID") and _conf("PLAID_SECRET"))


class Client:
	def __init__(self):
		if not configured():
			frappe.throw(_("Plaid isn't set up on this site: set PLAID_CLIENT_ID and PLAID_SECRET."))
		env = (_conf("PLAID_ENV") or "production").lower()
		if env not in HOSTS:
			frappe.throw(_("PLAID_ENV must be production or sandbox, not {0}").format(env))
		self.host = frappe.conf.get("plaid_host") or HOSTS[env]  # plaid_host: a fake Plaid, for tests only
		self.auth = {"client_id": _conf("PLAID_CLIENT_ID"), "secret": _conf("PLAID_SECRET")}

	def post(self, path: str, **body) -> dict:
		r = requests.post(self.host + path, json={**self.auth, **body}, timeout=60)
		try:
			data = r.json()
		except ValueError:
			data = {"error_message": r.text[:300]}
		if r.status_code >= 400 or data.get("error_code"):
			raise PlaidError(data, r.status_code)
		return data


def client() -> Client:
	return Client()


OWNER = "Personal Finance"


def _owner():
	"""Every bank login can hold personal accounts (Money), with their balances, limits and payments, and
	its access token reads them all at the bank. So managing connections needs Personal Finance, like
	the Bank Connection doctype itself: System Manager alone isn't enough. Administrator has every role.
	The scheduled syncs run as Administrator."""
	frappe.only_for(OWNER)


# -- linking ----------------------------------------------------------------------------


def _client_user_id(user: str) -> str:
	return hashlib.sha256(f"{frappe.local.site}|{user}".encode()).hexdigest()[:32]


def plaid_user(user: str) -> str:
	"""The Plaid user Multi-Item Link groups a person's logins under, created once per person.
	/user/create returns the same user for the same client_user_id."""
	uid = frappe.defaults.get_user_default(USER_KEY, user)
	if not uid:
		uid = client().post("/user/create", client_user_id=_client_user_id(user))["user_id"]
		frappe.defaults.set_user_default(USER_KEY, uid, user)
	return uid


@frappe.whitelist(methods=["POST"])
def link_token(connection: str | None = None, phone: str | None = None, consent: int = 0) -> dict:
	"""A Link token: Multi-Item for new logins, or update mode for `connection` (sign in to the bank
	again, or share accounts opened since). With `consent`, update mode asks the person to allow
	payment details and holdings on a login linked before they were asked for.

	Plaid is given the person's email (their ERPNext login), which it uses to find their Plaid
	Passport. No phone number is sent unless `phone` is passed for this one session: a number that
	isn't the one on the Passport would steer Link to the new-user flow."""
	_owner()
	user = frappe.session.user
	number = None
	if phone:
		number = feeds.e164(phone)
		if not number:
			frappe.throw(_("{0} isn't a phone number Plaid accepts: use +1 and ten digits").format(phone))
	body = {"client_name": (_conf("PLAID_CLIENT_NAME") or "ERPNext")[:30], "language": "en", "country_codes": ["US"],
			"user": {"client_user_id": _client_user_id(user), "email_address": frappe.db.get_value("User", user, "email")}}
	if number:
		body["user"]["phone_number"] = number
	if connection:
		doc = frappe.get_doc(DOCTYPE, connection)
		body["access_token"] = doc.get_password("access_token")
		if int(consent or 0):
			products = feeds.products_needed([{"type": r.account_type, "subtype": r.kind} for r in doc.accounts
											  if r.status in (ASSIGNED, BALANCE_ONLY, MONEY)])
			if not products:
				frappe.db.set_value(DOCTYPE, doc.name, "needs_consent", 0, update_modified=False)
				frappe.db.commit()  # the throw below rolls back otherwise
				frappe.throw(_("Nothing at {0} needs your OK: Plaid gives no payment details for this kind of loan, so its payment is estimated from what you pay.").format(doc.institution_name))
			body["additional_consented_products"] = products
			return {"link_token": _consent_token(body, doc)}
		body["update"] = {"account_selection_enabled": True}
	else:
		body.update(products=["transactions"], additional_consented_products=CONSENTED,
					transactions={"days_requested": DAYS_REQUESTED},
					enable_multi_item_link=True, user_id=plaid_user(user))
	return {"link_token": client().post("/link/token/create", **body)["link_token"]}


def _consent_token(body: dict, doc) -> str:
	"""Update mode asking for the products the login can use. A bank that doesn't offer one of them
	(a car lender has no investments) refuses the whole request, so it's asked again without it."""
	while True:
		try:
			return client().post("/link/token/create", **body)["link_token"]
		except PlaidError as e:
			refused = [p for p in body["additional_consented_products"] if e.code == "INVALID_FIELD" and p in e.message]
			if not refused:
				raise
			body["additional_consented_products"] = [p for p in body["additional_consented_products"] if p not in refused]
			if not body["additional_consented_products"]:
				frappe.db.set_value(DOCTYPE, doc.name, "needs_consent", 0, update_modified=False)
				frappe.db.commit()  # the throw below rolls back otherwise
				frappe.throw(_("{0} doesn't offer payment details or holdings through Plaid, so there's nothing to allow. Payments are estimated from what you pay.").format(doc.institution_name))


@frappe.whitelist(methods=["POST"])
def finish(link_token: str | None = None, public_token: str | None = None, connection: str | None = None,
		   events: str | None = None) -> dict:
	"""After Link closes: save every login it added, with its accounts Unassigned, and start a sync.
	Multi-Item Link hands its public tokens to /link/token/get, not to the page. Safe to call twice.
	`events`: what the page saw Link do (JSON), kept for `last_session`."""
	_owner()
	_keep_session(events)
	if connection:  # update mode: same Item, same access token
		doc = frappe.get_doc(DOCTYPE, connection)
		doc.status, doc.error = "Active", None
		refresh_accounts(doc)
		doc.save()
		frappe.db.commit()
		enqueue_sync(doc.name)
		enqueue_details(doc.name)
		return {"connections": [_summary(doc)]}
	found = feeds.link_results(client().post("/link/token/get", link_token=link_token)) if link_token else []
	if public_token and public_token not in {f["public_token"] for f in found}:
		found.append({"public_token": public_token, "institution": {}})
	names = []
	for item in found:
		key = "agent_tools_plaid_public:" + hashlib.sha256(item["public_token"].encode()).hexdigest()
		done = frappe.cache.get_value(key)
		if done:
			names.append(done)
			continue
		try:
			ex = client().post("/item/public_token/exchange", public_token=item["public_token"])
		except PlaidError as e:
			frappe.log_error("Plaid public token exchange", str(e))
			continue
		name = save_item(ex["access_token"], ex["item_id"], item["institution"])
		frappe.db.commit()
		frappe.cache.set_value(key, name, expires_in_sec=6 * 3600)
		names.append(name)
	for name in dict.fromkeys(names):
		enqueue_sync(name, wait_for_history=True)
	return {"connections": [_summary(frappe.get_doc(DOCTYPE, n)) for n in dict.fromkeys(names)]}


SESSION_KEY = "agent_tools_plaid_last_session"


def _keep_session(events: str | None):
	"""Keep the last Link session's events for a week. They hold no secrets: event names, screens,
	bank names and error codes."""
	import json

	try:
		rows = json.loads(events or "[]")[:500]
	except ValueError:
		return
	frappe.cache.set_value(f"{SESSION_KEY}:{frappe.session.user}", {"at": str(now_datetime()), "events": rows},
						   expires_in_sec=7 * 86400)


@frappe.whitelist()
def last_session(user: str | None = None) -> dict | None:
	"""The events of a person's last Link session: did Plaid recognize them (SUBMIT_PHONE,
	VERIFY_PHONE, AUTO_SUBMIT_PHONE), offer saved banks (view SELECT_SAVED_INSTITUTION, match_reason
	SAVED_INSTITUTION), or send them to the bank to sign in (OPEN_OAUTH, SUBMIT_CREDENTIALS)?"""
	_owner()
	return frappe.cache.get_value(f"{SESSION_KEY}:{user or frappe.session.user}")


def _summary(doc) -> dict:
	return {"name": doc.name, "institution_name": doc.institution_name, "unassigned": doc.unassigned,
			"accounts": len(doc.accounts)}


def save_item(access_token: str, item_id: str, institution: dict) -> str:
	name = frappe.db.get_value(DOCTYPE, {"item_id": item_id})
	doc = frappe.get_doc(DOCTYPE, name) if name else frappe.new_doc(DOCTYPE)
	item = client().post("/item/get", access_token=access_token).get("item") or {}
	inst_id = institution.get("institution_id") or item.get("institution_id")
	inst_name = institution.get("name") or item.get("institution_name")
	if not inst_name and inst_id:
		inst_name = client().post("/institutions/get_by_id", institution_id=inst_id,
								  country_codes=["US"])["institution"]["name"]
	doc.update({"item_id": item_id, "institution_id": inst_id, "institution_name": inst_name or "Bank",
				"status": "Active", "error": None, "consent_expires": _dt(item.get("consent_expiration_time"))})
	doc.access_token = access_token
	refresh_accounts(doc, access_token)
	doc.save(ignore_permissions=True)
	return doc.name


def _dt(value: str | None):
	if not value:
		return None
	from frappe.utils import get_datetime

	return get_datetime(value.replace("T", " ").replace("Z", "")[:19])


def refresh_accounts(doc, token: str | None = None):
	got = client().post("/accounts/get", access_token=token or doc.get_password("access_token"))
	merge_accounts(doc, got.get("accounts") or [])


def merge_accounts(doc, accounts: list[dict]):
	"""Add the accounts Plaid lists that the connection doesn't have yet (Unassigned), refresh the
	names of the rest, and mark the ones no longer shared."""
	rows = {r.plaid_account_id: r for r in doc.accounts}
	for a in accounts:
		row = rows.get(a["account_id"]) or doc.append("accounts", {"plaid_account_id": a["account_id"], "status": UNASSIGNED})
		row.account_name, row.official_name, row.mask = a.get("name"), a.get("official_name"), a.get("mask")
		row.kind, row.is_credit, row.account_type = feeds.kind(a), 1 if feeds.is_credit(a) else 0, a.get("type")
		if row.status == NOT_SHARED:
			row.status = None  # shared again: validate recomputes it
	listed = {a["account_id"] for a in accounts}
	for row in doc.accounts:
		if row.plaid_account_id not in listed:
			row.status = NOT_SHARED


# -- assigning --------------------------------------------------------------------------


def validate_connection(doc):
	"""Bank Connection.validate: check each assignment, create its Bank Account, and re-read the
	history when an account starts importing."""
	before = doc.get_doc_before_save()
	old = {r.plaid_account_id: r for r in (before.accounts if before else [])}
	if before and not doc.flags.reset_cursor:
		doc.sync_cursor = frappe.db.get_value(DOCTYPE, doc.name, "sync_cursor")  # the sync owns it; a form holds a stale copy
	if any(not r.plaid_account_id for r in doc.accounts) or len(doc.accounts) < len(old):
		frappe.throw(_("Accounts come from the bank: they can't be added or removed by hand."))
	used = {}
	for row in doc.accounts:
		prev = old.get(row.plaid_account_id)
		if not prev:  # only the sync adds rows; Frappe fills a new row's Company link with the user's default
			row.company = row.ledger = row.bank_account = row.import_from = None
			row.ignore = row.balance_only = row.money = 0
		if prev and prev.bank_account and (prev.company, prev.ledger) != (row.company, row.ledger) and not doc.flags.moving:
			if imported_lines(prev.bank_account):
				frappe.throw(_("{0} already has lines imported into {1}. Use Move Account to move it to another company or ledger.")
							 .format(_label(row), prev.company))
		row.status = feeds.account_status(row)
		if row.status == MONEY:
			from agent_tools.money import api as money

			money.account_for(doc, row)
			if not prev or prev.status != MONEY:
				doc.sync_cursor = ""  # bring its history into Money
			continue
		if row.status != ASSIGNED:
			continue
		check_ledger(doc, row, used)
		if not row.import_from:
			row.import_from = default_start(row)
		row.bank_account = bank_account_for(doc, row)
		if not prev or prev.status != ASSIGNED or str(prev.import_from or "") > str(row.import_from or ""):
			doc.sync_cursor = ""  # import what was held while unassigned, or before the old start date
	doc.unassigned = sum(1 for r in doc.accounts if r.status == UNASSIGNED)
	if any(r.status == BALANCE_ONLY and (r.plaid_account_id not in old or old[r.plaid_account_id].status != BALANCE_ONLY)
		   for r in doc.accounts):
		enqueue_details(doc.name)


def _label(row) -> str:
	return f"{row.account_name or 'Account'} {row.mask or ''}".strip()


def check_ledger(doc, row, used: dict):
	acc = frappe.db.get_value("Account", row.ledger, ["company", "is_group", "account_type"], as_dict=True)
	if not acc or acc.company != row.company:
		frappe.throw(_("{0}: ledger account {1} isn't in {2}").format(_label(row), row.ledger, row.company))
	if acc.is_group or acc.account_type != "Bank":
		frappe.throw(_("{0}: {1} must be a non-group account of type Bank (credit cards too)").format(_label(row), row.ledger))
	if row.ledger in used:
		frappe.throw(_("{0} and {1} can't share ledger account {2}").format(_label(used[row.ledger]), _label(row), row.ledger))
	used[row.ledger] = row
	other = frappe.db.get_value("Bank Connection Account", {"ledger": row.ledger, "status": ASSIGNED,
															"parent": ("!=", doc.name or "")}, "parent")
	if other:
		frappe.throw(_("{0}: {1} is already fed by {2}").format(_label(row), row.ledger, other))


def default_start(row) -> str | None:
	"""The day after the company's frozen date. A company with no frozen date gets the whole history,
	unless the ledger already has entries (migrated books): then a person must pick the start date,
	or the history would arrive twice."""
	frozen = frappe.db.get_value("Company", row.company, "accounts_frozen_till_date")
	if frozen:
		return feeds.default_start(frozen)
	if frappe.db.exists("GL Entry", {"account": row.ledger, "is_cancelled": 0}):
		frappe.throw(_("{0}: {1} already has entries and {2} has no frozen date. Set Import Lines From.")
					 .format(_label(row), row.ledger, row.company))
	return None


def bank_account_for(doc, row) -> str:
	"""The ERPNext Bank Account for the ledger (ERPNext allows one per ledger), created if missing."""
	existing = frappe.db.get_value("Bank Account", {"account": row.ledger}, ["name", "integration_id"], as_dict=True)
	if existing:
		if existing.integration_id != row.plaid_account_id:
			frappe.db.set_value("Bank Account", existing.name, {"integration_id": row.plaid_account_id, "mask": row.mask})
		return existing.name
	bank = doc.institution_name or "Bank"
	if not frappe.db.exists("Bank", bank):
		frappe.get_doc({"doctype": "Bank", "bank_name": bank}).insert(ignore_permissions=True)
	base = _label(row)
	name = base
	if frappe.db.exists("Bank Account", f"{name} - {bank}"):
		name = f"{base} {frappe.get_cached_value('Company', row.company, 'abbr')}"
	return frappe.get_doc({"doctype": "Bank Account", "account_name": name, "bank": bank, "account": row.ledger,
						   "is_company_account": 1, "company": row.company, "is_credit_card": row.is_credit,
						   "integration_id": row.plaid_account_id, "mask": row.mask}).insert(ignore_permissions=True).name


def imported_lines(bank_account: str) -> int:
	return frappe.db.count("Bank Transaction", {"bank_account": bank_account, "docstatus": 1})


@frappe.whitelist(methods=["POST"])
def create_ledgers(connection: str) -> list[str]:
	"""A ledger account for every account that has a company but no ledger: under the company's
	Bank group, or a Credit Cards group in its liabilities for a card."""
	_owner()
	doc = frappe.get_doc(DOCTYPE, connection)
	made = []
	for row in doc.accounts:
		if row.company and not row.ledger and row.status != NOT_SHARED and not row.ignore:
			row.ledger = new_ledger(row)
			made.append(row.ledger)
	if made:
		doc.save()
	return made


def new_ledger(row) -> str:
	parent = _card_group(row.company) if row.is_credit else _bank_group(row.company)
	name = feeds.ledger_name({"name": row.account_name, "official_name": None, "mask": row.mask})
	existing = frappe.db.get_value("Account", {"company": row.company, "account_name": name, "is_group": 0})
	if existing:
		return existing
	return frappe.get_doc({"doctype": "Account", "account_name": name, "company": row.company, "parent_account": parent,
						   "account_type": "Bank", "is_group": 0}).insert(ignore_permissions=True).name


def _bank_group(company: str) -> str:
	found = frappe.get_all("Account", {"company": company, "account_type": "Bank", "is_group": 1}, pluck="name",
						   order_by="lft", limit=1)
	if found:
		return found[0]
	return _group(company, "Bank Accounts", "Asset")


def _card_group(company: str) -> str:
	found = frappe.get_all("Account", {"company": company, "account_name": "Credit Cards", "is_group": 1}, pluck="name", limit=1)
	return found[0] if found else _group(company, "Credit Cards", "Liability")


def _group(company: str, name: str, root_type: str) -> str:
	current = frappe.get_all("Account", {"company": company, "root_type": root_type, "is_group": 1,
										 "account_name": ("like", "Current %")}, pluck="name", limit=1)
	parent = current[0] if current else frappe.get_all("Account", {"company": company, "root_type": root_type, "is_group": 1},
													   pluck="name", order_by="lft", limit=1)[0]
	return frappe.get_doc({"doctype": "Account", "account_name": name, "company": company, "parent_account": parent,
						   "is_group": 1, "root_type": root_type}).insert(ignore_permissions=True).name


@frappe.whitelist(methods=["POST"])
def move_account(connection: str, row: str, company: str | None = None, ledger: str | None = None, money: int = 0) -> dict:
	"""Move an account's lines to another company or ledger (or back to Unassigned, with neither).

	Refused while any of its lines is reconciled or has an open proposal: those are part of the
	books. To another ledger in the same company (one with no bank account yet), the account's bank
	account is re-pointed and its lines stay. Otherwise each line is cancelled where it is, and the
	next sync imports it again under the new assignment."""
	_owner()
	doc = frappe.get_doc(DOCTYPE, connection)
	target = next((r for r in doc.accounts if r.name == row), None) or frappe.throw(_("No such account on {0}").format(connection))
	lines = []
	if target.bank_account:
		lines = frappe.get_all("Bank Transaction", {"bank_account": target.bank_account, "docstatus": 1},
							   ["name", "status", "allocated_amount"])
	held = [l.name for l in lines if l.status != "Unreconciled" or flt(l.allocated_amount)]
	if lines:
		from agent_tools.bank_queue import pending_for

		held += list(pending_for([l.name for l in lines]))
	if held:
		frappe.throw(_("{0} can't move: {1} of its lines are reconciled or have an open proposal, for example {2}. Undo those first.")
					 .format(_label(target), len(set(held)), held[0]))
	old = target.company
	if int(money or 0):
		# To personal Money: its book lines are cancelled and deleted in the background (none stays in the
		# business company), and the sync brings them into Money.
		names = [l.name for l in lines]
		if names:
			frappe.enqueue("agent_tools.plaid.cancel_lines", queue="long", timeout=3600, names=names, enqueue_after_commit=True)
		target.money, target.balance_only = 1, 0
		target.company, target.ledger, target.bank_account, target.import_from = None, None, None, None
		doc.flags.moving = doc.flags.reset_cursor = True
		doc.sync_cursor = ""
		doc.save()
		doc.add_comment("Info", _("Moved {0} from {1} to personal Money: {2} lines to remove from there.").format(_label(target), old, len(names)))
		frappe.db.commit()
		enqueue_sync(doc.name)
		return {"cancelled": len(names), "money": 1}
	if (target.bank_account and company and company == target.company and ledger and ledger != target.ledger
			and not frappe.db.exists("Bank Account", {"account": ledger})):
		# Same company, a ledger with no bank account yet: re-point the bank account, keeping its lines.
		target.ledger = ledger
		check_ledger(doc, target, {})
		frappe.db.set_value("Bank Account", target.bank_account, "account", ledger)
		doc.flags.moving = True
		doc.save()
		doc.add_comment("Info", _("Moved {0} to ledger account {1}, keeping its {2} lines.").format(_label(target), ledger, len(lines)))
		frappe.db.commit()
		return {"cancelled": 0, "kept": len(lines)}
	for l in lines:
		frappe.get_doc("Bank Transaction", l.name).cancel()
	target.company, target.ledger, target.bank_account, target.import_from = company, ledger, None, None
	doc.flags.moving = doc.flags.reset_cursor = True
	doc.sync_cursor = ""
	doc.save()
	doc.add_comment("Info", _("Moved {0} from {1} to {2}: {3} lines cancelled there, to be imported again.")
					.format(_label(target), old or _("unassigned"), company or _("unassigned"), len(lines)))
	frappe.db.commit()
	enqueue_sync(doc.name)
	return {"cancelled": len(lines)}


# -- syncing ----------------------------------------------------------------------------


def scheduled():
	"""Hourly while the site is awake: sync every working connection."""
	if not configured():
		return
	for name in frappe.get_all(DOCTYPE, {"status": ("in", ("Active", "Error"))}, pluck="name"):
		enqueue_sync(name)


@frappe.whitelist(methods=["POST"])
def sync_now(connection: str | None = None) -> dict:
	_owner()
	names = [connection] if connection else frappe.get_all(DOCTYPE, {"status": ("!=", "Removed")}, pluck="name")
	for name in names:
		enqueue_sync(name)
	return {"queued": names}


def enqueue_sync(name: str, wait_for_history: bool = False):
	frappe.enqueue("agent_tools.plaid.sync_connection", queue="long", timeout=1800, job_id=f"agent_tools_plaid_sync::{name}",
				   deduplicate=True, enqueue_after_commit=True, name=name, wait_for_history=wait_for_history)


def sync_connection(name: str, wait_for_history: bool = False) -> dict:
	"""Read the connection's new lines from Plaid and import those of assigned accounts.

	Lines are committed page by page and the cursor only once the last page is read, so an
	interrupted sync rereads pages it already imported, which adds nothing. The cursor is saved only
	if nobody cleared it meanwhile (assigning an account does): then the sync runs again."""
	frappe.set_user("Administrator")
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.status in ("Needs Login", "Removed"):
		return {"skipped": doc.status}
	token = doc.get_password("access_token")
	start = doc.sync_cursor or ""
	if not start:  # a full read lists every line still pending: forget the old ones
		from agent_tools.money import api as money

		money.clear_pending(name)
	stats: Counter = Counter()
	for _attempt in range(3):
		stats.clear()
		try:
			cursor, update_status = _read(doc, token, start, stats, wait_for_history)
			break
		except PlaidError as e:
			if e.code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
				continue
			_failed(doc, e)
			return {"error": str(e)}
	else:
		return {"error": "Plaid kept changing during the sync; the next one starts over"}
	frappe.db.sql(f"UPDATE `tab{DOCTYPE}` SET sync_cursor = %s WHERE name = %s AND IFNULL(sync_cursor, '') = %s",
						  (cursor, name, start))
	frappe.db.set_value(DOCTYPE, name, {"status": "Active", "error": None, "last_synced": now_datetime(),
										"history": (update_status or "").replace("_", " ").title()}, update_modified=False)
	frappe.db.commit()
	if not frappe.db.get_value(DOCTYPE, {"name": name, "sync_cursor": cursor}):
		enqueue_sync(name)  # an account was assigned meanwhile: read the history again
	if stats.get("imported") and frappe.db.exists("Money Account", {"connection": name}):
		try:
			from agent_tools.money import api as money

			money.after_sync()
		except Exception:  # noqa: BLE001 - pairing is a suggestion; the lines are in
			frappe.log_error("Money: pairing transfers")
	last = frappe.db.get_value(DOCTYPE, name, "details_refreshed")
	if not last or (now_datetime() - last).total_seconds() > 12 * 3600:
		try:
			refresh_details(name)
		except Exception:  # noqa: BLE001 - the lines are in; balances can wait for the daily refresh
			frappe.log_error("Plaid balance refresh")
	return dict(stats)


def _read(doc, token: str, cursor: str, stats: Counter, wait_for_history: bool) -> tuple[str, str]:
	rows = {r.plaid_account_id: r.as_dict() for r in doc.accounts}
	waited = 0
	while True:
		page = client().post("/transactions/sync", access_token=token, cursor=cursor, count=500)
		status = page.get("transactions_update_status") or ""
		if wait_for_history and status == "NOT_READY" and not cursor and waited < 180:
			time.sleep(15)  # just linked: Plaid is still pulling the first lines
			waited += 15
			continue
		if any(a["account_id"] not in rows for a in page.get("accounts") or []):
			fresh = frappe.get_doc(DOCTYPE, doc.name)  # a new card at the bank: list it, Unassigned
			merge_accounts(fresh, page["accounts"])
			fresh.flags.ignore_permissions = True
			fresh.save()
			rows = {r.plaid_account_id: r.as_dict() for r in fresh.accounts}
		for t in page.get("added") or []:
			stats[added(t, rows.get(t["account_id"]))] += 1
		for t in page.get("modified") or []:
			stats[modified(t, rows.get(t["account_id"]))] += 1
		for t in page.get("removed") or []:
			stats[removed(t)] += 1
		frappe.db.commit()
		cursor = page["next_cursor"]
		if not page.get("has_more"):
			return cursor, status


def _failed(doc, e: PlaidError):
	status = "Needs Login" if e.code in feeds.LOGIN_ERRORS else "Error"
	frappe.db.set_value(DOCTYPE, doc.name, {"status": status, "error": str(e)[:1000]}, update_modified=False)
	frappe.db.commit()


def _existing(transaction_id: str):
	return frappe.db.get_value("Bank Transaction", {"transaction_id": transaction_id, "docstatus": 1},
							   ["name", "date", "deposit", "withdrawal", "bank_account", "status", "allocated_amount"], as_dict=True)


def added(t: dict, row: dict | None) -> str:
	action, _why = feeds.route(t, row)
	if action == feeds.PENDING:
		from agent_tools.money import api as money

		return money.add_pending(t, row)
	if action != IMPORT:
		return action
	if row.get("status") == MONEY:
		from agent_tools.money import api as money

		return money.add(t, row)
	if _existing(t["transaction_id"]):
		return "already imported"
	_insert(t, row["bank_account"])
	return "imported"


def _insert(t: dict, bank_account: str):
	meta = frappe.get_meta("Bank Transaction")
	line = {k: v for k, v in feeds.bank_line(t, bank_account).items() if k == "doctype" or meta.has_field(k) or k == "docstatus"}
	frappe.get_doc(line).insert(ignore_permissions=True)


def _movable(line) -> bool:
	"""A line nobody has acted on: unreconciled, nothing allocated, no open proposal."""
	if line.status != "Unreconciled" or flt(line.allocated_amount):
		return False
	from agent_tools.bank_queue import pending_for

	return line.name not in pending_for([line.name])


def modified(t: dict, row: dict | None) -> str:
	from agent_tools.money import api as money

	done = money.modify(t)
	if done:
		return done
	if row and row.get("status") == MONEY:
		return added(t, row)
	old = _existing(t["transaction_id"])
	if not old:
		return added(t, row)
	if not feeds.changed(old, t):
		return "unchanged"
	if _movable(old):
		frappe.get_doc("Bank Transaction", old.name).cancel()
		_insert(t, old.bank_account)
		return "replaced"
	_flag(old.name, _("The bank changed this line after it was worked on: now {0}, {1}.").format(t["date"], t["amount"]))
	return "flagged"


def removed(t: dict) -> str:
	from agent_tools.money import api as money

	done = money.remove(t)
	if done:
		return done
	old = _existing(t["transaction_id"])
	if not old:
		return "not imported"
	if _movable(old):
		frappe.get_doc("Bank Transaction", old.name).cancel()
		return "cancelled"
	_flag(old.name, _("The bank removed this line after it was worked on. Check it against the statement."))
	return "flagged"


def _flag(name: str, text: str):
	frappe.get_doc("Bank Transaction", name).add_comment("Comment", text)


def remove_item(doc):
	"""Bank Connection.on_trash: tell Plaid to stop. (On Plaid's trial this doesn't free a slot.)"""
	try:
		client().post("/item/remove", access_token=doc.get_password("access_token"))
	except Exception as e:  # noqa: BLE001 - deleting the record must not depend on Plaid
		frappe.log_error("Plaid item remove", str(e))


# -- suggesting ledgers -----------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def suggest_ledgers(connection: str, since: str = "2025-01-01") -> list[dict]:
	"""For each account of a connection: its activity and balance at the bank, and the ledger accounts
	(type Bank, any company) whose entries match its lines, by amount within four days. Reads only:
	the sync cursor is left alone and nothing is imported. Helps assign accounts whose names or last
	four digits differ between the bank and the books."""
	_owner()
	doc = frappe.get_doc(DOCTYPE, connection)
	token = doc.get_password("access_token")
	lines: dict[str, list[dict]] = {}
	cursor = ""
	while True:
		page = client().post("/transactions/sync", access_token=token, cursor=cursor, count=500)
		for t in page.get("added") or []:
			if not t.get("pending") and str(t["date"]) >= since:
				lines.setdefault(t["account_id"], []).append(t)
		cursor = page["next_cursor"]
		if not page.get("has_more"):
			break
	balances = {a["account_id"]: a.get("balances") or {} for a in
				client().post("/accounts/get", access_token=token).get("accounts") or []}
	ledgers = {}
	for acc in frappe.get_all("Account", {"account_type": "Bank", "is_group": 0}, ["name", "company"]):
		rows = frappe.get_all("GL Entry", {"account": acc.name, "is_cancelled": 0, "posting_date": (">=", since)},
							  ["posting_date", "debit", "credit"], limit_page_length=0)
		by_amount: dict[float, list] = {}
		for r in rows:
			by_amount.setdefault(round(flt(r.debit) - flt(r.credit), 2), []).append(r.posting_date)
		ledgers[acc.name] = (acc.company, by_amount, len(rows))
	out = []
	for row in doc.accounts:
		mine = lines.get(row.plaid_account_id, [])
		scores = []
		for name, (company, by_amount, n) in ledgers.items():
			hit = sum(1 for t in mine if any(abs((d - frappe.utils.getdate(t["date"])).days) <= 4
											 for d in by_amount.get(round(-float(t["amount"]), 2), [])))
			if hit:
				scores.append({"ledger": name, "company": company, "matched": hit, "ledger_entries": n})
		scores.sort(key=lambda s: -s["matched"])
		bal = balances.get(row.plaid_account_id, {})
		out.append({"row": row.name, "account": _label(row), "kind": row.kind, "lines": len(mine),
					"first": min((str(t["date"]) for t in mine), default=None), "last": max((str(t["date"]) for t in mine), default=None),
					"balance": bal.get("current"), "candidates": scores[:3]})
	return out


# -- balances, payment details and holdings -----------------------------------------------


@frappe.whitelist(methods=["POST"])
def refresh_balances(connection: str | None = None) -> dict:
	_owner()
	names = [connection] if connection else frappe.get_all(DOCTYPE, {"status": ("!=", "Removed")}, pluck="name")
	for name in names:
		enqueue_details(name)
	return {"queued": names}


def enqueue_details(name: str):
	frappe.enqueue("agent_tools.plaid.refresh_details", queue="long", timeout=900, job_id=f"agent_tools_plaid_details::{name}",
				   deduplicate=True, enqueue_after_commit=True, name=name)


def _explain(e: PlaidError) -> str:
	if e.code == "ADDITIONAL_CONSENT_REQUIRED":
		return _("Plaid needs your OK first: click Allow loans and investments.")
	return str(e)


def refresh_details(name: str) -> dict:
	"""Every account's balance; payment details (minimum payment, due date, rate) for the cards and
	loans being tracked; and holdings for the investment accounts being tracked. Balances come with
	the transactions data, at no extra cost. Payment details and holdings are Plaid's Liabilities and
	Investments products: billed per login once first read, so only tracked accounts are asked for."""
	frappe.set_user("Administrator")
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.status in ("Needs Login", "Removed"):
		return {"skipped": doc.status}
	token = doc.get_password("access_token")
	try:
		accounts = {a["account_id"]: a for a in client().post("/accounts/get", access_token=token).get("accounts") or []}
	except PlaidError as e:
		_failed(doc, e)
		return {"error": str(e)}
	now = now_datetime()
	values, problems, consent = {}, [], False
	for r in doc.accounts:
		a = accounts.get(r.plaid_account_id)
		if a:
			b = a.get("balances") or {}
			values[r.name] = {"balance": b.get("current"), "available": b.get("available"), "credit_limit": b.get("limit"),
							  "balance_as_of": now, "account_type": a.get("type")}
	tracked = [r for r in doc.accounts if r.status in (ASSIGNED, BALANCE_ONLY, MONEY) and r.plaid_account_id in accounts]
	debts = [r for r in tracked if accounts[r.plaid_account_id].get("type") in feeds.DEBT_TYPES]
	# Only cards, student loans and mortgages have payment details at Plaid; any other loan is estimated.
	covered = [r for r in debts if feeds.has_payment_details(accounts[r.plaid_account_id].get("type"),
															  accounts[r.plaid_account_id].get("subtype"))]
	details = {}
	if covered:
		try:
			details = feeds.liabilities_by_account(client().post(
				"/liabilities/get", access_token=token, options={"account_ids": [r.plaid_account_id for r in covered]}))
		except PlaidError as e:
			problems.append(_("Payment details: {0}").format(_explain(e)))
			consent = consent or e.code == "ADDITIONAL_CONSENT_REQUIRED"
	for r in debts:
		found = details.get(r.plaid_account_id)
		if not found and accounts[r.plaid_account_id].get("type") == "loan":
			found = _estimate(token, r.plaid_account_id)
		if found:
			values[r.name].update(found)
	investing = [r for r in tracked if accounts[r.plaid_account_id].get("type") in feeds.INVESTMENT_TYPES]
	held = None
	if investing:
		try:
			held = feeds.holdings(client().post("/investments/holdings/get", access_token=token,
												options={"account_ids": [r.plaid_account_id for r in investing]}))
		except PlaidError as e:
			problems.append(_("Holdings: {0}").format(_explain(e)))
			consent = consent or e.code == "ADDITIONAL_CONSENT_REQUIRED"
	numbers = ("balance", "available", "credit_limit", "minimum_payment", "last_payment", "interest_rate")
	for row, v in values.items():  # currency columns can't hold null: an unknown amount is stored as 0
		frappe.db.set_value("Bank Connection Account", row, {k: (flt(x) if k in numbers else x) for k, x in v.items()},
							update_modified=False)
	if held is not None:
		rows = {r.plaid_account_id: r for r in investing}
		frappe.db.delete("Bank Holding", {"connection": name})
		for h in held:
			r = rows.get(h["plaid_account_id"])
			if r:
				row = frappe.get_doc({"doctype": "Bank Holding", "connection": name, "company": None if r.status == MONEY else r.company,
									  "account": f"{doc.institution_name} {_label(r)}", **h})
				row.dont_update_if_missing = ["company"]  # personal: no company, not the user's default one
				row.insert(ignore_permissions=True)
	frappe.db.set_value(DOCTYPE, name, {"details_refreshed": now, "details_error": "\n".join(problems) or None,
										"needs_consent": int(consent)}, update_modified=False)
	frappe.db.commit()
	return {"accounts": len(values), "payment_details": len(details), "holdings": len(held or []), "problems": problems}


@frappe.whitelist(methods=["POST"])
def investment_activity(connection: str, start_date: str, end_date: str, fetch: int = 0) -> dict:
	"""The trades and cash movements in a login's investment accounts between two dates (at most two
	years back), straight from Plaid: what was sold, how many, at what price. Read only, nothing kept.
	`total` is what Plaid says it has; `accounts`, the investment accounts it answered for. `fetch`:
	ask Plaid to fetch the history in the background, once, for a login linked before investments
	were allowed (it answers empty until then)."""
	_owner()
	doc = frappe.get_doc(DOCTYPE, connection)
	out, offset, resp = [], 0, {}
	while True:
		resp = client().post("/investments/transactions/get", access_token=doc.get_password("access_token"),
							 start_date=start_date, end_date=end_date,
							 options={"count": 500, "offset": offset, **({"async_update": True} if int(fetch or 0) else {})})
		out += feeds.investment_trades(resp)
		offset += len(resp.get("investment_transactions") or [])
		if not resp.get("investment_transactions") or offset >= (resp.get("total_investment_transactions") or 0):
			break
	names = {r.plaid_account_id: _label(r) for r in doc.accounts}
	for r in out:
		r["account"] = names.get(r.pop("plaid_account_id"), "")
	return {"trades": sorted(out, key=lambda r: (r["date"] or "", r["type"] or "")),
			"total": resp.get("total_investment_transactions"),
			"accounts": [names.get(a.get("account_id"), a.get("name")) for a in resp.get("accounts") or []
						 if a.get("type") in feeds.INVESTMENT_TYPES]}


def _estimate(token: str, account_id: str) -> dict | None:
	"""A loan Plaid gives no payment details for: estimated from the payments into it."""
	from datetime import timedelta

	today = now_datetime().date()
	try:
		got = client().post("/transactions/get", access_token=token, start_date=str(today - timedelta(days=120)),
							end_date=str(today), options={"account_ids": [account_id], "count": 100})
	except PlaidError:
		return None
	return feeds.estimate_payment(got.get("transactions") or [])


def scheduled_details():
	"""Daily: balances, payment details and holdings, for connections the hourly sync didn't refresh."""
	if configured():
		for name in frappe.get_all(DOCTYPE, {"status": ("in", ("Active", "Error"))}, pluck="name"):
			enqueue_details(name)


def cancel_lines(names: list[str]):
	"""Take the lines of an account moved to personal Money out of the business company: cancel each
	Bank Transaction, then delete it for good (no Deleted Document copy), so no personal line stays
	where the accountant and the agent read. Nobody has worked on them (move_account checked); a closed
	proposal that still names one keeps its own summary. Commits as it goes."""
	for i, name in enumerate(names, 1):
		if not frappe.db.exists("Bank Transaction", name):
			continue
		doc = frappe.get_doc("Bank Transaction", name)
		if doc.docstatus == 1:
			doc.flags.ignore_permissions = True
			doc.cancel()
		frappe.delete_doc("Bank Transaction", name, ignore_permissions=True, force=True, delete_permanently=True)
		if i % 50 == 0:
			frappe.db.commit()
	frappe.db.commit()
