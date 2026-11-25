"""What each proposal type checks when proposed, and does when approved.

`prepare` runs as the agent, when the proposal is created: it validates the payload and returns
the preview a person approves. `apply` runs as the approver, through ERPNext's own APIs and with
the approver's permissions, so approval can never do more than that person could do by hand.
"""

import json

import frappe
from frappe import _

from agent_tools import logic

EXECUTORS = {}


def executor(proposal_type):
	def register(cls):
		EXECUTORS[proposal_type] = cls()
		return cls

	return register


def get(proposal_type):
	if proposal_type not in EXECUTORS:
		frappe.throw(_("Unknown proposal type {0}").format(proposal_type))
	return EXECUTORS[proposal_type]


def fail(message):
	frappe.throw(message, title=_("Invalid proposal"))


def bank_transaction(doc, name):
	txn = frappe.db.get_value(
		"Bank Transaction", name,
		["name", "docstatus", "date", "deposit", "withdrawal", "unallocated_amount", "bank_account",
		 "description", "reference_number", "company"],
		as_dict=True,
	)
	if not txn or txn.docstatus != 1:
		fail(_("Bank Transaction {0} doesn't exist or isn't submitted").format(name))
	bank = frappe.db.get_value("Bank Account", txn.bank_account, ["account", "is_credit_card"], as_dict=True)
	if not bank or not bank.account:
		fail(_("Bank Account {0} has no ledger account").format(txn.bank_account))
	doc.bank_transaction, doc.company = txn.name, txn.company
	return txn, bank


def check_account(account, company):
	acc = frappe.db.get_value("Account", account, ["company", "is_group", "disabled"], as_dict=True)
	if not acc or acc.company != company:
		fail(_("Account {0} doesn't exist in {1}").format(account, company))
	if acc.is_group or acc.disabled:
		fail(_("Account {0} is a group or disabled; post to a leaf account").format(account))


def check_party(row):
	if row.get("party") and not frappe.db.exists(row["party_type"], row["party"]):
		fail(_("{0} {1} doesn't exist").format(row["party_type"], row["party"]))


def guard(fn):
	"""Turn bookkeeping errors from logic.py into Frappe validation errors."""
	try:
		return fn()
	except logic.ProposalError as e:
		fail(str(e))


@executor("Categorize Bank Transaction")
class Categorize:
	"""payload: {bank_transaction, account, party_type?, party?, user_remark?} or {bank_transaction, splits: [...]}"""

	def rows(self, doc, payload):
		txn, bank = bank_transaction(doc, payload.get("bank_transaction"))
		rows = guard(lambda: logic.bank_entry_rows(txn, bank.account, logic.splits_from(payload)))
		for row in rows[1:]:
			check_account(row["account"], txn.company)
			check_party(row)
		return txn, bank, rows

	def prepare(self, doc, payload):
		txn, _bank, rows = self.rows(doc, payload)
		return (f"Create a bank entry and reconcile it.\n{logic.describe_bank_transaction(txn)}\n\n"
				f"{logic.describe_rows(rows)}")

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			create_bank_entry_and_reconcile,
		)

		txn, bank, rows = self.rows(doc, payload)
		result = create_bank_entry_and_reconcile(
			bank_transaction_name=txn.name,
			cheque_date=txn.date,
			posting_date=txn.date,
			cheque_no=(txn.reference_number or txn.description or txn.name)[:140],
			entries=rows,
			user_remark=payload.get("user_remark") or txn.description,
			voucher_type="Credit Card Entry" if bank.is_credit_card else "Bank Entry",
		)
		return "Journal Entry", result["journal_entry"].name


