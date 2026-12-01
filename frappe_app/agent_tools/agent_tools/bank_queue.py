"""The bank queue: every submitted bank line is in exactly one state, and none is ever skipped.

A line's state is stored on the Bank Transaction itself, in the `agent_queue_state` custom field:

- Not Examined: new, or sent back to the engine (an approval only partly reconciled it);
- Proposed: an open (Pending) Agent Proposal covers it;
- Needs Person: the engine couldn't decide, or a reviewer rejected its proposal (`agent_queue_reason` says why);
- Reconciled: ERPNext reconciled it.

How lines move:
- Submitting a Bank Transaction queues a sweep in the background (`on_bank_transaction_submit`).
- Filing, rejecting or applying a proposal recomputes the state of its lines from the facts (`refresh`).
- A sweep (`sweep`, every 15 minutes and after every import) examines every Not Examined line,
  oldest first, in batches, until none remain. `engine.run` (MCP `run_rules`, `eat agent rules`)
  examines one bounded batch the same way.
- `health` independently counts unreconciled lines whose state isn't backed by the facts. It must be 0.

A line is examined under a row lock (SELECT ... FOR UPDATE) and committed on its own, so two
sweeps, a sweep and `run_rules`, or a rerun never file twice: the second one finds the line
already Proposed or Needs Person and leaves it.

Nothing here runs on its own unless the site opts in with `agent_tools_queue_enabled` in its
site config (see `enabled`). Sites that haven't been migrated since this was added have no
`agent_queue_state` column: on those the hooks and jobs do nothing, and the engine refuses to run
until `bench migrate`.
"""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime, time_diff_in_seconds

from agent_tools import logic
from agent_tools.logic import NEEDS_PERSON, NOT_EXAMINED, PROPOSED, RECONCILED

FIELD, REASON = "agent_queue_state", "agent_queue_reason"
ENGINE_USER = "rules-engine@agent-tools.localhost"
BATCH = 200            # lines per batch in the background sweep
MAX_BATCH = 5000       # most lines one run_rules call examines
JOB_ID = "agent_tools_bank_queue_sweep"
DIRTY = "agent_tools_bank_queue_dirty"
SWEEP_TIMEOUT = 6 * 3600


def installed() -> bool:
	return frappe.db.has_column("Bank Transaction", FIELD)


def enabled() -> bool:
	"""Whether this site runs the queue in the background: the import hook and the 15-minute sweep.

	Opt in per site with `bench --site <site> set-config agent_tools_queue_enabled 1` (and migrate).
	Without it, nothing here acts on its own: a site with proposals under review keeps exactly
	what it has until someone runs the engine. The config check comes first, so a site that
	hasn't opted in never touches the database here."""
	return bool(cint(frappe.conf.get("agent_tools_queue_enabled"))) and installed()  # "0" is off too


def require_installed():
	if not installed():
		frappe.throw(_("The bank queue isn't set up on this site yet: run bench migrate."))


# -- state ------------------------------------------------------------------------------


def set_state(names, state: str, reason: str | None = None):
	"""Label lines. Raw SQL: it doesn't touch `modified`, and it isn't a ledger write."""
	names = [n for n in names if n]
	if not names:
		return
	frappe.db.sql(
		f"UPDATE `tabBank Transaction` SET `{FIELD}` = %(state)s, `{REASON}` = %(reason)s WHERE name IN %(names)s",
		{"state": state, "reason": (reason or "")[:1000] or None, "names": tuple(names)})


def pending_for(names) -> dict[str, str]:
	from agent_tools.tools import open_proposals

	return open_proposals([n for n in names if n])


def last_review(name: str) -> dict | None:
	"""The most recently reviewed (not Pending) proposal that covers a line."""
	found = []
	for field in ("bank_transaction", "other_bank_transaction"):
		found += frappe.db.sql(
			f"""SELECT name, status, reviewed_by, review_note, error, modified FROM `tabAgent Proposal`
				WHERE `{field}` = %s AND status != 'Pending' ORDER BY modified DESC LIMIT 1""", name, as_dict=True)
	return max(found, key=lambda p: p.modified) if found else None


def review_reason(p) -> str:
	if p.status == "Rejected":
		note = f": {p.review_note}" if p.review_note else ""
		return f"{p.name} was rejected by {p.reviewed_by or 'a reviewer'}{note}"
	return f"{p.name} failed on approval: {p.error or 'no error recorded'}"


