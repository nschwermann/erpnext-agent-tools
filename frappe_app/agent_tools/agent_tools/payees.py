"""The payee index: how often each payee has been posted to each account.

It's kept up to date as journal entries are submitted and cancelled, so scoring a bank line
is a lookup, not a scan of the ledger. A journal entry with one bank or cash line is a payee's
transaction: the payee is that line's remark (migrated QuickBooks purchases and approved bank
entries put it there), or failing that a party or the entry's remark.
"""

import json
from collections import defaultdict
from statistics import median

import frappe
from frappe.utils import date_diff, getdate, nowdate

from agent_tools import logic

KEEP_AMOUNTS = 50


def cash_accounts(company) -> set[str]:
	key = ("agent_tools_cash", company)
	if key not in frappe.local.cache:
		frappe.local.cache[key] = set(frappe.get_all(
			"Account", filters={"company": company, "account_type": ["in", ["Bank", "Cash"]]}, pluck="name"))
	return frappe.local.cache[key]


def postings(je) -> tuple[str, str, list[tuple[str, float]]] | None:
	"""(payee name, direction, [(account, amount)]) for a payee's journal entry, or None."""
	cash = cash_accounts(je.company)
	bank = [r for r in je.accounts if r.account in cash]
	if len(bank) != 1:
		return None  # not a single bank line: a transfer, or not a bank transaction at all
	b = bank[0]
	party = next((r.party for r in je.accounts if r.party), None)
	name = b.user_remark or party or je.user_remark or ""
	direction = "Out" if (b.credit or 0) > 0 else "In"
	# One use per account per entry: four item lines on one purchase are one use, not four.
	by_account = {}
	for r in je.accounts:
		if r.account not in cash:
			by_account[r.account] = by_account.get(r.account, 0) + (r.debit or 0) + (r.credit or 0)
	return name, direction, [(a, amt) for a, amt in by_account.items() if amt]


def record(je, sign: int):
	found = postings(je)
	if not found:
		return
	name, direction, lines = found
	key = logic.payee_key(name)
	if not key:
		return
	for account, amount in lines:
		filters = {"company": je.company, "payee_key": key, "direction": direction, "account": account}
		existing = frappe.db.get_value("Agent Payee Account", filters, ["name", "uses", "amounts", "last_used"], as_dict=True)
		if existing:
			amounts = json.loads(existing.amounts or "[]")
			if sign > 0:
				amounts = (amounts + [round(amount, 2)])[-KEEP_AMOUNTS:]
			elif round(amount, 2) in amounts:
				amounts.remove(round(amount, 2))
			uses = max(0, (existing.uses or 0) + sign)
			last = max(getdate(existing.last_used), getdate(je.posting_date)) if sign > 0 and existing.last_used else existing.last_used or je.posting_date
			frappe.db.set_value("Agent Payee Account", existing.name, {
				"uses": uses, "amounts": json.dumps(amounts), "last_used": last,
				**({"last_voucher_type": "Journal Entry", "last_voucher": je.name} if sign > 0 else {}),
			}, update_modified=False)
		elif sign > 0:
			frappe.get_doc({
				"doctype": "Agent Payee Account", **filters, "payee": name[:140], "uses": 1,
				"last_used": je.posting_date, "amounts": json.dumps([round(amount, 2)]),
				"last_voucher_type": "Journal Entry", "last_voucher": je.name,
			}).insert(ignore_permissions=True)


def on_submit(doc, method=None):
	record(doc, +1)


def on_cancel(doc, method=None):
	record(doc, -1)


@frappe.whitelist(methods=["POST"])
def rebuild(company: str | None = None) -> dict:
	"""Rebuild the index from every submitted journal entry (System Manager)."""
	frappe.only_for("System Manager")
	companies = [company] if company else frappe.get_all("Company", pluck="name")
	count = 0
	for c in companies:
		frappe.db.delete("Agent Payee Account", {"company": c})
		for name in frappe.get_all("Journal Entry", filters={"company": c, "docstatus": 1}, pluck="name", order_by="posting_date"):
			record(frappe.get_doc("Journal Entry", name), +1)
			count += 1
	return {"journal_entries": count, "rows": frappe.db.count("Agent Payee Account")}


def history(company: str, description: str, direction: str, as_of: str | None = None) -> dict:
	"""Which accounts the payee named in a bank description has been posted to.

	Payees whose every word appears in the description win, the most specific first; with none,
	payees sharing at least two words. One shared word ("GAS") is not a match.
	"""
	key = ("agent_tools_payees", company, direction)
	if key not in frappe.local.cache:
		rows = frappe.get_all(
			"Agent Payee Account", filters={"company": company, "direction": direction, "uses": [">", 0]},
			fields=["payee", "payee_key", "account", "uses", "last_used", "amounts", "last_voucher"])
		# Rows by payee word: a payee with no word in the description can't match, so a line is scored
		# against the few payees that share a word with it, not the whole index.
		by_word = defaultdict(list)
		for i, r in enumerate(rows):
			for w in set(r.payee_key.split()):
				by_word[w].append((i, r))
		frappe.local.cache[key] = by_word
	words = logic.tokens(description)
	candidates = dict(sorted({i: r for w in words for i, r in frappe.local.cache[key].get(w, ())}.items())).values()
	scored = [(logic.payee_strength(r.payee_key, words), r) for r in candidates]
	best = max((s for s, _ in scored), default=0)
	rows = [r for s, r in scored if s and s == best]
	# The most specific payee wins: "LANTERN CAFE MIDTOWN" over "LANTERN CAFE" when both are named.
	longest = max((len(r.payee_key.split()) for r in rows), default=0)
	rows = [r for r in rows if len(r.payee_key.split()) == longest]
	by_account = defaultdict(lambda: {"uses": 0, "amounts": [], "last_used": None, "last_voucher": None})
	for r in rows:
		a = by_account[r.account]
		a["uses"] += r.uses
		a["amounts"] += json.loads(r.amounts or "[]")
		if not a["last_used"] or getdate(r.last_used) > getdate(a["last_used"]):
			a["last_used"], a["last_voucher"] = r.last_used, r.last_voucher
	total = sum(a["uses"] for a in by_account.values())
	accounts = sorted(
		({"account": acc, "uses": a["uses"], "share": round(a["uses"] / total, 2), "last_used": str(a["last_used"]),
		  "days_since_last": date_diff(as_of or nowdate(), a["last_used"]) if a["last_used"] else None,
		  "amount_median": round(median(a["amounts"]), 2) if a["amounts"] else None,
		  "amounts": a["amounts"], "last_voucher": a["last_voucher"]}
		 for acc, a in by_account.items()),
		key=lambda x: (x["uses"], x["last_used"]), reverse=True)
	return {"tokens": words, "strength": best, "payees": sorted({r.payee for r in rows}), "uses_total": total,
			"accounts": accounts}
