"""Personal money, kept apart from the business books. The rules are in `logic.py`.

A Bank Connection account marked Personal Money gets a Money Account, and its posted lines arrive
here as Money Transactions (plaid.py calls `add`, `modify` and `remove`). Loans and investments are
tracked by balance only. Each new line gets a suggested category: the person's own choices for the
payee first, then Plaid's category. A line waits in the inbox until a person accepts the
suggestion, picks a category or splits it: nothing is categorized on its own. After every sync,
`after_sync` pairs transfers between the person's accounts (a card payment from checking) and marks
money between the person and the business (a card the business paid, an owner draw).

Only the owner and the owner's agent see Money. The owner has the Personal Finance role. The owner's
agent has Owner Agent (with Agent and Auditor, so each call it makes is in the Agent Action Log): it
reads Money and does what the owner does here (categorizes, splits, notes, budgets, adds
categories), but it can't change which categories the accountant sees, and bank logins stay the
owner's. The accountant, and the accountant's agent, read the Owner Activity report instead
(report/owner_activity): what the tax return needs and the money between owner and business,
nothing else.

The Money page (money/page/money) is the owner's personal-finance app: overview, transactions,
review (the inbox), spending, budget, accounts, bills, investments and categories. Its reads are GET
(`overview`, `transactions`, `inbox`, `waiting`, `accounts`, `bills`, `holdings`, `trend`, `budget`,
`categories`, `money_accounts`), its writes POST; every one needs Personal Finance or Owner Agent,
and the bank logins (`bank_logins`, `assign_account`) need Personal Finance.

The month's figures (logic.cash_flow): income is pay, interest and other income; spent is every
spending, bill and fund category, less refunds; money between the person and the business is shown
apart and counts as neither; transfers and card payments count as neither. Only categorized lines
count: a line still in review is not in the figures until a person decides it.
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
OWNER_AGENT = "Owner Agent"


def _admin():
	"""The owner only: bank logins, and what the accountant sees."""
	frappe.only_for(OWNER)


def _owner_side():
	"""The owner, or the owner's agent: everything else in Money. The owner's agent also holds Agent,
	so each of its calls is in the Agent Action Log. The Money doctypes give Owner Agent read only:
	its edits go through these methods, which save with ignore_permissions after this check, so a
	generic REST write can't change an amount, a payee or what the accountant sees."""
	roles = frappe.get_roles()
	if OWNER not in roles and not (OWNER_AGENT in roles and "Agent" in roles):
		frappe.throw(_("Only the owner, or the owner's agent, can use Money"), frappe.PermissionError)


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
	matcher needs them. And, once, which categories the accountant sees (and once more for the tax
	categories, on sites seeded before the accountant saw them)."""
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
	if not frappe.db.get_default("agent_tools_money_tax_shared"):
		# Sites seeded before the accountant saw tax spending: share those categories once. The owner
		# can turn any of them off again; this never runs twice.
		for name in ml.TAX:
			if frappe.db.exists("Money Category", name):
				frappe.db.set_value("Money Category", name, "share_with_accountant", 1)
		frappe.db.set_default("agent_tools_money_tax_shared", "1")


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
	if t.get("pending_transaction_id"):  # the posted line of one that was pending
		frappe.db.delete("Money Pending", {"name": t["pending_transaction_id"]})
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


# Pending lines (Money Pending): what the bank hasn't settled. Plaid sends each as added with
# `pending`, may modify it, then removes it when it settles (the posted line comes as a new
# transaction naming it in `pending_transaction_id`) or when the merchant drops it. They count
# nowhere: not in spending, the budget, the inbox or search. Only Recent transactions shows them.

def add_pending(t: dict, row: dict) -> str:
	account = frappe.db.get_value("Money Account", {"plaid_account_id": row["plaid_account_id"]})
	if not account:
		return "hold"
	line = ml.line(t)
	values = {"account": account, "date": line["date"], "payee": line["payee"], "amount": line["amount"],
			  "description": line["description"]}
	if frappe.db.exists("Money Pending", t["transaction_id"]):
		frappe.db.set_value("Money Pending", t["transaction_id"], values)
		return "pending updated"
	frappe.get_doc({"doctype": "Money Pending", "plaid_transaction_id": t["transaction_id"], **values}).insert(ignore_permissions=True)
	return "pending"


def clear_pending(connection: str):
	"""Forget a connection's pending lines, before a full read lists the ones still pending."""
	accounts = frappe.get_all("Money Account", {"connection": connection}, pluck="name")
	if accounts:
		frappe.db.delete("Money Pending", {"account": ("in", accounts)})


