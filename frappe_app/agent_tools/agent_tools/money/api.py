"""Personal money, kept apart from the business books. The rules are in `logic.py`.

A Bank Connection account marked Personal Money gets a Money Account, and its posted lines arrive
here as Money Transactions (plaid.py calls `add`, `modify` and `remove`). Loans and investments are
tracked by balance only. Each new line gets a suggested category: the person's own choices for the
payee first, then Plaid's category. A line waits in the inbox until a person accepts the
suggestion, picks a category or splits it: nothing is categorized on its own. After every sync,
`after_sync` pairs transfers between the person's accounts (a card payment from checking) and marks
money between the person and the business (a card the business paid, an owner draw).

Only the owner sees Money: everything here needs the Personal Finance role. The accountant reads
the Owner Activity report instead (report/owner_activity): income and the money between owner and
business, nothing else.

The Money page (money/page/money) reads `overview`, `inbox` and `transactions`.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_first_day, get_last_day, getdate, nowdate

from agent_tools import feeds
from agent_tools.money import logic as ml

KINDS = {"Cash": "Cash", "Credit Card": "Credit Card", "Loan": "Loan", "Investment": "Investment"}


OWNER = "Personal Finance"


def _admin():
	frappe.only_for(OWNER)


def is_owner(user: str | None = None) -> bool:
	return OWNER in frappe.get_roles(user)


def has_app_permission() -> bool:
	"""Money on the apps screen: only for the owner."""
	return is_owner()


def boot(bootinfo):
	"""The owner lands on the Money page, the accountant on the business page (page/business); each
	page has a switch to the other for the owner."""
	if frappe.session.user == "Guest":
		return
	from agent_tools import business

	if is_owner():
		bootinfo.home_page = "money"
	elif business.can_see():
		bootinfo.home_page = "business"


# -- setup --------------------------------------------------------------------------------


def _new_category(group, name, kind, prefixes):
	frappe.get_doc({"doctype": "Money Category", "category_name": name, "category_group": group, "kind": kind,
					"plaid_categories": "\n".join(prefixes), "share_with_accountant": int(ml.shared_by_default(name, kind))
					}).insert(ignore_permissions=True)


def seed_categories():
	"""The starter categories, once, on a site with none. The business categories always: the
	matcher needs them. And, once, which categories the accountant sees."""
	if not frappe.db.count("Money Category"):
		for row in ml.STARTER:
			_new_category(*row)
	for group, name, kind, prefixes in ml.STARTER:
		if name in ml.BUSINESS and not frappe.db.exists("Money Category", name):
			_new_category(group, name, kind, prefixes)
	if not frappe.db.get_default("agent_tools_money_shared"):
		for c in frappe.get_all("Money Category", fields=["name", "kind"]):
			frappe.db.set_value("Money Category", c.name, "share_with_accountant", int(ml.shared_by_default(c.name, c.kind)))
		for name in ml.BUSINESS:
			frappe.db.set_value("Money Category", name, "category_group", "Business")
		frappe.db.set_default("agent_tools_money_shared", "1")


def mapping() -> dict[str, list[str]]:
	key = "agent_tools_money_mapping"
	if key not in frappe.local.cache:
		frappe.local.cache[key] = {c.name: [p.strip() for p in (c.plaid_categories or "").splitlines() if p.strip()]
								   for c in frappe.get_all("Money Category", {"hidden": 0}, ["name", "plaid_categories"])}
	return frappe.local.cache[key]


def account_for(conn, row) -> str:
	"""The Money Account for a Bank Connection account, created the first time."""
	existing = frappe.db.get_value("Money Account", {"plaid_account_id": row.plaid_account_id})
	if existing:
		return existing
	kind = feeds.category({"type": row.account_type or ("credit" if row.is_credit else "depository")})
	bank = conn.institution_name or ""
	label = row.account_name or "Account"
	name = " ".join(x for x in (bank if bank.lower() not in label.lower() else "", label, row.mask or "") if x)
	n = 2
	base = name
	while frappe.db.exists("Money Account", name):
		name, n = f"{base} ({n})", n + 1
	return frappe.get_doc({"doctype": "Money Account", "account_name": name, "institution": bank, "mask": row.mask,
						   "kind": kind, "on_budget": 1 if kind in ("Cash", "Credit Card") else 0,
						   "connection": conn.name, "plaid_account_id": row.plaid_account_id}).insert(ignore_permissions=True).name


# -- lines from the bank --------------------------------------------------------------------


def _by_plaid_id(transaction_id: str):
	return frappe.db.get_value("Money Transaction", {"plaid_transaction_id": transaction_id},
							   ["name", "date", "amount", "reviewed", "transfer_pair"], as_dict=True)


def add(t: dict, row: dict) -> str:
	if _by_plaid_id(t["transaction_id"]):
		return "already imported"
	account = frappe.db.get_value("Money Account", {"plaid_account_id": row["plaid_account_id"]})
	if not account:
		return "hold"
	doc = frappe.get_doc({"doctype": "Money Transaction", "account": account, **ml.line(t)})
	doc.payee_key = ml.payee_key(doc.payee)
	_suggest(doc)
	doc.insert(ignore_permissions=True)
	return "imported"


def modify(t: dict) -> str | None:
	old = _by_plaid_id(t["transaction_id"])
	if not old:
		return None
	new = ml.line(t)
	if str(old.date) == new["date"] and flt(old.amount) == new["amount"]:
		return "unchanged"
	frappe.db.set_value("Money Transaction", old.name, {"date": new["date"], "amount": new["amount"]})
	if old.reviewed:
		frappe.get_doc("Money Transaction", old.name).add_comment(
			"Comment", _("The bank changed this line after you reviewed it: now {0}, {1}.").format(new["date"], new["amount"]))
	return "updated"


def remove(t: dict) -> str | None:
	old = _by_plaid_id(t["transaction_id"])
	if not old:
		return None
	if old.transfer_pair:
		frappe.db.set_value("Money Transaction", old.transfer_pair, {"transfer_pair": None, "suggested_category": None, "suggestion": None})
	frappe.delete_doc("Money Transaction", old.name, ignore_permissions=True, force=True)
	return "removed"


def _history(payee_key: str, amount: float | None = None) -> dict[str, int]:
	"""The categories the person chose for this payee (at this exact amount, when given)."""
	if not payee_key:
		return {}
	cond, args = ("AND amount=%s", (payee_key, flt(amount))) if amount is not None else ("", (payee_key,))
	rows = frappe.db.sql(f"""SELECT category, COUNT(*) FROM `tabMoney Transaction`
		WHERE payee_key=%s AND reviewed=1 AND category IS NOT NULL {cond} GROUP BY category""", args)
	return {c: n for c, n in rows}


def _suggest(doc):
	if doc.transfer_pair:
		return
	got = ml.suggest(_history(doc.payee_key), doc.plaid_category, mapping(), _history(doc.payee_key, doc.amount))
	doc.suggested_category, doc.suggestion = got if got else (None, None)


def resuggest(payee_key: str):
	"""After a person decides one line, offer the same to the payee's other waiting lines."""
	for name in frappe.get_all("Money Transaction", {"payee_key": payee_key, "reviewed": 0, "transfer_pair": ("is", "not set")},
							   pluck="name"):
		doc = frappe.get_doc("Money Transaction", name)
		_suggest(doc)
		frappe.db.set_value("Money Transaction", name, {"suggested_category": doc.suggested_category, "suggestion": doc.suggestion},
							update_modified=False)