def refresh(names):
	"""Recompute each line's state from the facts and store it if it changed."""
	if not installed():
		return
	names = [n for n in dict.fromkeys(names) if n]
	if not names:
		return
	rows = frappe.db.sql(f"SELECT name, docstatus, status, `{FIELD}` AS state FROM `tabBank Transaction` WHERE name IN %s",
						 (tuple(names),), as_dict=True)
	pending = pending_for(names)
	requeued = False
	for r in rows:
		if r.docstatus != 1:
			continue
		review = None if r.name in pending or r.status != "Unreconciled" else last_review(r.name)
		state = logic.next_state(r.status, r.name in pending, r.state, review.status if review else None)
		if state == NEEDS_PERSON and review and review.status in ("Rejected", "Failed"):
			set_state([r.name], state, review_reason(review))
		elif state != r.state:
			set_state([r.name], state)
			requeued |= state == NOT_EXAMINED
	if requeued:
		kick()


# -- hooks ------------------------------------------------------------------------------


def on_bank_transaction_submit(doc, method=None):
	if not enabled():
		return
	if doc.status != "Unreconciled":
		set_state([doc.name], RECONCILED)
		return
	kick()


def on_bank_transaction_update(doc, method=None):
	"""A reconciliation, or an unreconciliation, through ERPNext or an approved proposal."""
	if enabled():
		refresh([doc.name])


def on_proposal_change(doc):
	if doc.bank_transaction or doc.other_bank_transaction:
		refresh([doc.bank_transaction, doc.other_bank_transaction])


def scheduled():
	"""Every 15 minutes: the backstop, in case a sweep was missed or a worker was down."""
	if enabled():
		enqueue_sweep()


# -- the sweep ----------------------------------------------------------------------------


def kick():
	"""Queue a sweep once this transaction commits, so it sees the lines just written."""
	if frappe.flags.agent_tools_no_kick or getattr(frappe.local, "agent_tools_kick", False) or not enabled():
		return
	frappe.local.agent_tools_kick = True

	def after_commit():
		frappe.local.agent_tools_kick = False
		mark_dirty()
		enqueue_sweep()

	def after_rollback():
		frappe.local.agent_tools_kick = False

	frappe.db.after_commit.add(after_commit)
	frappe.db.after_rollback.add(after_rollback)


def mark_dirty():
	frappe.cache.set_value(DIRTY, 1)


def take_dirty() -> bool:
	"""Whether lines were queued since the last call; clears the mark."""
	was = bool(frappe.cache.get_value(DIRTY))
	if was:
		frappe.cache.delete_value(DIRTY)
	return was


def sweep_job_status() -> str | None:
	from frappe.utils.background_jobs import get_job_status

	status = get_job_status(JOB_ID)
	return str(status.value if hasattr(status, "value") else status) if status else None


def enqueue_sweep():
	"""One sweep job per site at a time; a sweep already queued or running picks up new lines itself."""
	if not enabled():
		return
	frappe.enqueue("agent_tools.bank_queue.sweep", queue="long", timeout=SWEEP_TIMEOUT, job_id=JOB_ID, deduplicate=True)


def lock_name() -> str:
	return f"agent_tools_sweep_{frappe.conf.db_name}"[:64]


def where(bank_account: str | None = None, companies: tuple | None = None, alias: str = "") -> tuple[str, dict]:
	"""The SQL condition (and its params) for lines in one bank account and in the given companies.
	`companies=None` is every company: the background sweep. Agent-facing reads pass `scope.sql_list()`."""
	cond, params = "", {}
	if bank_account:
		cond += f" AND {alias}bank_account = %(ba)s"
		params["ba"] = bank_account
	if companies is not None:
		cond += f" AND {alias}company IN %(cos)s"
		params["cos"] = tuple(companies) or ("",)
	return cond, params


def fetch_page(after, limit: int, bank_account: str | None = None, companies: tuple | None = None) -> list[tuple]:
	"""Not Examined lines after the (date, name) cursor, oldest first. Keyset pagination: a page
	is the same however many lines before it are Proposed or Needs Person."""
	cond, params = where(bank_account, companies)
	params.update(state=NOT_EXAMINED, limit=cint(limit))
	if after:
		cond += " AND date >= %(d)s AND (date > %(d)s OR name > %(n)s)"
		params.update(d=after[0], n=after[1])
	rows = frappe.db.sql(
		f"""SELECT name, date FROM `tabBank Transaction` WHERE `{FIELD}` = %(state)s AND docstatus = 1 {cond}
			ORDER BY date, name LIMIT %(limit)s""", params, as_dict=True)
	return [((r.date, r.name), r.name) for r in rows]


