"""Personal money: the rules, pure (no frappe), tested in tests/test_money.py. `api.py` stores them.

Personal finance here is not double-entry. Each bank line is a transaction with a category, or
split across several. Transfers between one's own accounts (paying a card from checking) are
paired and never count as spending. Balances come from what the banks report.

Amounts use the person's sign: money out is negative, money in is positive (Plaid's is the reverse).
"""

from __future__ import annotations

import re
from datetime import date

from agent_tools.feeds import plain_text

SPENDING, BILL, FUND, INCOME, TRANSFER = "Spending", "Bill", "Fund", "Income", "Transfer"

# Starter categories: (group, name, kind, Plaid personal finance categories it takes, by prefix).
# Everything is editable on the site; this only seeds an empty list.
STARTER = [
	("Income", "Interest", INCOME, ["INCOME_INTEREST_EARNED"]),
	("Income", "Refunds", INCOME, ["INCOME_OTHER_INCOME", "TRANSFER_IN_CASH_ADVANCES_AND_LOANS"]),
	("Income", "Paycheck", INCOME, ["INCOME_WAGES", "INCOME_SALARY"]),
	("Income", "Other Income", INCOME, ["INCOME"]),
	("Housing", "Mortgage", BILL, ["LOAN_PAYMENTS_MORTGAGE_PAYMENT", "RENT_AND_UTILITIES_RENT"]),
	("Housing", "Utilities", BILL, ["RENT_AND_UTILITIES_GAS_AND_ELECTRICITY", "RENT_AND_UTILITIES_WATER",
									"RENT_AND_UTILITIES_SEWAGE_AND_WASTE_MANAGEMENT", "RENT_AND_UTILITIES_OTHER_UTILITIES"]),
	("Housing", "Internet & Phone", BILL, ["RENT_AND_UTILITIES_INTERNET_AND_CABLE", "RENT_AND_UTILITIES_TELEPHONE"]),
	("Housing", "Home Maintenance", SPENDING, ["HOME_IMPROVEMENT"]),
	("Household", "Household Supplies", FUND, []),
	("Household", "Pet Care", SPENDING, ["GENERAL_MERCHANDISE_PET_SUPPLIES", "MEDICAL_VETERINARY_SERVICES"]),
	("Food", "Groceries", SPENDING, ["FOOD_AND_DRINK_GROCERIES"]),
	("Food", "Restaurants", SPENDING, ["FOOD_AND_DRINK_RESTAURANT", "FOOD_AND_DRINK_FAST_FOOD", "FOOD_AND_DRINK_OTHER_FOOD_AND_DRINK"]),
	("Food", "Coffee", SPENDING, ["FOOD_AND_DRINK_COFFEE"]),
	("Food", "Alcohol & Bars", SPENDING, ["FOOD_AND_DRINK_BEER_WINE_AND_LIQUOR", "ENTERTAINMENT_CASINOS_AND_GAMBLING"]),
	("Transportation", "Car Payment", BILL, ["LOAN_PAYMENTS_CAR_PAYMENT"]),
	("Transportation", "Gas", SPENDING, ["TRANSPORTATION_GAS"]),
	("Transportation", "Car Maintenance", SPENDING, ["GENERAL_SERVICES_AUTOMOTIVE"]),
	("Transportation", "Parking & Tolls", SPENDING, ["TRANSPORTATION_PARKING", "TRANSPORTATION_TOLLS"]),
	("Transportation", "Rideshare & Transit", SPENDING, ["TRANSPORTATION_TAXIS_AND_RIDE_SHARES", "TRANSPORTATION_PUBLIC_TRANSIT",
														 "TRANSPORTATION_BIKES_AND_SCOOTERS", "TRANSPORTATION_OTHER_TRANSPORTATION"]),
	("Health", "Medical", SPENDING, ["MEDICAL"]),
	("Health", "Pharmacy", SPENDING, ["MEDICAL_PHARMACIES_AND_SUPPLEMENTS"]),
	("Health", "Fitness", BILL, ["PERSONAL_CARE_GYMS_AND_FITNESS_CENTERS"]),
	("Bills", "Insurance", BILL, ["GENERAL_SERVICES_INSURANCE"]),
	("Bills", "Subscriptions", BILL, ["ENTERTAINMENT_TV_AND_MOVIES", "ENTERTAINMENT_MUSIC_AND_AUDIO"]),
	("Personal", "Clothing", SPENDING, ["GENERAL_MERCHANDISE_CLOTHING_AND_ACCESSORIES"]),
	("Personal", "Personal Care", SPENDING, ["PERSONAL_CARE"]),
	("Personal", "Entertainment", SPENDING, ["ENTERTAINMENT"]),
	("Personal", "Shopping", SPENDING, ["GENERAL_MERCHANDISE"]),
	("Personal", "Education", FUND, ["GENERAL_SERVICES_EDUCATION"]),
	("Funds", "Gifts", FUND, ["GENERAL_MERCHANDISE_GIFTS_AND_NOVELTIES"]),
	("Funds", "Vacation", FUND, ["TRAVEL"]),
	("Funds", "Retreat", FUND, []),
	("Funds", "Emergency", FUND, []),
	("Giving", "Charity", SPENDING, ["GOVERNMENT_AND_NON_PROFIT_DONATIONS"]),
	("Financial", "Taxes", BILL, ["GOVERNMENT_AND_NON_PROFIT_TAX_PAYMENT"]),
	("Financial", "Fees & Interest", SPENDING, ["BANK_FEES", "LOAN_PAYMENTS_OTHER_PAYMENT"]),
	("Financial", "Student Loans", BILL, ["LOAN_PAYMENTS_STUDENT_LOAN_PAYMENT"]),
	("Business", "Paid by Business", INCOME, []),
	("Business", "Put into Business", TRANSFER, []),
	("Business", "Business Expense", TRANSFER, []),
	("Transfers", "Credit Card Payment", TRANSFER, ["LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"]),
	("Transfers", "Transfer", TRANSFER, ["TRANSFER_IN", "TRANSFER_OUT"]),
]


