"""Pure bookkeeping logic behind proposals: no Frappe imports, so it unit-tests without a bench."""

from __future__ import annotations

import re

# Words in bank descriptions that say nothing about the payee.
NOISE = {
	"ACH", "AND", "BILL", "CARD", "CHECK", "CHECKCARD", "CO", "COM", "CORP", "DEBIT", "DEPOSIT", "FROM", "INC",
	"LLC", "LTD", "ONLINE", "PAY", "PAYMENT", "POS", "PPD", "PURCHASE", "QBO", "RECURRING", "SQ", "THE", "TST", "TO",
	"TRANSFER", "WEB", "WITHDRAWAL", "WWW",
}


class ProposalError(ValueError):
	pass


def money(x) -> float:
	return round(float(x or 0), 2)


def check_balanced(rows: list[dict]) -> None:
	if len(rows) < 2:
		raise ProposalError("A journal needs at least two lines")
	for r in rows:
		dr, cr = money(r.get("debit")), money(r.get("credit"))
		if not r.get("account"):
			raise ProposalError("Every line needs an account")
		if dr < 0 or cr < 0 or (dr and cr) or not (dr or cr):
			raise ProposalError(f"Line for {r['account']} must have either a debit or a credit, not both, and not negative")
	dr = money(sum(money(r.get("debit")) for r in rows))
	cr = money(sum(money(r.get("credit")) for r in rows))
	if dr != cr:
		raise ProposalError(f"Debits {dr:,.2f} and credits {cr:,.2f} don't balance")


def splits_from(payload: dict) -> list[dict]:
	"""A categorization names one account, or `splits` across several."""
	if payload.get("splits"):
		return [dict(s) for s in payload["splits"]]
	if payload.get("account"):
		return [{k: payload[k] for k in ("account", "party_type", "party", "user_remark") if payload.get(k)}]
	raise ProposalError("Give an `account`, or `splits` of {account, amount}")


def bank_entry_rows(txn: dict, bank_gl: str, splits: list[dict]) -> list[dict]:
	"""The bank line first, then the categorized lines: the shape ERPNext's bank entry dialog sends."""
	amount = money(txn.get("unallocated_amount"))
	if amount <= 0:
		raise ProposalError("This bank transaction is already fully reconciled")
	withdrawal = money(txn.get("withdrawal")) > 0
	if len(splits) == 1 and not splits[0].get("amount"):
		splits[0]["amount"] = amount
	total = money(sum(money(s.get("amount")) for s in splits))
	if total != amount:
		raise ProposalError(f"Splits total {total:,.2f} but the transaction has {amount:,.2f} unreconciled")
	bank_side, other_side = ("credit", "debit") if withdrawal else ("debit", "credit")
	rows = [{"account": bank_gl, "bank_account": txn.get("bank_account"), bank_side: amount, other_side: 0}]
	for s in splits:
		if not s.get("account"):
			raise ProposalError("Every split needs an account")
		row = {"account": s["account"], other_side: money(s["amount"]), bank_side: 0}
		for k in ("party_type", "party", "user_remark", "cost_center"):
			if s.get(k):
				row[k] = s[k]
		if bool(row.get("party_type")) != bool(row.get("party")):
			raise ProposalError("Give both `party_type` and `party`, or neither")
		rows.append(row)
	check_balanced(rows)
	return rows


def describe_rows(rows: list[dict]) -> str:
	width = max(len(r["account"]) for r in rows)
	lines = []
	for r in rows:
		dr, cr = money(r.get("debit")), money(r.get("credit"))
		side = f"Dr {dr:>12,.2f}" if dr else f"Cr {cr:>12,.2f}"
		party = f"  ({r['party_type']}: {r['party']})" if r.get("party") else ""
		lines.append(f"  {r['account']:<{width}}  {side}{party}")
	return "\n".join(lines)


def describe_bank_transaction(txn: dict) -> str:
	withdrawal = money(txn.get("withdrawal")) > 0
	amount = money(txn.get("withdrawal") if withdrawal else txn.get("deposit"))
	kind = "Withdrawal" if withdrawal else "Deposit"
	return f"{kind} of {amount:,.2f} on {txn.get('date')}: {txn.get('description') or '(no description)'}"


def tokens(text: str) -> list[str]:
	"""The payee words in a bank description: "POS DEBIT CHIN'S GAS #4471" -> CHINS, GAS."""
	words = re.findall(r"[A-Z][A-Z']+", (text or "").upper().replace("&", " "))
	seen = []
	for w in (w.replace("'", "") for w in words):
		if len(w) >= 3 and w not in NOISE and w not in seen:
			seen.append(w)
	return seen[:6]