def normalize():
	"""Give a state to any line without one, and correct labels the facts contradict."""
	frappe.db.sql(f"UPDATE `tabBank Transaction` SET `{FIELD}` = %s WHERE `{FIELD}` IS NULL OR `{FIELD}` = ''", NOT_EXAMINED)
	refresh([r.name for r in mislabeled(limit=100000)])
	frappe.db.commit()


def sweep(bank_account: str | None = None, batch: int = BATCH) -> dict:
	"""Examine every Not Examined line until none remain (the background job). Safe to run twice:
	a second sweep at the same time returns at once, and lines are claimed one at a time anyway."""
	from agent_tools import engine

	if not installed():
		return {"skipped": "not migrated"}
	if not enabled():
		return {"skipped": "agent_tools_queue_enabled is off for this site"}
	if not frappe.db.sql("SELECT GET_LOCK(%s, 0)", lock_name())[0][0]:
		return {"busy": True}
	user = frappe.session.user
	try:
		if frappe.db.exists("User", ENGINE_USER):
			frappe.set_user(ENGINE_USER)
		normalize()
		ctx = engine.Context()
		started = now_datetime()

		def fetch(after, limit):
			ctx.reset()
			return fetch_page(after, limit, bank_account)

		totals = logic.drain(fetch, lambda name: engine.examine(name, ctx), batch=cint(batch) or BATCH, dirty=take_dirty)
		totals["seconds"] = round(time_diff_in_seconds(now_datetime(), started), 1)
		frappe.logger("agent_tools").info({"bank_queue_sweep": totals})
		return totals
	finally:
		frappe.db.sql("SELECT RELEASE_LOCK(%s)", lock_name())
		frappe.set_user(user)


# -- reads: the independent check, and the agent's paged lists ---------------------------------


def mislabeled(bank_account: str | None = None, limit: int = 1000, companies: tuple | None = None) -> list:
	"""Unreconciled lines whose label the facts don't back: Proposed with no open proposal,
	Reconciled while still unreconciled, or no label at all."""
	cond, params = where(bank_account, companies, "bt.")
	params["limit"] = cint(limit)
	return frappe.db.sql(
		f"""SELECT bt.name, bt.creation FROM `tabBank Transaction` bt
			WHERE bt.docstatus = 1 AND bt.status = 'Unreconciled' {cond}
			AND (bt.`{FIELD}` IS NULL OR bt.`{FIELD}` NOT IN ('{NOT_EXAMINED}', '{PROPOSED}', '{NEEDS_PERSON}')
				OR (bt.`{FIELD}` = '{PROPOSED}'
					AND NOT EXISTS (SELECT 1 FROM `tabAgent Proposal` p WHERE p.bank_transaction = bt.name AND p.status = 'Pending')
					AND NOT EXISTS (SELECT 1 FROM `tabAgent Proposal` p WHERE p.other_bank_transaction = bt.name AND p.status = 'Pending')))
			LIMIT %(limit)s""", params, as_dict=True)


def counts(bank_account: str | None = None, companies: tuple | None = None) -> dict:
	cond, params = where(bank_account, companies)
	rows = frappe.db.sql(
		f"""SELECT IF(status = 'Unreconciled', IFNULL(`{FIELD}`, ''), '{RECONCILED}') AS state, COUNT(*) AS n,
				MIN(creation) AS oldest FROM `tabBank Transaction` WHERE docstatus = 1 {cond} GROUP BY 1""", params, as_dict=True)
	return {r.state or "(none)": r for r in rows}


@frappe.whitelist(methods=["GET"])
def health(bank_account: str | None = None) -> dict:
	"""Unreconciled lines in no state, and how old the oldest is. `in_no_state` must be 0.

	A line is in a state only when the facts back it: Proposed with an open proposal, or Needs Person.
	Not Examined lines count as in no state: right after an import they're waiting for the sweep
	(see `sweep`), and the oldest one's age says whether the sweep is keeping up.
	"""
	from agent_tools import scope
	from agent_tools.tools import need

	need("Bank Transaction")
	require_installed()
	mine = scope.sql_list()
	by_state = counts(bank_account, mine)
	waiting = by_state.get(NOT_EXAMINED)
	bad = mislabeled(bank_account, limit=100000, companies=mine)
	in_no_state = (waiting.n if waiting else 0) + len(bad)
	oldest = min([r.creation for r in bad] + ([waiting.oldest] if waiting else []), default=None)
	now = now_datetime()
	return {
		"site": frappe.local.site,
		"background": enabled(),
		"in_no_state": in_no_state,
		"ok": in_no_state == 0,
		"not_examined": waiting.n if waiting else 0,
		"mislabeled": len(bad),
		"oldest_in_no_state": str(oldest) if oldest else None,
		"oldest_age_seconds": round(time_diff_in_seconds(now, oldest)) if oldest else 0,
		"by_state": {s: by_state[s].n if s in by_state else 0 for s in logic.QUEUE_STATES},
		"sweep": sweep_job_status(),
		"checked_at": str(now),
	}