def _pending(limit: int = 20) -> list[dict]:
	return frappe.get_all("Money Pending", fields=["name", "date", "account", "payee", "amount", "description"],
						  order_by="date desc, creation desc", limit_page_length=limit)


def remove(t: dict) -> str | None:
	if frappe.db.exists("Money Pending", t["transaction_id"]):
		frappe.delete_doc("Money Pending", t["transaction_id"], ignore_permissions=True, force=True)
		return "pending cleared"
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
# Every read is GET and every write POST. Each needs Personal Finance or Owner Agent (_owner_side), except
# the bank logins, which are the owner's alone (_admin).


def _month(month: str | None):
	start = getdate(f"{month}-01") if month else get_first_day(nowdate())
	return start, get_last_day(start)


def _spending(start, end) -> list[dict]:
	"""What each category took in the period, split parts included, on accounts that are on budget."""
	return frappe.db.sql("""
		SELECT c.category_group AS category_group, c.name AS category, c.kind AS kind, SUM(x.amount) AS amount,
			COUNT(*) AS count FROM (
			SELECT t.category AS category, t.amount AS amount FROM `tabMoney Transaction` t
				JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1
				WHERE t.date BETWEEN %(s)s AND %(e)s AND IFNULL(t.category, '')!=''
			UNION ALL
			SELECT p.category, p.amount FROM `tabMoney Split` p JOIN `tabMoney Transaction` t ON t.name=p.parent
				JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1
				WHERE p.parenttype='Money Transaction' AND t.date BETWEEN %(s)s AND %(e)s
		) x JOIN `tabMoney Category` c ON c.name=x.category GROUP BY c.name ORDER BY c.category_group, c.name""",
		{"s": start, "e": end}, as_dict=True)


def _waiting(start, end) -> tuple[int, float]:
	"""Lines in the period still waiting for a person, and the money out among them: not counted
	in the month's figures until categorized."""
	n, out = frappe.db.sql("""SELECT COUNT(*), IFNULL(SUM(CASE WHEN t.amount<0 THEN -t.amount END), 0)
		FROM `tabMoney Transaction` t JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1
		WHERE t.reviewed=0 AND t.date BETWEEN %s AND %s""", (start, end))[0]
	return n, flt(out)


@frappe.whitelist(methods=["GET"])
def overview(month: str | None = None) -> dict:
	"""The month at a glance: what came in and went out, by category, the bills coming up, the
	accounts, the latest lines and the banks waiting on the person."""
	_owner_side()
	from agent_tools import networth

	start, end = _month(month)
	rows = networth.accounts(networth.PERSONAL)
	t = networth.totals(rows)
	spending = _spending(start, end)
	flow = ml.cash_flow(spending)
	waiting = _waiting(start, end)
	due = _bills(rows, 30)
	recent = _with_splits(frappe.get_all("Money Transaction", fields=FIELDS, order_by="date desc, creation desc", limit_page_length=8))
	return {"month": str(start)[:7], "cash": t["Cash"], "investments": t["Investment"], "banks": banks_needing_you(),
			"debt": t["Credit Card"] + t["Loan"], **flow, "spending": spending,
			"inbox": frappe.db.count("Money Transaction", {"reviewed": 0}), "unreviewed_this_month": waiting[0],
			"unreviewed_spent": waiting[1], "bills": due, "bills_total": round(sum(flt(b["amount"]) for b in due), 2),
			"accounts": _accounts(rows), "recent": recent, "pending": _pending(), "budget": _budget_month(start, spending)}