@executor("Match Bank Transaction")
class Match:
	"""payload: {bank_transaction, vouchers: [{payment_doctype, payment_name, amount}]}"""

	def check(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			get_reconcilable_doctypes,
		)

		txn, _bank = bank_transaction(doc, payload.get("bank_transaction"))
		vouchers = payload.get("vouchers") or []
		if not vouchers:
			fail(_("Name at least one voucher to match"))
		allowed = get_reconcilable_doctypes()
		for v in vouchers:
			if v.get("payment_doctype") not in allowed:
				fail(_("{0} can't be matched to a bank transaction").format(v.get("payment_doctype")))
			if frappe.db.get_value(v["payment_doctype"], v.get("payment_name"), "docstatus") != 1:
				fail(_("{0} {1} doesn't exist or isn't submitted").format(v["payment_doctype"], v.get("payment_name")))
		total = logic.money(sum(logic.money(v.get("amount")) for v in vouchers))
		if total > logic.money(txn.unallocated_amount):
			fail(_("Vouchers total {0} but only {1} is unreconciled").format(total, txn.unallocated_amount))
		return txn, vouchers

	def prepare(self, doc, payload):
		txn, vouchers = self.check(doc, payload)
		lines = "\n".join(f"  {v['payment_doctype']} {v['payment_name']}  {logic.money(v['amount']):,.2f}" for v in vouchers)
		return f"Reconcile against existing vouchers.\n{logic.describe_bank_transaction(txn)}\n\n{lines}"

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers

		txn, vouchers = self.check(doc, payload)
		reconcile_vouchers(txn.name, json.dumps(vouchers))
		return "Bank Transaction", txn.name


@executor("Internal Transfer")
class Transfer:
	"""payload: {bank_transaction, other_account, mirror_transaction?}"""

	def check(self, doc, payload):
		txn, bank = bank_transaction(doc, payload.get("bank_transaction"))
		other = payload.get("other_account")
		check_account(other or "", txn.company)
		if other == bank.account:
			fail(_("A transfer needs two different accounts"))
		return txn, bank, other

	def prepare(self, doc, payload):
		txn, bank, other = self.check(doc, payload)
		withdrawal = logic.money(txn.withdrawal) > 0
		src, dst = (bank.account, other) if withdrawal else (other, bank.account)
		mirror = f"\nAlso reconciles {payload['mirror_transaction']}." if payload.get("mirror_transaction") else ""
		return (f"Internal transfer of {logic.money(txn.unallocated_amount):,.2f} from {src} to {dst}.\n"
				f"{logic.describe_bank_transaction(txn)}{mirror}")

	def apply(self, doc, payload):
		from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
			create_internal_transfer,
		)

		txn, _bank, other = self.check(doc, payload)
		result = create_internal_transfer(
			bank_transaction_name=txn.name,
			posting_date=txn.date,
			reference_date=txn.date,
			reference_no=(txn.reference_number or txn.description or txn.name)[:140],
			paid_from=other,
			paid_to=other,
			mirror_transaction_name=payload.get("mirror_transaction"),
		)
		return "Payment Entry", result["payment_entry"].name


@executor("Journal Entry")
class Journal:
	"""payload: {company, posting_date, user_remark?, accounts: [{account, debit|credit, party_type?, party?}]}"""

	def check(self, doc, payload):
		company = payload.get("company") or doc.company
		if not company or not payload.get("posting_date"):
			fail(_("A journal entry needs a company and a posting_date"))
		rows = [dict(r) for r in payload.get("accounts") or []]
		guard(lambda: logic.check_balanced(rows))
		for r in rows:
			check_account(r["account"], company)
			check_party(r)
		doc.company = company
		return company, rows

	def prepare(self, doc, payload):
		_company, rows = self.check(doc, payload)
		remark = f"\n{payload['user_remark']}" if payload.get("user_remark") else ""
		return f"Journal entry on {payload['posting_date']}.{remark}\n\n{logic.describe_rows(rows)}"

	def apply(self, doc, payload):
		from erpnext.accounts.utils import get_company_default

		company, rows = self.check(doc, payload)
		cost_center = get_company_default(company, "cost_center")
		je = frappe.get_doc({
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": company,
			"posting_date": payload["posting_date"],
			"user_remark": payload.get("user_remark"),
			"accounts": [
				{
					"account": r["account"],
					"debit_in_account_currency": logic.money(r.get("debit")),
					"credit_in_account_currency": logic.money(r.get("credit")),
					"party_type": r.get("party_type"),
					"party": r.get("party"),
					"cost_center": r.get("cost_center") or cost_center,
				}
				for r in rows
			],
		})
		je.insert()
		je.submit()
		return "Journal Entry", je.name