# Money between the person and their business. The business pays a personal card or sends an owner
# draw (Paid by Business); the person puts money in, or buys something for the business on a
# personal card (Business Expense). The matcher needs these names; the accountant sees their lines.
PAID_BY_BUSINESS, PUT_INTO_BUSINESS, BUSINESS_EXPENSE = "Paid by Business", "Put into Business", "Business Expense"
BUSINESS = (PAID_BY_BUSINESS, PUT_INTO_BUSINESS, BUSINESS_EXPENSE)
NOT_FOR_THE_ACCOUNTANT = {"Refunds"}  # income-kind, but a store refund isn't taxable income
# Spending the tax return asks about: gifts to charity, taxes paid (estimates, property), medical
# costs, mortgage and student-loan interest, tuition. The accountant sees these lines too; the rest
# of the person's spending, never.
TAX = ("Charity", "Taxes", "Medical", "Pharmacy", "Mortgage", "Student Loans", "Education")


def shared_by_default(name: str, kind: str) -> bool:
	"""Whether the accountant sees a category's lines unless the person says otherwise: what the tax
	return needs (income, and the spending in TAX) and money between the person and the business.
	Other spending never."""
	return name in BUSINESS or name in TAX or (kind == INCOME and name not in NOT_FOR_THE_ACCOUNTANT)


def business_side(amount: float, account_kind: str | None, plaid_category: str | None) -> tuple[str, str] | None:
	"""For a personal line no other personal account explains: which side of a business bank line
	could be its other half, and the category that follows. ("withdrawal", Paid by Business): money
	came in (a card payment, a transfer into checking) and the business sent it. ("deposit", Put
	into Business): money went out of checking and the business received it."""
	pc = plaid_category or ""
	if amount > 0 and ((account_kind == "Credit Card" and pc.startswith("LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"))
					   or (account_kind == "Cash" and pc.startswith("TRANSFER_IN"))):
		return "withdrawal", PAID_BY_BUSINESS
	if amount < 0 and account_kind == "Cash" and pc.startswith("TRANSFER_OUT"):
		return "deposit", PUT_INTO_BUSINESS
	return None