def after_sync():
	"""Pair transfers between the person's own accounts, and spot money to or from the business."""
	kinds = dict(frappe.get_all("Money Account", fields=["name", "kind"], as_list=True))
	waiting = frappe.get_all("Money Transaction", {"reviewed": 0, "transfer_pair": ("is", "not set"),
												  "business_line": ("is", "not set")},
							 ["name", "account", "amount", "date", "plaid_category", "payee_key"], order_by="date")
	paired = set()
	for line in waiting:
		if line.name in paired:
			continue
		others = frappe.db.sql("""SELECT name, account, amount, date, transfer_pair FROM `tabMoney Transaction`
			WHERE amount=%s AND account!=%s AND IFNULL(transfer_pair, '')='' AND date BETWEEN %s AND %s AND name!=%s""",
							   (-flt(line.amount), line.account, add_days(line.date, -5), add_days(line.date, 5), line.name), as_dict=True)
		found = [o for o in ml.transfer_candidates(line, others) if o.name not in paired]
		if len(found) == 1:
			_pair(line, found[0], kinds)
			paired |= {line.name, found[0].name}
		elif not found:
			_business_match(line, kinds.get(line.account))
	frappe.db.commit()


def _pair(a, b, kinds):
	category = "Credit Card Payment" if "Credit Card" in (kinds.get(a.account), kinds.get(b.account)) else "Transfer"
	category = category if frappe.db.exists("Money Category", category) else None
	for this, other in ((a, b), (b, a)):
		frappe.db.set_value("Money Transaction", this.name, {
			"transfer_pair": other.name, "suggested_category": category,
			"suggestion": _("The other side: {0} on {1}").format(other.account, frappe.format(other.date, "Date"))},
			update_modified=False)