def _accounts(rows) -> list[dict]:
	"""The person's accounts for the page, each with the Money Account its lines are under."""
	money = dict(frappe.get_all("Money Account", fields=["plaid_account_id", "name"], as_list=True))
	return [{"name": r.account_name, "institution": r.institution, "mask": r.mask, "kind": r.category, "subtype": r.kind,
			 "balance": r.worth, "available": r.available, "credit_limit": r.credit_limit, "as_of": r.balance_as_of,
			 "interest_rate": r.interest_rate, "payment": r.minimum_payment, "due": r.next_payment_due,
			 "money_account": money.get(r.plaid_account_id) if r.get("plaid_account_id") else None,
			 "connection": r.parent} for r in rows]


@frappe.whitelist(methods=["GET"])
def accounts() -> dict:
	"""Every personal account by kind (cash, credit cards, loans, investments), with balances as the
	banks last reported them, and the bank logins waiting on the person."""
	_owner_side()
	from agent_tools import networth

	rows = networth.accounts(networth.PERSONAL)
	t = networth.totals(rows)
	order = ["Cash", "Credit Card", "Loan", "Investment"]
	listed = _accounts(rows)
	groups = [{"kind": k, "total": round(t.get(k, 0.0), 2),
			   "accounts": sorted((a for a in listed if a["kind"] == k), key=lambda a: -abs(flt(a["balance"])))}
			  for k in order if any(a["kind"] == k for a in listed)]
	return {"groups": groups, "banks": banks_needing_you()}


def lender_payments(loans: list[dict], today=None) -> dict[str, dict]:
	"""For each personal loan (Bank Connection Account rows): the payment the person makes to its
	lender every month, from their Money lines (logic.recurring_payment), keyed by row name.

	A line pays the lender when its payee names the bank holding the loan, or when it is in the
	loan's category (Mortgage for a mortgage), unless two loans share that category."""
	today = getdate(today or nowdate())
	shared = {}
	for r in loans:
		shared[(r.kind or "").lower()] = shared.get((r.kind or "").lower(), 0) + 1
	out = {}
	for r in loans:
		category = ml.LOAN_CATEGORIES.get((r.kind or "").lower())
		if category and shared[(r.kind or "").lower()] > 1:
			category = None
		key = ml.payee_key(r.institution or "")
		if not key and not category:
			continue
		lines = frappe.db.sql("""SELECT date, amount, payee, payee_key, category, account FROM `tabMoney Transaction`
			WHERE amount<0 AND date BETWEEN %(since)s AND %(today)s AND IFNULL(transfer_pair, '')=''
			AND IFNULL(category, '')!='Credit Card Payment'
			AND ((%(key)s!='' AND payee_key LIKE %(like)s) OR (%(category)s!='' AND category=%(category)s))""",
							  {"since": add_days(today, -100), "today": today, "key": key, "like": f"%{key}%",
							   "category": category or ""}, as_dict=True)
		got = ml.recurring_payment([ln for ln in lines if ml.pays_lender(ln, r.institution, category)], today)
		if got:
			out[r.name] = got
	return out