def line(txn: dict) -> dict:
	"""A Money Transaction from a posted Plaid transaction."""
	pfc = txn.get("personal_finance_category") or {}
	return {"date": str(txn["date"]), "amount": round(-float(txn["amount"]), 2),
			"payee": plain_text(txn.get("merchant_name") or txn.get("name") or "")[:140],
			"description": plain_text(txn.get("name") or txn.get("original_description") or "")[:500],
			"plaid_transaction_id": txn["transaction_id"], "plaid_category": pfc.get("detailed") or pfc.get("primary") or None}


def plaid_match(plaid_category: str | None, mapping: dict[str, list[str]]) -> str | None:
	"""The category whose Plaid prefix matches `plaid_category` most specifically."""
	if not plaid_category:
		return None
	best, length = None, 0
	for category, prefixes in mapping.items():
		for p in prefixes:
			if plaid_category.startswith(p) and len(p) > length:
				best, length = category, len(p)
	return best


def _usual(history: dict[str, int] | None) -> tuple[str, int, int] | None:
	"""The category chosen most, with how often, when it's at least 60% of the choices."""
	total = sum((history or {}).values())
	if total:
		category, n = max(history.items(), key=lambda kv: kv[1])
		if n / total >= 0.6:
			return category, n, total
	return None


def suggest(history: dict[str, int], plaid_category: str | None, mapping: dict[str, list[str]],
			same_amount: dict[str, int] | None = None) -> tuple[str, str] | None:
	"""(category, why) for a new line, or None when it needs a person.

	The person's own choices come first: for this payee at this exact amount (a payment app: $20 is a
	gym class, other amounts aren't), then for the payee at any amount, each when one category is
	at least 60% of the choices. Then Plaid's category, through the categories' Plaid prefixes."""
	usual = _usual(same_amount)
	if usual:
		return usual[0], f"You chose it {usual[1]} of {usual[2]} times for this payee and amount"
	usual = _usual(history)
	if usual:
		return usual[0], f"You chose it {usual[1]} of {usual[2]} times for this payee"
	found = plaid_match(plaid_category, mapping)
	if found:
		return found, f"Plaid says {plaid_category.replace('_', ' ').lower()}"
	return None


def transfer_candidates(txn: dict, others: list[dict], days: int = 5) -> list[dict]:
	"""Lines in the person's other accounts that could be the other side of `txn`: the opposite
	amount, within `days`, not already paired."""
	d = date.fromisoformat(str(txn["date"])[:10])
	return [o for o in others
			if o["account"] != txn["account"] and not o.get("transfer_pair")
			and round(float(o["amount"]) + float(txn["amount"]), 2) == 0
			and abs((date.fromisoformat(str(o["date"])[:10]) - d).days) <= days]


def check_splits(amount: float, splits: list[dict]) -> str | None:
	"""Why a split is wrong, or None. Each part has a category and the same sign as the whole, and
	the parts add up to the whole."""
	if not splits:
		return None
	if len(splits) < 2:
		return "A split needs at least two parts"
	for s in splits:
		if not s.get("category"):
			return "Every part of a split needs a category"
		if float(s.get("amount") or 0) == 0 or (float(s["amount"]) > 0) != (float(amount) > 0):
			return "Every part of a split has the same sign as the transaction, and isn't zero"
	if round(sum(float(s["amount"]) for s in splits), 2) != round(float(amount), 2):
		return f"The parts add up to {sum(float(s['amount']) for s in splits):.2f}, not {float(amount):.2f}"
	return None


# -- what a month adds up to ------------------------------------------------------------------

REFUNDS = "Refunds"


def bucket(category: str, kind: str) -> str | None:
	"""Where a category's lines count on the Money page: "income", "spending", "refunds" (they bring
	spending down), "business" (money between the person and the business: neither) or None
	(transfers between the person's own accounts, card payments: neither)."""
	if category in BUSINESS:
		return "business"
	if category == REFUNDS:
		return "refunds"
	if kind == TRANSFER:
		return None
	if kind == INCOME:
		return "income"
	return "spending"