def _business_match(line, account_kind):
	"""A personal line no personal account explains: is a business bank line its other half? The
	business paying a personal card or sending a draw, or checking sending money to the business.
	Each business line is the other half of one personal line at most."""
	side = ml.business_side(flt(line.amount), account_kind, line.plaid_category)
	if not side or not frappe.db.exists("Money Category", side[1]):
		return
	usual = ml.suggest({}, None, {}, _history(line.payee_key, line.amount))
	if usual and usual[0] not in ml.BUSINESS and frappe.db.get_value("Money Category", usual[0], "kind") != ml.TRANSFER:
		return  # the person has said what this payee at this amount is: $20 to a payment app is a gym class, say
	column, category = side
	found = frappe.db.sql(f"""SELECT b.name, b.bank_account, b.date FROM `tabBank Transaction` b WHERE b.docstatus=1
		AND b.`{column}`=%s AND b.date BETWEEN %s AND %s
		AND NOT EXISTS (SELECT 1 FROM `tabMoney Transaction` m WHERE m.business_line=b.name)
		ORDER BY ABS(DATEDIFF(b.date, %s)) LIMIT 1""",
						  (abs(flt(line.amount)), add_days(line.date, -5), add_days(line.date, 5), line.date), as_dict=True)
	if found:
		b = found[0]
		why = _("Paid from {0} on {1}") if column == "withdrawal" else _("Received by {0} on {1}")
		frappe.db.set_value("Money Transaction", line.name, {
			"suggested_category": category, "business_line": b.name,
			"suggestion": why.format(b.bank_account, frappe.format(b.date, "Date"))}, update_modified=False)


# -- the Money page -------------------------------------------------------------------------


def _month(month: str | None):
	start = getdate(f"{month}-01") if month else get_first_day(nowdate())
	return start, get_last_day(start)


def _spending(start, end) -> list[dict]:
	"""What each category took in the month, split parts included, on accounts that are on budget."""
	return frappe.db.sql("""
		SELECT c.category_group AS category_group, c.name AS category, c.kind AS kind, SUM(x.amount) AS amount FROM (
			SELECT t.category AS category, t.amount AS amount FROM `tabMoney Transaction` t
				JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1
				WHERE t.date BETWEEN %(s)s AND %(e)s AND IFNULL(t.category, '')!=''
			UNION ALL
			SELECT p.category, p.amount FROM `tabMoney Split` p JOIN `tabMoney Transaction` t ON t.name=p.parent
				JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1
				WHERE p.parenttype='Money Transaction' AND t.date BETWEEN %(s)s AND %(e)s
		) x JOIN `tabMoney Category` c ON c.name=x.category GROUP BY c.name ORDER BY c.category_group, c.name""",
		{"s": start, "e": end}, as_dict=True)