def _bills(rows, days: int) -> list[dict]:
	"""What is due in the next `days` days: each card and loan the bank reports a payment for (a
	loan's as it leaves the account, networth.loan_payments), then the bills the person pays every
	month (logic.recurring_bills) that no card or loan already covers."""
	today = getdate(nowdate())
	until = add_days(today, int(days))
	out = []
	for r in rows:
		if r.category in ("Credit Card", "Loan") and r.minimum_payment and r.next_payment_due \
				and getdate(r.next_payment_due) <= until:
			out.append({"name": f"{r.institution or ''} {r.account_name}".strip(), "kind": r.category, "amount": flt(r.minimum_payment),
						"due": str(r.next_payment_due), "source": r.payment_source, "note": r.get("payment_note"),
						"plaid_payment": r.get("plaid_payment"), "balance": abs(flt(r.balance))})
	# A loan's payments are its bill, not a second one: skip its category and its lender's payee.
	loan_categories = {ml.LOAN_CATEGORIES.get((r.kind or "").lower()) for r in rows if r.category == "Loan"}
	lenders = {ml.payee_key(r.institution or "") for r in rows if r.category in ("Credit Card", "Loan")} - {""}
	lines = frappe.db.sql("""SELECT t.date, t.amount, t.payee, t.payee_key, t.category, t.account FROM `tabMoney Transaction` t
		JOIN `tabMoney Category` c ON c.name=t.category AND c.kind=%s
		WHERE t.amount<0 AND t.date BETWEEN %s AND %s""", (ml.BILL, add_days(today, -100), today), as_dict=True)
	for b in ml.recurring_bills(lines, today):
		if b["category"] in loan_categories or any(k in b["payee_key"] for k in lenders):
			continue
		due = getdate(b["due"])
		while due < today:  # paid every month: a month that passed unpaid is next month's
			due = getdate(ml.next_month(due))
		if due <= until:
			out.append({"name": b["payee"], "kind": "Bill", "amount": b["amount"], "due": str(due), "category": b["category"],
						"source": _("Paid every month, last on {0}").format(frappe.format(b["last_paid"], "Date")),
						"account": b["account"]})
	return sorted(out, key=lambda b: (b["due"], b["name"]))


@frappe.whitelist(methods=["GET"])
def bills(days: int = 45) -> dict:
	"""Cards, loans and monthly bills due in the next `days` days, soonest first."""
	_owner_side()
	from agent_tools import networth

	due = _bills(networth.accounts(networth.PERSONAL), min(int(days), 120))
	return {"bills": due, "total": round(sum(flt(b["amount"]) for b in due), 2), "days": int(days)}


@frappe.whitelist(methods=["GET"])
def holdings() -> dict:
	"""The person's investment and retirement accounts, largest first: each with the balance its bank
	reports (what the overview counts) and the positions Plaid shared for it (logic.investments).
	Positions are matched to an account by its Plaid id, never by company: Frappe fills an empty
	company with the default one on insert, so a personal holding once carried the business's."""
	_owner_side()
	from agent_tools import networth

	rows = [r for r in networth.accounts(networth.PERSONAL) if r.category == "Investment"]
	listed = _accounts(rows)
	for a, r in zip(listed, rows):
		a["plaid_account_id"] = r.plaid_account_id
	ids = [r.plaid_account_id for r in rows if r.plaid_account_id]
	held = frappe.get_all("Bank Holding", {"plaid_account_id": ("in", ids)},
						  ["plaid_account_id", "security", "ticker", "security_type", "quantity", "price", "value", "cost_basis", "gain", "as_of"],
						  order_by="value desc", limit_page_length=0) if ids else []
	waiting = set(frappe.get_all("Bank Connection", {"name": ("in", list({r.parent for r in rows})), "needs_consent": 1},
								 pluck="name")) if rows else set()
	out = ml.investments(listed, held)
	for a in out["accounts"]:
		a["needs_consent"] = a.get("connection") in waiting
	return out


@frappe.whitelist(methods=["GET"])
def trend(months: int = 6, month: str | None = None) -> list[dict]:
	"""Income, spending and each category's total for the `months` months ending with `month`."""
	_owner_side()
	from frappe.utils import add_months

	last = _month(month)[0]
	out = []
	for i in range(min(int(months), 24) - 1, -1, -1):
		start = getdate(add_months(last, -i))
		rows = _spending(start, get_last_day(start))
		out.append({"month": str(start)[:7], **ml.cash_flow(rows),
					"categories": {r.category: -flt(r.amount) for r in rows if ml.bucket(r.category, r.kind) == "spending"}})
	return out


# -- the budget --------------------------------------------------------------------------------
# Money Budget rows: a spending category's monthly amount from a month on (logic.budget_for). The
# figures are logic.budget_month's; "spent" is _spending's, as everywhere on the page.