def cash_flow(rows: list[dict]) -> dict:
	"""A month from its category totals ([{category, kind, amount}], amounts in the person's sign).

	Income is pay, interest and other income. Spent is every spending, bill and fund category, less
	refunds. Money from or to the business is shown apart and counts as neither; so do transfers
	between the person's own accounts and card payments, which only move money around."""
	out = {"income": 0.0, "spending": 0.0, "refunds": 0.0, "business_in": 0.0, "business_out": 0.0}
	for r in rows:
		amount = float(r.get("amount") or 0)
		b = bucket(r.get("category"), r.get("kind"))
		if b == "income":
			out["income"] += amount
		elif b == "spending":
			out["spending"] -= amount
		elif b == "refunds":
			out["refunds"] += amount
		elif b == "business":
			out["business_in" if amount > 0 else "business_out"] += abs(amount)
	out = {k: round(v, 2) for k, v in out.items()}
	out["spent"] = round(out["spending"] - out["refunds"], 2)
	out["net"] = round(out["income"] - out["spent"], 2)
	return out


def in_bucket(categories: list[dict], which: str) -> list[str]:
	"""The category names a Money page figure is made of: "income", "spending" (with refunds, which
	it is net of), "refunds" or "business"."""
	wanted = {"spending": {"spending", "refunds"}}.get(which, {which})
	return [c["name"] for c in categories if bucket(c["name"], c.get("kind")) in wanted]


# -- the month's budget ----------------------------------------------------------------------------
# A budget is per spending category and month (Money Budget rows: {month, category, amount,
# no_budget}). A row holds from its month on, until a later month sets the category again, so a
# budget made once carries forward. An amount of 0 is a real budget, nothing allowed: any spending
# is over it. No budget is something else: no row at all, or a row marked no_budget, which ends an
# earlier month's amount. "Spent" is what the category took on accounts on budget, split parts
# included: the same figure as the month's spending by category.

PACE_SLACK = 0.15  # a spending category is "ahead of pace" when more than 15% of its budget past where the month is


def is_month(month: str | None) -> bool:
	"""YYYY-MM."""
	return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or ""))


def budget_for(rows: list[dict], month: str) -> dict[str, dict]:
	"""Each category's budget for `month` (YYYY-MM): the latest row set in or before it, unless that
	row says no budget. {category: {"amount", "since"}}, `since` being the month that row was set; a
	category with no budget isn't in it."""
	out = {}
	for r in sorted(rows, key=lambda r: str(r["month"])):
		if str(r["month"]) <= month:
			if r.get("no_budget"):
				out.pop(r["category"], None)
			else:
				out[r["category"]] = {"amount": round(float(r.get("amount") or 0), 2), "since": str(r["month"])}
	return out


def month_pace(month: str, today: date | str) -> tuple[int, int]:
	"""(days of the month gone, days in it): all of a past month, none of a future one."""
	import calendar

	today = today if isinstance(today, date) else date.fromisoformat(str(today)[:10])
	y, m = (int(x) for x in month.split("-"))
	days = calendar.monthrange(y, m)[1]
	now = f"{today.year:04d}-{today.month:02d}"
	return (days, days) if now > month else (0, days) if now < month else (today.day, days)


def budget_status(budget: float | None, spent: float, kind: str | None, pace: float) -> str:
	"""How a category stands: "over" its budget (a $0 budget is over at the first cent),
	"unbudgeted" (spent with no budget), "ahead" (a spending category running ahead of the month:
	bills and funds come in lumps, so never them), "ok", or "none" (no budget, nothing spent)."""
	if budget is None:
		return "unbudgeted" if spent > 0.005 else "none"
	if spent > budget + 0.005:
		return "over"
	if budget > 0 and kind == SPENDING and pace < 1 and spent > budget * (pace + PACE_SLACK):
		return "ahead"
	return "ok"