def after_cursor(after: str | None):
	"""A list's `after` is the last bank transaction name of the previous page."""
	if not after:
		return None
	d = frappe.db.get_value("Bank Transaction", after, "date")
	if not d:
		frappe.throw(_("Unknown Bank Transaction {0} in `after`").format(after))
	return d, after


@frappe.whitelist(methods=["GET"])
def needs_person(bank_account: str | None = None, after: str | None = None, limit: int = 50) -> dict:
	"""Lines handed to a person, oldest first, with the reason, a page at a time.

	Pass the returned `next` as `after` for the next page. Paging is by (date, name), so filing a
	proposal on a line (which takes it off this list) never makes the next page skip one.
	"""
	from agent_tools import scope
	from agent_tools.tools import need

	need("Bank Transaction")
	require_installed()
	limit = min(max(cint(limit) or 50, 1), 500)
	scoped, params = where(bank_account, scope.sql_list())
	params.update(state=NEEDS_PERSON, limit=limit + 1)
	cond = scoped
	cursor = after_cursor(after)
	if cursor:
		cond += " AND date >= %(d)s AND (date > %(d)s OR name > %(n)s)"
		params.update(d=cursor[0], n=cursor[1])
	rows = frappe.db.sql(
		f"""SELECT name, date, description, reference_number, deposit, withdrawal, unallocated_amount, bank_account,
				`{REASON}` AS reason FROM `tabBank Transaction`
			WHERE `{FIELD}` = %(state)s AND docstatus = 1 AND status = 'Unreconciled' {cond}
			ORDER BY date, name LIMIT %(limit)s""", params, as_dict=True)
	more = len(rows) > limit
	rows = rows[:limit]
	total = frappe.db.sql(
		f"SELECT COUNT(*) FROM `tabBank Transaction` WHERE `{FIELD}` = %(state)s AND docstatus = 1 AND status = 'Unreconciled'"
		+ scoped, params)[0][0]
	lines = [{"bank_transaction": r.name, "date": str(r.date), "description": r.description,
			  "amount": -logic.money(r.withdrawal) or logic.money(r.deposit), "unallocated_amount": logic.money(r.unallocated_amount),
			  "reference_number": r.reference_number, "bank_account": r.bank_account, "reason": r.reason} for r in rows]
	return {"lines": lines, "next": rows[-1].name if more and rows else None, "total": total}


def remaining(bank_account: str | None = None, companies: tuple | None = None) -> int:
	cond, params = where(bank_account, companies)
	params["state"] = NOT_EXAMINED
	return frappe.db.sql(
		f"SELECT COUNT(*) FROM `tabBank Transaction` WHERE `{FIELD}` = %(state)s AND docstatus = 1" + cond, params)[0][0]


def requeue_left(bank_account: str | None = None, companies: tuple | None = None) -> int:
	"""Send lines the engine left (not ones a reviewer rejected) back to it, to try again with
	what the books show now. Returns how many."""
	cond, params = where(bank_account, companies, "bt.")
	params.update(np=NEEDS_PERSON, ne=NOT_EXAMINED)
	frappe.db.sql(
		f"""UPDATE `tabBank Transaction` bt SET bt.`{FIELD}` = %(ne)s, bt.`{REASON}` = NULL
			WHERE bt.`{FIELD}` = %(np)s AND bt.docstatus = 1 AND bt.status = 'Unreconciled' {cond}
			AND NOT EXISTS (SELECT 1 FROM `tabAgent Proposal` p WHERE p.bank_transaction = bt.name AND p.status IN ('Rejected', 'Failed'))
			AND NOT EXISTS (SELECT 1 FROM `tabAgent Proposal` p WHERE p.other_bank_transaction = bt.name AND p.status IN ('Rejected', 'Failed'))""",
		params)
	return frappe.db.sql("SELECT ROW_COUNT()")[0][0]


@frappe.whitelist(methods=["GET", "POST"])
def number_card(filters=None) -> dict:
	"""The Desk number card: unreconciled bank lines in no state."""
	return {"value": health()["in_no_state"], "fieldtype": "Int"}
