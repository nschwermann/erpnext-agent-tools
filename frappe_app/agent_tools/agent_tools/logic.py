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
	# "PG&E" and "AT&T" are names; "Johnson & Johnson" is two words.
	text = re.sub(r"(?<=\w)&(?=\w)", "", (text or "").upper()).replace("&", " ")
	words = re.findall(r"[A-Z][A-Z']+", text)
	seen = []
	for w in (w.replace("'", "") for w in words):
		if len(w) >= 3 and w not in NOISE and w not in seen:
			seen.append(w)
	return seen[:6]


# -- payees ------------------------------------------------------------------------

QBO_REMARK = re.compile(r"^QBO \S+ \S+ ")  # "QBO Check 75 Hicks Hardware" -> "Hicks Hardware"


def payee_key(name: str) -> str:
	"""A payee's index key: its payee words, in order. "Chin's Gas and Oil" -> "CHINS GAS OIL"."""
	return " ".join(tokens(QBO_REMARK.sub("", (name or "").strip())))


def payee_strength(key: str, description_words: list[str]) -> float:
	"""How strongly a bank description names a payee: the share of the payee's words it contains.

	Every word present (1.0) is a match. Two of three shared words (0.67) is a partial match;
	one shared word alone ("GAS") is not evidence.
	"""
	words = key.split()
	if not words:
		return 0.0
	shared = sum(w in description_words for w in words)
	if shared == len(words):
		return 1.0
	return round(shared / len(words), 2) if shared >= 2 else 0.0


# -- the evidence score --------------------------------------------------------------
# Same evidence, same score: plain functions of what the books show. The agent can't raise
# a score, only lower its tier with a flag. Weights are hand-set (rule-v0) until calibrated.

SCORE_VERSION = "rule-v0"
FLAGS = {
	"possible_duplicate": "Hold",
	"history_looks_wrong": "Hold",
	"amount_unusual": None,
	"possibly_personal": None,
	"description_ambiguous": None,
}
TIERS = ("Bulk", "Review", "Hold")


def in_range(amount: float, amounts: list[float], slack: float = 0.25) -> bool:
	if not amounts:
		return False
	return min(amounts) * (1 - slack) <= abs(amount) <= max(amounts) * (1 + slack)


def score_categorization(uses_account: int, uses_total: int, strength: float, amount: float,
						 amounts: list[float], days_since_last: int | None) -> tuple[int, list[str]]:
	"""(score 0-100, reasons) for posting a payee's line to an account it has used `uses_account` times."""
	if uses_total == 0 or strength == 0:
		return 0, ["no history for this payee"]
	p = (uses_account + 1) / (uses_total + 2)
	reasons = [f"{uses_account} of {uses_total} past uses"]
	if strength < 1:
		p *= 0.85
		reasons.append("payee only partly matches")
	if amounts and not in_range(amount, amounts):
		p *= 0.85
		reasons.append("amount outside the usual range")
	if days_since_last is not None and days_since_last > 548:
		p *= 0.90
		reasons.append("last used over 18 months ago")
	if uses_account <= 1:
		p = min(p, 0.60)
		reasons.append("used once before")
	elif uses_total < 5:
		p = min(p, 0.85)
		reasons.append("little history")
	return round(p * 100), reasons


def score_match(reference: str, voucher_reference: str, payee_named: bool, same_amount_candidates: int,
				days_apart: int) -> tuple[int, list[str]]:
	"""(score, reasons) for matching a bank line to an existing voucher for exactly its amount."""
	ref, vref = (reference or "").strip(), (voucher_reference or "").strip()
	if ref and vref and ref == vref:
		p, reasons = 0.97, ["reference numbers match"]
	elif payee_named:
		p, reasons = 0.90, ["the description names the voucher's payee"]
	else:
		p, reasons = 0.60 / max(1, same_amount_candidates), ["same amount only"]
	if same_amount_candidates > 1:
		reasons.append(f"{same_amount_candidates} vouchers for this amount")
		p = min(p, 0.60)
	if ref and vref and ref != vref:
		p = min(p, 0.35)
		reasons.append(f"reference differs ({ref} vs {vref})")
	if days_apart > 14:
		p *= 0.90
		reasons.append(f"{days_apart} days apart")
	return round(p * 100), reasons


def score_transfer(mirrors: int, named_account: bool) -> tuple[int, list[str]]:
	"""(score, reasons) for a transfer between the company's own accounts."""
	if mirrors == 1:
		return 97, ["the other side is in the other account's statement"]
	if mirrors > 1:
		return 60, [f"{mirrors} possible other sides"]
	if named_account:
		return 80, ["the description names the other account; its statement isn't imported"]
	return 0, ["no other side and no account named"]


def tier(score: int, flags: list[str] = (), uses_total: int | None = None, bulk_min_uses: int = 10) -> str:
	"""Bulk (approve together), Review (one at a time) or Hold (a person decides). Flags only lower it."""
	t = "Bulk" if score >= 90 else "Review" if score >= 50 else "Hold"
	if t == "Bulk" and uses_total is not None and uses_total < bulk_min_uses:
		t = "Review"
	for f in flags:
		if FLAGS.get(f) == "Hold":
			return "Hold"
		t = TIERS[min(TIERS.index(t) + 1, 2)]
	return t


# -- transfers and card payments -----------------------------------------------------

CARD_PAYMENT = re.compile(r"PAYMENT THANK YOU|E-?PAYMENT|AUTOPAY|AUTO PAY|CRD PMT|CARD PMT|CREDIT CRD|ONLINE PMT|"
						  r"PAYMENT RECEIVED|CARDMEMBER|\bPMT\b", re.I)
TRANSFER = re.compile(r"\bTRANSFER\b|\bXFER\b|\bTFR\b", re.I)
ISSUERS = {"AMEX": "AMERICAN EXPRESS", "AMERICAN EXPRESS": "AMERICAN EXPRESS", "MASTERCARD": "MASTERCARD",
		   "VISA": "VISA", "DISCOVER": "DISCOVER", "CHASE": "CHASE", "CITI": "CITI", "CAPITAL ONE": "CAPITAL ONE",
		   "BARCLAY": "BARCLAY", "WELLS FARGO": "WELLS FARGO", "BANK OF AMERICA": "BANK OF AMERICA", "BOA": "BANK OF AMERICA"}


def named_accounts(description: str, accounts: dict[str, str]) -> list[str]:
	"""The company's own bank or card accounts a description names. accounts: {ledger account: its name}."""
	text = (description or "").upper()
	issuers = {canonical for alias, canonical in ISSUERS.items() if re.search(rf"\b{alias}\b", text)}
	hits = []
	for account, name in accounts.items():
		label = name.upper()
		named = re.search(rf"\b{re.escape(label)}\b", text) if len(label) >= 4 else None
		by_issuer = any(i in label or any(a in label for a, c in ISSUERS.items() if c == i) for i in issuers)
		if named or by_issuer:
			hits.append(account)
	return hits


def looks_like_transfer(description: str) -> str | None:
	"""'card payment', 'transfer', or None."""
	if CARD_PAYMENT.search(description or ""):
		return "card payment"
	if TRANSFER.search(description or ""):
		return "transfer"
	return None