def _budget_month(start, spending, every: bool = False) -> dict:
	month = str(start)[:7]
	rows = frappe.get_all("Money Budget", {"month": ("<=", month)}, ["month", "category", "amount", "no_budget"], limit_page_length=0)
	day, days = ml.month_pace(month, getdate(nowdate()))
	categories = frappe.get_all("Money Category", fields=["name", "category_group", "kind", "hidden"], order_by="category_group, name")
	return {"month": month, **ml.budget_month(spending, ml.budget_for(rows, month), categories, day, days, every)}


@frappe.whitelist(methods=["GET"])
def budget(month: str | None = None, months: int = 6) -> dict:
	"""The month against its budget, every spending category (logic.budget_month), each with what it
	took in each of the `months` full months before and a suggested amount (logic.suggest_budget)."""
	_owner_side()
	from frappe.utils import add_months

	start, end = _month(month)
	out = _budget_month(start, _spending(start, end), every=True)
	history = []
	for i in range(min(int(months), 24), 0, -1):
		m = getdate(add_months(start, -i))
		history.append((str(m)[:7], {r.category: -flt(r.amount) for r in _spending(m, get_last_day(m))
									  if ml.bucket(r.category, r.kind) == "spending"}))
	out["history_months"] = [m for m, _x in history]
	for r in out["rows"]:
		r["history"] = [round(took.get(r["category"], 0.0), 2) for _m, took in history]
		r["suggested"] = ml.suggest_budget(r["history"])
	return out


@frappe.whitelist(methods=["POST"])
def set_budget(month: str, amounts) -> dict:
	"""Budgets for `month` (YYYY-MM) on: {category: amount}, each holding until a later month sets the
	category again. 0 is a budget of nothing: any spending is over it. Null is no budget from this
	month on: an earlier month's amount stops here."""
	_owner_side()
	if not ml.is_month(month):
		frappe.throw(_("Month is YYYY-MM, not {0}").format(month))
	amounts = json.loads(amounts) if isinstance(amounts, str) else amounts
	kinds = dict(frappe.get_all("Money Category", fields=["name", "kind"], as_list=True))
	for category, amount in (amounts or {}).items():
		if category not in kinds:
			frappe.throw(_("No category {0}").format(category))
		if ml.bucket(category, kinds[category]) != "spending":
			frappe.throw(_("{0} isn't spending: only spending, bill and fund categories have a budget").format(category))
		name = frappe.db.exists("Money Budget", {"month": month, "category": category})
		none = amount in (None, "")
		if none:
			earlier = frappe.get_all("Money Budget", {"category": category, "month": ("<", month)}, ["month", "category", "amount",
									 "no_budget"], limit_page_length=0)
			if not ml.budget_for(earlier, month):  # nothing earlier holds: no row is no budget
				if name:
					frappe.delete_doc("Money Budget", name, ignore_permissions=True)
				continue
		doc = frappe.get_doc("Money Budget", name) if name else frappe.get_doc({"doctype": "Money Budget", "month": month,
																				 "category": category})
		if not none and not isinstance(amount, (int, float)):
			try:
				amount = float(amount)
			except (TypeError, ValueError):
				frappe.throw(_("{0}: {1} isn't an amount").format(category, amount))
		doc.amount, doc.no_budget = (0, 1) if none else (flt(amount, 2), 0)
		doc.save(ignore_permissions=True)
	start, end = _month(month)
	return _budget_month(start, _spending(start, end))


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


# -- bank logins: which accounts are personal ------------------------------------------------
# Assigning a login's accounts from Money. The rules stay in plaid.py: a row is assigned by saving
# the Bank Connection (plaid.validate_connection checks it and creates what it needs), and an
# account already importing into the books moves with plaid.move_account.

CHOICES = ("money", "books", "balance", "ignore")


