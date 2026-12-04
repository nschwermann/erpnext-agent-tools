"""Bank feeds: what happens to each line a bank connection delivers. Pure, no frappe, so the rules
are tested without a bench (tests/test_feeds.py). `plaid.py` does the talking and the writing.

A bank login (a Plaid Item) belongs to the site and can hold accounts of different companies: a
business card and a personal card under one bank login. Each account is mapped on its own to
one company and one ledger account. The mapping, not the login, decides where a line goes:

- an account nobody has assigned yet holds its lines: nothing is imported, and nothing defaults to
  a company. Assigning it later re-reads the connection's history, so nothing held is lost;
- an ignored account, or one no longer shared with us, imports nothing;
- pending lines wait: Plaid replaces them with the posted line (a new id) once they settle. A
  personal (Money) account's pending lines are kept aside as PENDING, to show and never count;
- lines dated before the account's start date, or inside the company's frozen period, are skipped.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

IMPORT, HOLD, SKIP = "import", "hold", "skip"
PENDING = "pending"  # a personal line the bank hasn't settled: shown in Money, counted nowhere

UNASSIGNED, ASSIGNED, IGNORED, NOT_SHARED = "Unassigned", "Assigned", "Ignored", "Not Shared"
BALANCE_ONLY = "Balance Only"
MONEY = "Money"  # personal: imported into Money (money.py), not the books

# Item errors that need the owner to sign in to the bank again (update mode), rather than a retry.
LOGIN_ERRORS = {"ITEM_LOGIN_REQUIRED", "PENDING_EXPIRATION", "PENDING_DISCONNECT", "ACCESS_NOT_GRANTED",
                "INSUFFICIENT_CREDENTIALS", "USER_SETUP_REQUIRED", "MFA_NOT_SUPPORTED", "NO_ACCOUNTS",
                "INVALID_CREDENTIALS", "INVALID_MFA", "ITEM_LOCKED", "USER_PERMISSION_REVOKED"}


def account_status(row: dict) -> str:
	"""An account row's status, from its fields. `Not Shared` is set by the sync, never by a person.
	`Balance Only`: a loan or investment account counted in net worth by its balance, with no bank lines."""
	if row.get("status") == NOT_SHARED:
		return NOT_SHARED
	if row.get("ignore"):
		return IGNORED
	if row.get("money"):
		return MONEY
	if row.get("balance_only") and row.get("company"):
		return BALANCE_ONLY
	if row.get("company") and row.get("ledger"):
		return ASSIGNED
	return UNASSIGNED


def route(txn: dict, account: dict | None) -> tuple[str, str]:
	"""(IMPORT | HOLD | SKIP | PENDING, why) for one Plaid transaction and its account row (None: an
	account the connection has never listed)."""
	if account is None:
		return HOLD, "account not assigned yet"
	status = account_status(account)
	if status in (IGNORED, NOT_SHARED, BALANCE_ONLY):
		return SKIP, f"account is {status.lower()}"
	if status == MONEY:
		if account.get("account_type") in ("loan", "investment", "brokerage"):
			return SKIP, "tracked by balance"
		if txn.get("pending"):
			return PENDING, "pending"
		start = account.get("import_from")
		if start and str(txn["date"]) < str(start):
			return SKIP, f"before {start}"
		return IMPORT, ""
	if status != ASSIGNED or not account.get("bank_account"):
		return HOLD, "account not assigned yet"
	if txn.get("pending"):
		return SKIP, "pending"
	start = account.get("import_from")
	if start and str(txn["date"]) < str(start):
		return SKIP, f"before {start}"
	return IMPORT, ""


_TAG = re.compile(r"</?[A-Za-z!?][^<>]*>")  # what browsers parse as a tag or comment


def plain_text(value):
	"""Text from the bank with any HTML taken out: tags removed, then any `<` or `>` left dropped.
	Everything else is kept as the bank sent it (bank rules match descriptions by regex).

	Bank lines are inserted already submitted, which skips Frappe's XSS filter, so this is the filter."""
	if not isinstance(value, str):
		return value
	return _TAG.sub("", value).replace("<", "").replace(">", "")


def bank_line(txn: dict, bank_account: str) -> dict:
	"""The Bank Transaction for a posted Plaid transaction.

	Plaid's amount is positive for money leaving the account (a purchase on a card, a debit from
	checking) and negative for money coming in (a refund, a card payment, a deposit). Every text field
	the bank supplies goes through `plain_text`."""
	amount = round(float(txn["amount"]), 2)
	side = "withdrawal" if amount > 0 else "deposit"
	party = txn.get("merchant_name") or next((c.get("name") for c in txn.get("counterparties") or [] if c.get("name")), None)
	line = {"doctype": "Bank Transaction", "docstatus": 1, "date": str(txn["date"]), "bank_account": bank_account,
			side: abs(amount), "description": plain_text(txn.get("name") or txn.get("original_description") or "")[:1000],
			"transaction_id": txn["transaction_id"], "reference_number": plain_text(txn.get("check_number")) or None,
			"bank_party_name": plain_text(party), "transaction_type": plain_text(txn.get("payment_channel")) or None}
	return {k: v for k, v in line.items() if v not in (None, "")}


