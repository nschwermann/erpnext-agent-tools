"""Run due scheduled jobs without `bench schedule`, so a host that sleeps when idle can sleep.

Frappe's scheduler is a loop that connects to the database every `scheduler_tick_interval`
seconds (default 240) and queues every Scheduled Job Type that is due. On a host that stops an
idle container after a few minutes with no traffic (Railway's App Sleeping), that loop alone
keeps it awake around the clock. Each job remembers when it last ran, so nothing is lost by
checking less often: a job that came due while the host slept is queued at the next check.

The deployment in `deploy/railway/` runs no scheduler process. Jobs are queued instead by:
- `run`: called by an external cron (every 6 hours), with a shared token. The call itself
  wakes the host.
- `on_request`: while someone is using the site, at most once every `INTERVAL` seconds. The
  host is awake then anyway.

Both are off unless the site config sets `agent_tools_tick_token` (for `run`) and
`agent_tools_request_tick` (for `on_request`), so a bench running `bench schedule` is unaffected.
"""

import hmac

import frappe

INTERVAL = 240  # the default scheduler tick
KEY = "agent_tools:last_tick"


def enqueue_due() -> list[str]:
	"""What one scheduler tick does for this site: queue every job that is due."""
	from frappe.utils.scheduler import enqueue_events, is_scheduler_inactive

	if is_scheduler_inactive(verbose=False):
		return []
	return enqueue_events() or []


def check_token():
	"""Refuse the request unless `X-Tick-Token` equals `agent_tools_tick_token`."""
	expected = frappe.conf.get("agent_tools_tick_token") or ""
	given = frappe.get_request_header("X-Tick-Token") or ""
	if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
		frappe.throw("Not allowed", frappe.PermissionError)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def run() -> dict:
	"""The external cron's entry point. Needs `X-Tick-Token` equal to `agent_tools_tick_token`."""
	check_token()
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		queued = enqueue_due()
	finally:
		frappe.set_user(user)
	frappe.cache.set_value(KEY, 1, expires_in_sec=INTERVAL)
	return {"queued": sorted(queued)}


def on_request():
	"""A before_request hook: while a signed-in person uses the site, keep jobs running on time."""
	if not frappe.conf.get("agent_tools_request_tick") or frappe.session.user == "Guest":
		return
	if frappe.cache.get_value(KEY):
		return
	frappe.cache.set_value(KEY, 1, expires_in_sec=INTERVAL)
	frappe.enqueue("agent_tools.tick.queued_tick", queue="short", deduplicate=True, job_id="agent_tools_tick")


def queued_tick():
	enqueue_due()