@frappe.whitelist(methods=["GET"])
def bank_logins() -> dict:
	"""Every bank login with its accounts and where each goes, and the companies with the ledger
	accounts (non-group, type Bank, not fed by another account) an account can import into."""
	_admin()
	logins = []
	for c in frappe.get_all("Bank Connection", {"status": ("!=", "Removed")},
							["name", "institution_name", "status", "unassigned"], order_by="institution_name"):
		rows = frappe.get_all("Bank Connection Account", {"parent": c.name, "parenttype": "Bank Connection"},
							  ["name", "account_name", "mask", "kind", "account_type", "status", "company", "ledger",
							   "balance", "import_from", "bank_account"], order_by="idx")
		for r in rows:
			r.choice = {feeds.MONEY: "money", feeds.ASSIGNED: "books", feeds.BALANCE_ONLY: "balance",
						feeds.IGNORED: "ignore"}.get(r.status)
			r.lines = frappe.db.count("Bank Transaction", {"bank_account": r.bank_account, "docstatus": 1}) if r.bank_account else 0
		logins.append({**c, "accounts": rows})
	fed = set(frappe.get_all("Bank Connection Account", {"status": feeds.ASSIGNED, "ledger": ("is", "set")}, pluck="ledger"))
	companies = []
	for co in frappe.get_all("Company", pluck="name", order_by="name"):
		ledgers = frappe.get_all("Account", {"company": co, "is_group": 0, "account_type": "Bank"}, pluck="name", order_by="name")
		companies.append({"name": co, "ledgers": ledgers, "fed": [x for x in ledgers if x in fed]})
	return {"logins": logins, "companies": companies}


@frappe.whitelist(methods=["POST"])
def assign_account(connection: str, row: str, to: str, company: str | None = None, ledger: str | None = None,
				   import_from: str | None = None) -> dict:
	"""Where one account of a bank login goes: `money` (personal), `books` (a company's ledger account:
	`ledger`, or a new one when empty), `balance` (a company's, tracked by balance only) or `ignore`.

	An account already importing into the books goes to Money through plaid.move_account, which
	cancels its lines there first. Other moves out of the books, and moving an account out of Money
	(its lines stay in Money), are on the bank connection itself (Advanced)."""
	_admin()
	from agent_tools import plaid

	if to not in CHOICES:
		frappe.throw(_("Choose Money, the books, balance only or ignore"))
	doc = frappe.get_doc("Bank Connection", connection)
	r = next((x for x in doc.accounts if x.name == row), None) or frappe.throw(_("No such account on {0}").format(connection))
	if r.status == feeds.NOT_SHARED:
		frappe.throw(_("{0} is no longer shared by the bank").format(r.account_name))
	if r.status == feeds.ASSIGNED:
		if to == "money":
			return plaid.move_account(connection, row, money=1)
		if to == "books" and company == r.company and ledger == r.ledger:
			return {"status": r.status}
		frappe.throw(_("{0} imports into {1}. To move it anywhere but Money, use Advanced.").format(r.account_name, r.company))
	if r.status == feeds.MONEY and to != "money":
		frappe.throw(_("{0} is in Money with its lines. To move it out, use Advanced.").format(r.account_name))
	if to in ("books", "balance") and not company:
		frappe.throw(_("Choose a company"))
	r.money = r.ignore = r.balance_only = 0
	r.company = r.ledger = r.import_from = None
	if to == "money":
		r.money = 1
	elif to == "ignore":
		r.ignore = 1
	elif to == "balance":
		r.company, r.balance_only = company, 1
	else:
		r.company = company
		r.ledger = ledger or plaid.new_ledger(r)
		r.import_from = import_from or None
	doc.save()
	frappe.db.commit()
	if to in ("money", "books"):
		plaid.enqueue_sync(doc.name)
	return {"status": next(x.status for x in doc.accounts if x.name == row)}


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


@frappe.whitelist(methods=["GET"])
def inbox(limit: int = 1000) -> list[dict]:
	"""Lines waiting for a person, newest first."""
	_owner_side()
	return _with_splits(frappe.get_all("Money Transaction", {"reviewed": 0}, FIELDS, order_by="date desc, name",
										limit_page_length=int(limit)))


def _categories(category: str | None, which: str | None) -> list[str] | None:
	"""The categories a list is limited to: one, or those behind a figure on the page (logic.in_bucket)."""
	if category:
		return [category]
	if which:
		return ml.in_bucket(frappe.get_all("Money Category", fields=["name", "kind"]), which)
	return None