def changed(old: dict, txn: dict) -> bool:
	"""Whether a modified Plaid transaction differs from the Bank Transaction already imported."""
	new = bank_line(txn, old.get("bank_account") or "")
	return (str(old.get("date")) != new["date"] or round(float(old.get("deposit") or 0), 2) != new.get("deposit", 0)
			or round(float(old.get("withdrawal") or 0), 2) != new.get("withdrawal", 0))


def link_results(resp: dict) -> list[dict]:
	"""Every Item a Link session added, from /link/token/get: [{public_token, institution}].

	Multi-Item Link hands its public tokens over here (and in webhooks), not to the page's onSuccess."""
	found, seen = [], set()
	for session in resp.get("link_sessions") or []:
		results = session.get("results") or {}
		for item in results.get("item_add_results") or []:
			token = item.get("public_token")
			if token and token not in seen:
				seen.add(token)
				found.append({"public_token": token, "institution": item.get("institution") or {}})
		success = session.get("on_success") or {}
		token = success.get("public_token")
		if token and token not in seen:
			seen.add(token)
			found.append({"public_token": token, "institution": (success.get("metadata") or {}).get("institution") or {}})
	return found


def e164(phone: str | None) -> str | None:
	"""A US phone number as Plaid wants it (+14155550123), or None when it isn't one."""
	if not phone:
		return None
	digits = re.sub(r"\D", "", phone)
	if phone.strip().startswith("+") and 8 <= len(digits) <= 15:
		return "+" + digits
	if len(digits) == 10:
		return "+1" + digits
	if len(digits) == 11 and digits.startswith("1"):
		return "+" + digits
	return None


def default_start(frozen_till: date | str | None) -> str | None:
	"""Where an account's lines start when nobody chose: the day after the company's books are frozen
	(a business locked through 2025 starts at 2026-01-01), else the whole history Plaid has."""
	if not frozen_till:
		return None
	d = frozen_till if isinstance(frozen_till, date) else date.fromisoformat(str(frozen_till)[:10])
	return (d + timedelta(days=1)).isoformat()


def is_credit(account: dict) -> bool:
	return account.get("type") == "credit"


def kind(account: dict) -> str:
	""""credit card", "checking", ... as the bank describes the account."""
	return account.get("subtype") or account.get("type") or ""


def ledger_name(account: dict) -> str:
	"""A name for a new ledger account: the bank's name for it and its last four digits."""
	name = (account.get("official_name") or account.get("name") or "Account").strip()
	mask = account.get("mask")
	return f"{name} {mask}" if mask and mask not in name else name


# -- balances, loans and holdings ---------------------------------------------------------

DEBT_TYPES = {"credit", "loan"}
INVESTMENT_TYPES = {"investment", "brokerage"}


# Plaid Liabilities covers only these: cards, student loans and mortgages. A car loan or any other
# loan gets no payment details there; its payment is estimated from the payments into it.
LIABILITY_SUBTYPES = {"credit": None, "loan": {"student", "mortgage"}}


def has_payment_details(account_type: str | None, subtype: str | None) -> bool:
	"""Whether Plaid Liabilities can give this account's payment, due date and rate."""
	if account_type not in LIABILITY_SUBTYPES:
		return False
	subtypes = LIABILITY_SUBTYPES[account_type]
	return subtypes is None or (subtype or "") in subtypes


def products_needed(accounts: list[dict]) -> list[str]:
	"""The extra Plaid products a login's tracked accounts can use: `liabilities` for a card, student
	loan or mortgage, `investments` for an investment account. Each account: {type, subtype}."""
	need = []
	if any(has_payment_details(a.get("type"), a.get("subtype")) for a in accounts):
		need.append("liabilities")
	if any(a.get("type") in INVESTMENT_TYPES for a in accounts):
		need.append("investments")
	return need


def category(account: dict) -> str:
	"""Cash, Credit Card, Loan or Investment, from Plaid's account type."""
	return {"credit": "Credit Card", "loan": "Loan", "investment": "Investment", "brokerage": "Investment"}.get(
		account.get("type") or "", "Cash")


def signed_balance(kind_type: str, current) -> float | None:
	"""Net worth sign: what is owed (cards, loans) counts against it."""
	if current is None:
		return None
	return -abs(float(current)) if kind_type in DEBT_TYPES else float(current)