def budget_month(spending: list[dict], budgets: dict[str, dict], categories: list[dict], day: int, days: int,
				 every: bool = False) -> dict:
	"""The month against its budget, from its category totals (`spending`: [{category, kind, amount}],
	the person's sign), the budgets (budget_for) and the categories ([{name, category_group, kind,
	hidden}]). Only spending categories count (bucket "spending"): spending, bills and funds.

	Rows: each spending category with a budget ($0 included) or with spending this month (`every`:
	also every other category not hidden, for the budget editor). A row's budget and left are None
	when it has no budget. Totals: budgeted, spent (all spending, as the month's spending figure),
	left (budgeted less spent: overall, so spending without a budget uses it up too), unbudgeted
	(spent in categories with no budget), over (how many categories are over their budget), held
	(how many are at $0), and the pace: `day` of `days`, and what the budget allows by now."""
	pace = day / days if days else 1.0
	took = {}
	for r in spending:
		if bucket(r.get("category"), r.get("kind")) == "spending":
			took[r["category"]] = took.get(r["category"], 0.0) - float(r.get("amount") or 0)
	rows = []
	for c in categories:
		if bucket(c["name"], c.get("kind")) != "spending":
			continue
		has = budgets.get(c["name"])
		budget = round(has["amount"], 2) if has else None
		spent = round(took.get(c["name"], 0.0), 2)
		if not (has or abs(spent) > 0.005 or (every and not c.get("hidden"))):
			continue
		rows.append({"category": c["name"], "category_group": c.get("category_group"), "kind": c.get("kind"),
					 "budget": budget, "since": has["since"] if has else None, "spent": spent,
					 "left": round(budget - spent, 2) if has else None,
					 "expected": round(budget * pace, 2) if has and c.get("kind") == SPENDING else None,
					 "status": budget_status(budget, spent, c.get("kind"), pace)})
	budgeted = round(sum(r["budget"] for r in rows if r["budget"] is not None), 2)
	spent = round(sum(took.values()), 2)
	return {"day": day, "days": days, "pace": round(pace, 4), "slack": PACE_SLACK, "rows": rows,
			"budgeted": budgeted, "spent": spent, "left": round(budgeted - spent, 2), "has_budget": bool(budgets),
			"unbudgeted": round(sum(r["spent"] for r in rows if r["budget"] is None and r["spent"] > 0), 2),
			"over": sum(1 for r in rows if r["status"] == "over"), "held": sum(1 for r in rows if r["budget"] == 0),
			"expected": round(budgeted * pace, 2)}


def round_up(amount: float) -> float:
	"""A budget amount people read at a glance: up to $5 under $100, $10 under $1,000, $50 above."""
	import math

	step = 5 if amount < 100 else 10 if amount < 1000 else 50
	return float(math.ceil(round(amount, 2) / step) * step) if amount > 0 else 0.0


def suggest_budget(months: list[float]) -> float | None:
	"""A starting budget from what a category took in past months (one amount per month, 0 for a
	month it took nothing): the median month, rounded up (round_up). None, no suggestion, for a
	category used in fewer than half the months: a one-off, not a monthly amount (and not $0, which
	would be a budget of nothing)."""
	import statistics

	used = [m for m in months if m > 0.005]
	if not months or len(used) * 2 < len(months):
		return None
	return round_up(statistics.median([max(m, 0.0) for m in months]))


# -- loans and bills from what the person pays -------------------------------------------------

# A loan's subtype at Plaid, and the category its payments usually get.
LOAN_CATEGORIES = {"mortgage": "Mortgage", "auto": "Car Payment", "student": "Student Loans"}


def pays_lender(line: dict, lender: str | None, category: str | None) -> bool:
	"""Whether a line out of the person's accounts looks like a payment to this lender: its payee
	names the lender, or it is in the loan's category."""
	if float(line.get("amount") or 0) >= 0:
		return False
	key = payee_key(lender or "")
	if key and key in (line.get("payee_key") or payee_key(line.get("payee") or "")):
		return True
	return bool(category) and line.get("category") == category


def recurring_payment(lines: list[dict], today: date | str, days: int = 100, tolerance: float = 0.02) -> dict | None:
	"""The payment the person makes every month, from their lines out ([{date, amount, account?}]):
	the newest amount paid at least twice in the last `days` days (within `tolerance`), so a one-off
	extra payment doesn't count. {amount, date, account, times} or None."""
	today = today if isinstance(today, date) else date.fromisoformat(str(today)[:10])
	recent = sorted((ln for ln in lines if float(ln.get("amount") or 0) < 0
					 and 0 <= (today - date.fromisoformat(str(ln["date"])[:10])).days <= days),
					key=lambda ln: str(ln["date"]), reverse=True)
	for ln in recent:
		amount = abs(float(ln["amount"]))
		same = [o for o in recent if abs(abs(float(o["amount"])) - amount) <= amount * tolerance]
		if len(same) >= 2 and len({str(o["date"])[:7] for o in same}) >= 2:
			return {"amount": round(amount, 2), "date": str(ln["date"])[:10], "account": ln.get("account"), "times": len(same)}
	return None