@frappe.whitelist(methods=["GET"])
def transactions(month: str | None = None, account: str | None = None, category: str | None = None,
				 search: str | None = None, limit: int = 500, start: str | None = None, end: str | None = None,
				 bucket: str | None = None, min_amount: float | None = None, max_amount: float | None = None,
				 status: str | None = None, offset: int = 0, with_total: int = 0):
	"""Lines, newest first. Filters: a month (YYYY-MM) or `start`/`end` dates; an account; a category, or
	a `bucket` (income, spending, refunds, business: the lines behind that figure on the page); words
	in the payee, description or notes; the size of the amount, either sign; `status` review (waiting
	in the inbox) or reviewed. A category or bucket keeps to accounts on budget, as the page's figures
	do, and each line's `part` is how much of it is in those categories (a split line's parts).

	`with_total`: {rows, count, total} instead of the bare list."""
	_owner_side()
	if month:
		start, end = _month(month)
	cats = _categories(category, bucket)
	where, args = ["1=1"], {"limit": min(int(limit), 2000), "offset": int(offset)}
	join = ""
	if start:
		where.append("t.date>=%(start)s")
		args["start"] = getdate(start)
	if end:
		where.append("t.date<=%(end)s")
		args["end"] = getdate(end)
	if account:
		where.append("t.account=%(account)s")
		args["account"] = account
	if cats is not None:
		join = "JOIN `tabMoney Account` a ON a.name=t.account AND a.on_budget=1"
		where.append("""(t.category IN %(cats)s OR EXISTS (SELECT 1 FROM `tabMoney Split` p WHERE p.parent=t.name
			AND p.parenttype='Money Transaction' AND p.category IN %(cats)s))""")
		args["cats"] = tuple(cats) or ("",)
	if search:
		where.append("(t.payee LIKE %(q)s OR t.description LIKE %(q)s OR t.notes LIKE %(q)s)")
		args["q"] = f"%{search.strip()}%"
	if min_amount not in (None, ""):
		where.append("ABS(t.amount)>=%(min)s")
		args["min"] = flt(min_amount)
	if max_amount not in (None, ""):
		where.append("ABS(t.amount)<=%(max)s")
		args["max"] = flt(max_amount)
	if status == "review":
		where.append("t.reviewed=0")
	elif status == "reviewed":
		where.append("t.reviewed=1")
	cond = " AND ".join(where)
	fields = ", ".join(f"t.`{f}`" for f in FIELDS)
	rows = _with_splits(frappe.db.sql(f"""SELECT {fields} FROM `tabMoney Transaction` t {join} WHERE {cond}
		ORDER BY t.date DESC, t.name LIMIT %(limit)s OFFSET %(offset)s""", args, as_dict=True))
	for r in rows:
		r.part = (sum(flt(s.amount) for s in r.splits if s.category in cats) if cats is not None and r.splits else r.amount)
	if not int(with_total):
		return rows
	count, total = frappe.db.sql(f"""SELECT COUNT(*), IFNULL(SUM(t.amount), 0) FROM `tabMoney Transaction` t {join}
		WHERE {cond}""", args)[0]
	if cats is not None:  # a split line counts only its parts in these categories
		total = frappe.db.sql(f"""SELECT IFNULL(SUM(t.amount), 0) FROM `tabMoney Transaction` t {join}
			WHERE {cond} AND t.category IN %(cats)s""", args)[0][0] + frappe.db.sql(f"""SELECT IFNULL(SUM(p.amount), 0)
			FROM `tabMoney Split` p JOIN `tabMoney Transaction` t ON t.name=p.parent {join}
			WHERE {cond} AND p.parenttype='Money Transaction' AND p.category IN %(cats)s""", args)[0][0]
	return {"rows": rows, "count": count, "total": round(flt(total), 2)}


@frappe.whitelist(methods=["GET"])
def waiting() -> int:
	"""How many lines wait in review: the count beside Review in the page's navigation."""
	_owner_side()
	return frappe.db.count("Money Transaction", {"reviewed": 0})