@frappe.whitelist()
def overview(month: str | None = None) -> dict:
	_admin()
	from agent_tools import networth

	start, end = _month(month)
	rows = networth.accounts(networth.PERSONAL)
	t = networth.totals(rows)
	spending = _spending(start, end)
	spent = -sum(flt(r.amount) for r in spending if r.kind not in (ml.INCOME, ml.TRANSFER))
	income = sum(flt(r.amount) for r in spending if r.kind == ml.INCOME)
	waiting = frappe.db.sql("""SELECT COUNT(*), IFNULL(SUM(CASE WHEN amount<0 THEN -amount END), 0) FROM `tabMoney Transaction` t
		WHERE reviewed=0 AND date BETWEEN %s AND %s""", (start, end))[0]
	soon = add_days(nowdate(), 30)
	bills = sorted(({"account": f"{r.institution} {r.account_name}", "amount": r.minimum_payment, "due": r.next_payment_due,
					 "source": r.payment_source} for r in rows
					if r.minimum_payment and r.next_payment_due and getdate(r.next_payment_due) <= getdate(soon)), key=lambda b: str(b["due"]))
	accounts = [{"name": r.account_name, "institution": r.institution, "kind": r.category, "balance": r.worth,
				 "as_of": r.balance_as_of} for r in rows]
	return {"month": str(start)[:7], "cash": t["Cash"], "investments": t["Investment"], "banks": banks_needing_you(),
			"debt": t["Credit Card"] + t["Loan"], "spent": spent, "income": income, "spending": spending,
			"inbox": frappe.db.count("Money Transaction", {"reviewed": 0}), "unreviewed_this_month": waiting[0],
			"unreviewed_spent": flt(waiting[1]), "bills": bills, "bills_total": sum(flt(b["amount"]) for b in bills),
			"accounts": accounts}


def banks_needing_you() -> list[dict]:
	"""Bank logins waiting on the person: a sign-in, accounts to assign, or Plaid's OK to read loan
	payments and holdings. Each has the button that fixes it on the Money page."""
	gets = {"liabilities": _("card and loan due dates and minimums"), "investments": _("investment holdings")}
	tracked = {}
	for r in frappe.get_all("Bank Connection Account", {"parenttype": "Bank Connection",
														  "status": ("in", (feeds.ASSIGNED, feeds.BALANCE_ONLY, feeds.MONEY))},
							["parent", "account_type", "kind"], limit_page_length=0):
		tracked.setdefault(r.parent, []).append({"type": r.account_type, "subtype": r.kind})
	out = []
	for c in frappe.get_all("Bank Connection", {"status": ("!=", "Removed")},
							["name", "institution_name", "status", "unassigned", "needs_consent", "error"], order_by="institution_name"):
		if c.status == "Needs Login":
			out.append({"name": c.name, "bank": c.institution_name, "action": "login", "why": _("Sign in again: nothing syncs until you do")})
		elif c.unassigned:
			out.append({"name": c.name, "bank": c.institution_name, "action": "assign",
						"why": _("{0} account(s) to assign").format(c.unassigned)})
		elif c.needs_consent and (products := feeds.products_needed(tracked.get(c.name, []))):
			out.append({"name": c.name, "bank": c.institution_name, "action": "consent",
						"why": _("Optional: allow Plaid to share {0}").format(_(" and ").join(gets[p] for p in products))})
		elif c.status == "Error":
			out.append({"name": c.name, "bank": c.institution_name, "action": "open", "why": c.error or _("Sync failed")})
	return out