def next_month(d: date | str) -> str:
	"""The same day next month (the 31st becomes the month's last day)."""
	import calendar

	d = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
	y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
	return date(y, m, min(d.day, calendar.monthrange(y, m)[1])).isoformat()


def recurring_bills(lines: list[dict], today: date | str, days: int = 100) -> list[dict]:
	"""Bills the person pays every month, from their lines in bill categories ([{date, amount,
	payee, payee_key, category, account}]): each payee paid in at least two different months of the
	last `days` days, with its latest amount and the date it's next expected. Soonest first."""
	by = {}
	for ln in lines:
		key = ln.get("payee_key") or payee_key(ln.get("payee") or "")
		if key and float(ln.get("amount") or 0) < 0:
			by.setdefault(key, []).append(ln)
	out = []
	for key, items in by.items():
		got = recurring_payment(items, today, days, tolerance=0.25)
		if not got:
			continue
		last = max(items, key=lambda ln: str(ln["date"]))
		out.append({"payee": last.get("payee") or key, "payee_key": key, "category": last.get("category"),
					"account": last.get("account"), "amount": abs(float(last["amount"])), "last_paid": str(last["date"])[:10],
					"due": next_month(last["date"])})
	return sorted(out, key=lambda b: b["due"])


def payee_key(payee: str) -> str:
	"""Payees compared loosely: "AMAZON MKTPL*2K4" and "Amazon Mktpl*9X1" are the same."""
	words = re.findall(r"[a-z]+", (payee or "").lower())
	return " ".join(w for w in words if len(w) > 1)[:80]


def investments(accounts: list[dict], holdings: list[dict]) -> dict:
	"""The Investments view: every personal investment account with the balance its bank reports
	(the figure the overview counts), and beneath it the positions Plaid shared for it, matched by
	`plaid_account_id`. An account Plaid shares no positions for still shows, with its balance.

	`accounts`: {plaid_account_id, name, institution, mask, subtype, balance, as_of, ...};
	`holdings`: Bank Holding rows {plaid_account_id, security, ticker, quantity, price, value,
	cost_basis, gain, as_of}. `other`: the balance the positions don't add up to (cash, or prices
	read at a different time). Gain and cost basis count only the positions that have both; a cost
	basis stored as 0 is one the bank didn't give (currency columns can't hold null), so no gain."""
	by = {}
	for h in holdings:
		h = dict(h)
		if not float(h.get("cost_basis") or 0):
			h["cost_basis"] = h["gain"] = None
		by.setdefault(h.get("plaid_account_id"), []).append(h)
	held_total = sum(float(h.get("value") or 0) for h in holdings)
	out = []
	for a in accounts:
		a = dict(a)
		mine = sorted(by.get(a.pop("plaid_account_id", None)) or [], key=lambda h: -float(h.get("value") or 0))
		for h in mine:
			h.pop("plaid_account_id", None)
			h["share"] = float(h.get("value") or 0) / held_total * 100 if held_total else 0.0
		priced = [h for h in mine if h.get("gain") is not None]
		balance = round(float(a.get("balance") or 0), 2)
		held = round(sum(float(h.get("value") or 0) for h in mine), 2)
		out.append({**a, "balance": balance, "holdings": mine, "held": held,
					"gain": round(sum(float(h["gain"]) for h in priced), 2),
					"cost_basis": round(sum(float(h.get("cost_basis") or 0) for h in priced), 2),
					"other": round(balance - held, 2) if mine else None})
	out.sort(key=lambda a: -a["balance"])
	return {"accounts": out, "total": round(sum(a["balance"] for a in out), 2),
			"held": round(sum(a["held"] for a in out), 2), "gain": round(sum(a["gain"] for a in out), 2),
			"cost_basis": round(sum(a["cost_basis"] for a in out), 2)}