@frappe.whitelist(methods=["GET"])
def money_accounts() -> list[dict]:
	"""The person's Money Accounts, for filtering lines."""
	_owner_side()
	return frappe.get_all("Money Account", fields=["name", "kind", "institution", "on_budget", "closed"], order_by="kind, name")


@frappe.whitelist(methods=["GET"])
def categories(include_hidden: int = 0) -> list[dict]:
	_owner_side()
	return frappe.get_all("Money Category", {} if int(include_hidden) else {"hidden": 0},
						  ["name", "category_group", "kind", "hidden", "share_with_accountant"], order_by="category_group, name")


@frappe.whitelist(methods=["POST"])
def save_category(category_name: str, category_group: str | None = None, kind: str | None = None, name: str | None = None,
				  hidden: int = 0, share_with_accountant: int | None = None) -> str:
	"""Add a category, or change one's group, kind or visibility. Renaming isn't offered: lines and
	the accountant's report point at the name."""
	_owner_side()
	if kind and kind not in (ml.SPENDING, ml.BILL, ml.FUND, ml.INCOME, ml.TRANSFER):
		frappe.throw(_("No kind {0}").format(kind))
	if name:
		doc = frappe.get_doc("Money Category", name)
	else:
		doc = frappe.get_doc({"doctype": "Money Category", "category_name": category_name.strip(), "kind": kind or ml.SPENDING})
	doc.category_group = (category_group or "").strip() or doc.category_group
	doc.kind = kind or doc.kind
	doc.hidden = int(hidden or 0)
	if share_with_accountant is not None:
		if int(share_with_accountant) != int(doc.share_with_accountant or 0):
			_admin()  # what the accountant sees is the owner's call, never the agent's
			doc.share_with_accountant = int(share_with_accountant)
	elif not name:  # a new category (doc.is_new() is False for a get_doc'd dict, so ask the caller's intent)
		# The owner's own categories follow the usual rule; the agent's start unshared, so the agent
		# can't widen what the accountant sees with a new income category.
		doc.share_with_accountant = int(is_owner() and ml.shared_by_default(doc.category_name, doc.kind))
	doc.save(ignore_permissions=True)
	frappe.local.cache.pop("agent_tools_money_mapping", None)
	return doc.name


@frappe.whitelist(methods=["POST"])
def set_note(name: str, notes: str | None = None):
	"""A person's note on a line."""
	_owner_side()
	frappe.db.set_value("Money Transaction", name, "notes", (notes or "").strip() or None)


def _names(names) -> list[str]:
	return json.loads(names) if isinstance(names, str) and names.startswith("[") else ([names] if isinstance(names, str) else list(names))


@frappe.whitelist(methods=["POST"])
def categorize(names, category: str) -> int:
	"""A person's choice for one or more lines: reviewed, with the category, no split."""
	_owner_side()
	if not frappe.db.exists("Money Category", category):
		frappe.throw(_("No category {0}").format(category))
	keys = set()
	for name in _names(names):
		doc = frappe.get_doc("Money Transaction", name)
		doc.set("splits", [])
		doc.category, doc.reviewed = category, 1
		if category not in ml.BUSINESS:
			doc.business_line = None  # the person says it wasn't the business after all
		doc.save(ignore_permissions=True)
		keys.add(doc.payee_key)
	for key in keys:
		resuggest(key)
	return len(_names(names))


@frappe.whitelist(methods=["POST"])
def accept(names) -> int:
	"""Accept the suggested category of each line that has one."""
	_owner_side()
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
	_owner_side()
	parts = json.loads(splits) if isinstance(splits, str) else splits
	doc = frappe.get_doc("Money Transaction", name)
	doc.set("splits", [{"category": p["category"], "amount": flt(p["amount"]), "note": p.get("note")} for p in parts])
	doc.reviewed = 1
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "splits": len(doc.splits)}


@frappe.whitelist(methods=["POST"])
def unreview(name: str):
	"""Send a line back to the inbox."""
	_owner_side()
	frappe.db.set_value("Money Transaction", name, "reviewed", 0)