FIELDS = ["name", "date", "account", "payee", "amount", "category", "suggested_category", "suggestion", "reviewed",
		  "transfer_pair", "business_line", "notes", "description"]


def _with_splits(rows):
	names = [r.name for r in rows]
	if names:
		parts = frappe.get_all("Money Split", {"parent": ("in", names), "parenttype": "Money Transaction"},
							   ["parent", "category", "amount", "note"], order_by="idx")
		by = {}
		for p in parts:
			by.setdefault(p.parent, []).append(p)
		for r in rows:
			r.splits = by.get(r.name, [])
	return rows


@frappe.whitelist()
def inbox(limit: int = 1000) -> list[dict]:
	"""Lines waiting for a person, newest first."""
	_admin()
	return _with_splits(frappe.get_all("Money Transaction", {"reviewed": 0}, FIELDS, order_by="date desc, name",
										limit_page_length=int(limit)))


@frappe.whitelist()
def transactions(month: str | None = None, account: str | None = None, category: str | None = None,
				 search: str | None = None, limit: int = 500) -> list[dict]:
	_admin()
	filters = {}
	if month:
		start, end = _month(month)
		filters["date"] = ("between", (start, end))
	if account:
		filters["account"] = account
	or_filters = None
	if category:
		split_parents = frappe.get_all("Money Split", {"category": category, "parenttype": "Money Transaction"}, pluck="parent")
		or_filters = {"category": category, "name": ("in", split_parents or [""])}
	if search:
		filters["payee"] = ("like", f"%{search}%")
	return _with_splits(frappe.get_all("Money Transaction", filters, FIELDS, or_filters=or_filters,
										order_by="date desc, name", limit_page_length=int(limit)))


@frappe.whitelist()
def categories() -> list[dict]:
	_admin()
	return frappe.get_all("Money Category", {"hidden": 0}, ["name", "category_group", "kind"], order_by="category_group, name")


def _names(names) -> list[str]:
	return json.loads(names) if isinstance(names, str) and names.startswith("[") else ([names] if isinstance(names, str) else list(names))


@frappe.whitelist(methods=["POST"])
def categorize(names, category: str) -> int:
	"""A person's choice for one or more lines: reviewed, with the category, no split."""
	_admin()
	if not frappe.db.exists("Money Category", category):
		frappe.throw(_("No category {0}").format(category))
	keys = set()
	for name in _names(names):
		doc = frappe.get_doc("Money Transaction", name)
		doc.set("splits", [])
		doc.category, doc.reviewed = category, 1
		if category not in ml.BUSINESS:
			doc.business_line = None  # the person says it wasn't the business after all
		doc.save()
		keys.add(doc.payee_key)
	for key in keys:
		resuggest(key)
	return len(_names(names))


@frappe.whitelist(methods=["POST"])
def accept(names) -> int:
	"""Accept the suggested category of each line that has one."""
	_admin()
	done = 0
	for name in _names(names):
		suggested = frappe.db.get_value("Money Transaction", name, "suggested_category")
		if suggested:
			categorize([name], suggested)
			done += 1
	return done


@frappe.whitelist(methods=["POST"])
def split(name: str, splits) -> dict:
	"""Split a line across categories: [{category, amount, note?}], adding up to its amount."""
	_admin()
	parts = json.loads(splits) if isinstance(splits, str) else splits
	doc = frappe.get_doc("Money Transaction", name)
	doc.set("splits", [{"category": p["category"], "amount": flt(p["amount"]), "note": p.get("note")} for p in parts])
	doc.reviewed = 1
	doc.save()
	return {"name": doc.name, "splits": len(doc.splits)}


@frappe.whitelist(methods=["POST"])
def unreview(name: str):
	"""Send a line back to the inbox."""
	_admin()
	frappe.db.set_value("Money Transaction", name, "reviewed", 0)
