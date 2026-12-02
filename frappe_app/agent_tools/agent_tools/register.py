"""The bank register and the transaction view, without the database: what QuickBooks would call a
transaction, who it was with, where it stands against the bank, and the register's running balance.
Pure, no frappe, so the rules are tested without a bench (tests/test_register.py). `banking.py`
reads the books and calls these.

A register row is either an entry in the books (a voucher posted to the account) or a bank line
nothing in the books accounts for yet. Amounts are the account's debit minus credit: money in for a
bank account, a payment or refund for a card. Spent is a credit to the account, received a debit,
the same for both.
"""

from __future__ import annotations

import re

# Where a register row stands against the bank.
RECONCILED = "reconciled"      # in the books and on a bank line that is fully reconciled
MATCHED = "matched"            # in the books, tied to a bank line only in part, or cleared by hand
UNMATCHED = "unmatched"        # in the books after the feed began, and on no bank line
RECORDED = "recorded"          # in the books before the account's bank lines begin
PENDING = "pending"            # a bank line an agent proposal (waiting for review) would post
NEEDS_PERSON = "needs_person"  # a bank line the rules engine or a reviewer handed to a person
TO_REVIEW = "to_review"        # a bank line nobody has decided yet

BOOKS = (RECONCILED, MATCHED, UNMATCHED, RECORDED)
BANK = (PENDING, NEEDS_PERSON, TO_REVIEW)
STATUSES = BOOKS + BANK

# QuickBooks' names for what the migration recorded, by the entity in `qbo_ref` (`<entity>:<Id>`).
QBO_ENTITIES = {
	"Deposit": "Deposit", "JournalEntry": "Journal Entry", "SalesReceipt": "Sales Receipt",
	"RefundReceipt": "Refund Receipt", "Payment": "Payment", "PaymentApply": "Payment",
	"BillPayment": "Bill Payment", "Invoice": "Invoice", "CreditMemo": "Credit Memo", "Bill": "Bill",
	"VendorCredit": "Vendor Credit", "Residual": "Adjustment",
}
# A QBO purchase is one entity with three faces, told apart by its payment type.
PAYMENT_TYPES = {"Check": "Check", "Cash": "Expense", "CreditCard": "Credit Card Expense"}

# The remark the migration writes on a journal entry: "QBO <kind> <number> [<payee>][: <memo>]".
# Only these kinds carry a payee after the number.
WITH_PAYEE = ("Check", "Cash", "CreditCard", "Purchase", "SalesReceipt", "RefundReceipt")
KNOWN_KINDS = sorted(WITH_PAYEE + ("Deposit", "Transfer", "Journal Entry", "Payment", "Bill Payment", "Invoice",
								   "CreditMemo", "Credit Memo", "Bill", "VendorCredit", "Vendor Credit"),
					 key=len, reverse=True)
FROM_REPORT = " (from journal report)"


def parse_remark(remark: str | None) -> dict:
	"""{kind, number, payee, memo} from a migrated entry's remark; anything else is all memo."""
	text = (remark or "").strip()
	out = {"kind": None, "number": None, "payee": None, "memo": None}
	if not text.startswith("QBO "):
		out["memo"] = text or None
		return out
	head, _, memo = text[4:].partition(": ")
	head = head.replace(FROM_REPORT, "").strip()
	out["memo"] = memo.strip() or None
	kind = next((k for k in KNOWN_KINDS if head == k or head.startswith(k + " ")), None)
	if not kind:  # a journal-report label, which may have spaces: "Sales Tax Payment 123"
		words = head.split()
		if words and any(c.isdigit() for c in words[-1]):
			out["kind"], out["number"] = " ".join(words[:-1]) or None, words[-1]
		else:
			out["kind"] = head or None
		return out
	rest = head[len(kind):].strip()
	number, _, payee = rest.partition(" ")
	out["kind"], out["number"] = kind, number or None
	if kind in WITH_PAYEE:
		out["payee"] = payee.strip() or None
	elif payee.strip():
		out["memo"] = " ".join(x for x in (payee.strip(), out["memo"]) if x)
	return out


def clean_memo(*texts) -> str | None:
	"""Line memos as one string: blank lines, ERPNext's "Reference #..." lines and repeats left out."""
	seen = []
	for text in texts:
		for line in (text or "").splitlines():
			line = line.strip()
			if line and not line.startswith("Reference #") and line != "No Remarks" and line not in seen:
				seen.append(line)
	return "; ".join(seen) or None


def doc_number(value: str | None) -> str | None:
	"""A check or reference number worth showing. Reconciling a bank line copies its description into
	the reference ("ACH CREDIT PAYMENT"); a real number has a digit and is short."""
	value = (value or "").strip()
	return value if value and len(value) <= 24 and any(c.isdigit() for c in value) else None


def is_bank(row: dict) -> bool:
	return row.get("account_type") in ("Bank", "Cash")


def is_card(row: dict) -> bool:
	"""A bank-type account that is owed rather than held: a credit card."""
	return is_bank(row) and row.get("root_type") == "Liability"


def _by_account(rows) -> dict[str, dict]:
	"""Rows summed per account: {account: {**row, amount}}."""
	out: dict[str, dict] = {}
	for r in rows:
		got = out.setdefault(r["account"], {**r, "amount": 0.0})
		got["amount"] = round(got["amount"] + float(r.get("amount") or 0), 2)
	return out