RULE_FIELDS = ("rule_name", "transaction_type", "min_amount", "max_amount", "rule_description", "classify_as",
			   "account", "party_type", "party", "priority", "company", "bank_entry_type")


@executor("Bank Transaction Rule")
class Rule:
	"""payload: Bank Transaction Rule fields, with description_rules: [{check, value}] and optional accounts."""

	def build(self, doc, payload):
		unknown = set(payload) - set(RULE_FIELDS) - {"description_rules", "accounts"}
		if unknown:
			fail(_("Unknown fields for a bank rule: {0}").format(", ".join(sorted(unknown))))
		rule = {k: payload[k] for k in RULE_FIELDS if payload.get(k) not in (None, "")}
		rule.setdefault("company", doc.company)
		rule.setdefault("priority", 10)
		rule.setdefault("transaction_type", "Any")
		rule.setdefault("classify_as", "Bank Entry")
		for k in ("rule_name", "company"):
			if not rule.get(k):
				fail(_("A bank rule needs {0}").format(k))
		conditions = payload.get("description_rules") or []
		if not conditions:
			fail(_("A bank rule needs at least one description condition"))
		if rule.get("account"):
			check_account(rule["account"], rule["company"])
		doc.company = rule["company"]
		return {"doctype": "Bank Transaction Rule", **rule, "description_rules": conditions,
				"accounts": payload.get("accounts") or []}

	def prepare(self, doc, payload):
		rule = self.build(doc, payload)
		when = " and ".join(f"description {c['check'].lower()} \"{c['value']}\"" for c in rule["description_rules"])
		target = rule.get("account") or ", ".join(a["account"] for a in rule["accounts"]) or "(no account)"
		party = f", party {rule['party_type']}: {rule['party']}" if rule.get("party") else ""
		return (f"New bank rule \"{rule['rule_name']}\" (priority {rule['priority']}).\n"
				f"When a {rule['transaction_type'].lower()} transaction's {when},\n"
				f"classify it as {rule['classify_as']} to {target}{party}.")

	def apply(self, doc, payload):
		rule = frappe.get_doc(self.build(doc, payload)).insert()
		return "Bank Transaction Rule", rule.name


PARTY_FIELDS = {
	"Customer": ("customer_name", "customer_type", "customer_group", "territory", "email_id", "tax_id"),
	"Supplier": ("supplier_name", "supplier_type", "supplier_group", "email_id", "tax_id"),
}


class Party:
	doctype = None

	def build(self, payload):
		fields = PARTY_FIELDS[self.doctype]
		unknown = set(payload) - set(fields)
		if unknown:
			fail(_("Unknown fields for a {0}: {1}").format(self.doctype, ", ".join(sorted(unknown))))
		name = payload.get(fields[0])
		if not name:
			fail(_("A {0} needs {1}").format(self.doctype, fields[0]))
		if frappe.db.exists(self.doctype, {fields[0]: name}):
			fail(_("{0} {1} already exists").format(self.doctype, name))
		return {"doctype": self.doctype, **payload}

	def prepare(self, doc, payload):
		party = self.build(payload)
		details = ", ".join(f"{k}: {v}" for k, v in party.items() if k != "doctype")
		return f"New {self.doctype}. {details}"

	def apply(self, doc, payload):
		party = frappe.get_doc(self.build(payload)).insert()
		return self.doctype, party.name


@executor("Customer")
class NewCustomer(Party):
	doctype = "Customer"


@executor("Supplier")
class NewSupplier(Party):
	doctype = "Supplier"