def liability_summary(entry: dict) -> dict:
	"""The fields a budget needs from one /liabilities/get entry, whatever its kind (credit, mortgage,
	student, loan): the payment due, when, the last payment, and the interest rate."""
	def first(*keys):
		return next((entry[k] for k in keys if entry.get(k) not in (None, "")), None)

	rate = entry.get("interest_rate")
	rate = rate.get("percentage") if isinstance(rate, dict) else first("interest_rate_percentage", "interest_rate")
	if rate is None and entry.get("aprs"):
		purchase = next((a for a in entry["aprs"] if a.get("apr_type") == "purchase_apr"), entry["aprs"][0])
		rate = purchase.get("apr_percentage")
	return {"minimum_payment": first("minimum_payment_amount", "next_monthly_payment", "minimum_payment", "next_payment_amount"),
			"next_payment_due": first("next_payment_due_date"),
			"last_payment": first("last_payment_amount"), "last_payment_date": first("last_payment_date"),
			"interest_rate": rate, "payment_source": "Plaid"}


def liabilities_by_account(resp: dict) -> dict[str, dict]:
	out = {}
	for entries in (resp.get("liabilities") or {}).values():
		for e in entries or []:
			if e and e.get("account_id"):
				out[e["account_id"]] = liability_summary(e)
	return out


def estimate_payment(txns: list[dict]) -> dict | None:
	"""For a loan Plaid has no payment details for: the latest payment into it, and the same day next
	month as the next due date. Payments into a loan are negative amounts in Plaid's sign."""
	paid = sorted((t for t in txns if float(t["amount"]) < 0 and not t.get("pending")), key=lambda t: str(t["date"]))
	if not paid:
		return None
	last = paid[-1]
	d = date.fromisoformat(str(last["date"])[:10])
	y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
	import calendar

	due = date(y, m, min(d.day, calendar.monthrange(y, m)[1]))
	return {"minimum_payment": abs(float(last["amount"])), "next_payment_due": due.isoformat(),
			"last_payment": abs(float(last["amount"])), "last_payment_date": d.isoformat(),
			"interest_rate": None, "payment_source": "Estimated from payments"}


def loan_payment(plaid_payment, last_payment, observed: dict | None = None,
				 source: str | None = None) -> tuple[float | None, str | None, str | None]:
	"""(amount, where it came from, a note) for a loan's monthly payment: what actually leaves the
	account each month.

	Plaid's figure for a mortgage (`next_monthly_payment`) is often principal and interest only;
	the bank takes escrow (taxes, insurance) on top. So the payment the person was seen making each
	month (`observed`: {amount, account}) wins when it is larger; else Plaid's last payment when it is
	larger than the next one; else Plaid's figure as it came."""
	plaid = float(plaid_payment or 0)
	last = float(last_payment or 0)
	if observed and float(observed.get("amount") or 0) > plaid + 0.005:
		note = f"Plaid says {plaid:,.2f}, likely before escrow" if plaid else None
		where = f" from {observed['account']}" if observed.get("account") else ""
		return round(float(observed["amount"]), 2), f"Your monthly payments{where}", note
	if last > plaid + 0.005:
		return round(last, 2), "Plaid's last payment", (f"Plaid's next payment says {plaid:,.2f}" if plaid else None)
	return (plaid or None), source, None


def holdings(resp: dict) -> list[dict]:
	"""Rows for each position from /investments/holdings/get: security, quantity, value, cost basis."""
	securities = {s["security_id"]: s for s in resp.get("securities") or []}
	out = []
	for h in resp.get("holdings") or []:
		s = securities.get(h.get("security_id"), {})
		value, cost = h.get("institution_value"), h.get("cost_basis")
		out.append({"plaid_account_id": h["account_id"], "security": s.get("name") or s.get("ticker_symbol") or "Unknown",
					"ticker": s.get("ticker_symbol"), "security_type": s.get("type"), "quantity": h.get("quantity"),
					"price": h.get("institution_price"), "value": value, "cost_basis": cost,
					"gain": round(value - cost, 2) if value is not None and cost is not None else None,
					"as_of": h.get("institution_price_as_of")})
	return out


def investment_trades(resp: dict) -> list[dict]:
	"""Each trade or cash movement from /investments/transactions/get, oldest first: date, type (buy,
	sell, cash, fee...), security, quantity, price and amount. Plaid's amount is positive for money
	out of the account, so a sale's proceeds come back positive here. No cost basis: Plaid doesn't
	give the lots a sale came from, so the gain is the broker's 1099-B."""
	securities = {s["security_id"]: s for s in resp.get("securities") or []}
	out = []
	for t in resp.get("investment_transactions") or []:
		s = securities.get(t.get("security_id"), {})
		out.append({"plaid_account_id": t.get("account_id"), "date": t.get("date"), "type": t.get("type"),
					"subtype": t.get("subtype"), "name": t.get("name"), "security": s.get("name"), "ticker": s.get("ticker_symbol"),
					"quantity": t.get("quantity"), "price": t.get("price"), "fees": t.get("fees"),
					"amount": round(-float(t.get("amount") or 0), 2)})
	return sorted(out, key=lambda r: (r["date"] or "", r["type"] or ""))