def transfer_kind(rows) -> str:
	"""Between two bank accounts: a credit card payment when money moves from cash to a card."""
	accounts = _by_account(r for r in rows if is_bank(r)).values()
	into = [a for a in accounts if a["amount"] > 0]
	out_of = [a for a in accounts if a["amount"] < 0]
	if into and out_of and all(is_card(a) for a in into) and not any(is_card(a) for a in out_of):
		return "Credit Card Payment"
	return "Transfer"


def kind_of(voucher_type: str, qbo_ref: str | None = None, remark: str | None = None, rows=(),
			payment_type: str | None = None, party_type: str | None = None, is_return: bool = False) -> str:
	"""What QuickBooks would call this transaction.

	`rows` are its ledger rows: {account, root_type, account_type, amount (debit - credit)}. A
	migrated entry says what it was in `qbo_ref` and its remark; anything else is read from the
	accounts it moves money between."""
	rows = list(rows)
	entity, _, rest = (qbo_ref or "").partition(":")
	if entity == "Purchase":
		kind = PAYMENT_TYPES.get(parse_remark(remark)["kind"], "Expense")
		bank = [a for a in _by_account(r for r in rows if is_bank(r)).values()]
		if kind == "Credit Card Expense" and bank and bank[0]["amount"] > 0:
			return "Credit Card Credit"
		return kind
	if entity == "GL" and rest:
		return rest.split(":")[0]  # QBO's own label, from its journal report
	if entity == "Transfer":
		return transfer_kind(rows)
	if entity in QBO_ENTITIES:
		return QBO_ENTITIES[entity]
	if voucher_type == "Sales Invoice":
		return "Credit Memo" if is_return else "Invoice"
	if voucher_type == "Purchase Invoice":
		return "Vendor Credit" if is_return else "Bill"
	if voucher_type == "Payment Entry":
		if payment_type == "Internal Transfer":
			return transfer_kind(rows)
		if payment_type == "Receive":
			return "Payment" if party_type in (None, "", "Customer") else "Refund Received"
		return "Bill Payment" if party_type in (None, "", "Supplier") else "Payment Made"
	if voucher_type == "Journal Entry":
		accounts = _by_account(rows)
		banks = [a for a in accounts.values() if is_bank(a)]
		others = [a for a in accounts.values() if not is_bank(a)]
		if len(banks) >= 2 and not others:
			return transfer_kind(rows)
		if len(banks) == 1 and others:
			bank = banks[0]
			if bank["amount"] < 0:
				return "Credit Card Expense" if is_card(bank) else "Expense"
			return "Credit Card Credit" if is_card(bank) else "Deposit"
		return "Journal Entry"
	return voucher_type


def books_status(line_statuses, cleared: bool = False, posting_date=None, feed_start=None) -> str:
	"""Where an entry in the books stands against the bank.

	`line_statuses`: the status of each bank line it is tied to (Bank Transaction Payments)."""
	line_statuses = [s for s in line_statuses if s]
	if line_statuses:
		return RECONCILED if all(s == "Reconciled" for s in line_statuses) else MATCHED
	if cleared:
		return MATCHED
	if feed_start and posting_date and str(posting_date) >= str(feed_start):
		return UNMATCHED
	return RECORDED


def line_status(queue_state: str | None, pending: bool) -> str:
	"""Where a bank line nothing in the books accounts for stands."""
	if pending:
		return PENDING
	if queue_state == "Needs Person":
		return NEEDS_PERSON
	return TO_REVIEW


def spent_received(amount: float) -> tuple[float | None, float | None]:
	"""(spent, received) for an amount in the account's debit-minus-credit terms."""
	amount = round(float(amount or 0), 2)
	return (-amount or None, None) if amount < 0 else (None, amount or None)


def with_balances(rows: list[dict], opening: float, liability: bool) -> float:
	"""Set `balance` on each books row, oldest first, after that row; bank-only rows get None.
	A card's balance is what is owed. Returns the closing balance."""
	balance = round(-opening if liability else opening, 2)
	for r in rows:
		if r.get("in_books"):
			amount = float(r.get("amount") or 0)
			balance = round(balance + (-amount if liability else amount), 2)
			r["balance"] = balance
		else:
			r["balance"] = None
	return balance


def order(rows: list[dict]) -> list[dict]:
	"""Oldest first: by date, books rows before bank lines on the same day, then as entered."""
	return sorted(rows, key=lambda r: (str(r["date"]), 0 if r.get("in_books") else 1, str(r.get("seq") or "")))


_AMOUNT = re.compile(r"^-?\$?[\d,]+(\.\d{1,2})?$")


def matches(row: dict, search: str | None) -> bool:
	"""Whether a register row matches every word of a search: payee, category, memo, kind, number,
	voucher, or an amount ("42.50", "$1,200")."""
	words = (search or "").lower().split()
	if not words:
		return True
	text = " ".join(str(row.get(k) or "") for k in ("payee", "category", "memo", "kind", "number", "voucher_no",
												   "bank_line", "description")).lower()
	amounts = {f"{v:.2f}" for v in (row.get("spent"), row.get("received")) if v}
	for w in words:
		if _AMOUNT.match(w):
			value = w.replace("$", "").replace(",", "").lstrip("-")
			if f"{float(value):.2f}" in amounts:
				continue
		if w not in text:
			return False
	return True


def wanted(row: dict, status: str | None) -> bool:
	"""The status filter: one status, "books" (every entry in the books), "bank" (every bank line
	not in the books yet) or "open" (anything not reconciled)."""
	if not status or status == "all":
		return True
	if status == "books":
		return row["status"] in BOOKS
	if status == "bank":
		return row["status"] in BANK
	if status == "open":
		return row["status"] not in (RECONCILED, RECORDED)
	return row["status"] == status
