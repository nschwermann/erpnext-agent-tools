"""Server-side audit: every API request by an agent user (Agent or Owner Agent) becomes an Agent Action Log row.

It's written by request hooks, not by the agent's client, so it can't be skipped. Denied
requests are logged too. A client may label calls with `X-Agent-Tool: <tool name>`.

The owner's agent also works the owner's personal money, and its log rows say what it did there
(notes, budgets, searches). Those rows are marked `personal` and only the owner (Personal Finance)
and that agent can read them (`query_conditions`, `has_permission`), so the accountant, who reads
the log as Auditor or Agent Approver, never sees them. It fails closed: every call by an Owner
Agent user is personal unless it goes to one of the books' own modules (BOOKS).
"""

import json
import time

import frappe

MAX_ARGS = 5000


def before_request():
	frappe.local.agent_tools_started = time.monotonic()


AGENT_ROLES = ("Agent", "Owner Agent")
OWNER, OWNER_AGENT = "Personal Finance", "Owner Agent"
# The books' own endpoints: an owner's agent's calls here are about the business, not the owner's money.
BOOKS = ("agent_tools.api.", "agent_tools.tools.", "agent_tools.engine.", "agent_tools.bank_queue.")


def is_agent(user) -> bool:
	return bool(user) and user not in ("Guest", "Administrator") and bool(set(AGENT_ROLES) & set(frappe.get_roles(user)))


def method_of(path: str) -> str | None:
	path = path.removeprefix("/api/")
	for prefix in ("v2/method/", "v1/method/", "method/"):
		if path.startswith(prefix):
			return path.removeprefix(prefix)
	return None


def personal(user, path: str) -> bool:
	"""Whether a call may say something about the owner's personal money."""
	if OWNER_AGENT not in frappe.get_roles(user):
		return False
	method = method_of(path)
	return not (method and method.startswith(BOOKS))


def can_see_personal(user) -> bool:
	return user == "Administrator" or OWNER in frappe.get_roles(user)


def query_conditions(user=None, **kwargs) -> str:
	user = user or frappe.session.user
	if can_see_personal(user):
		return ""
	return f"(`tabAgent Action Log`.personal = 0 or `tabAgent Action Log`.user = {frappe.db.escape(user)})"


def has_permission(doc, ptype=None, user=None, **kwargs) -> bool:
	"""Frappe asks this after the role permissions pass: True keeps them, False denies. (None denies too.)"""
	user = user or frappe.session.user
	return not (doc.get("personal") and doc.user != user and not can_see_personal(user))


def tool_name(request) -> str:
	label = request.headers.get("X-Agent-Tool")
	if label:
		return label[:140]
	path = request.path.removeprefix("/api/")
	for prefix in ("v2/method/", "v1/method/", "method/"):
		if path.startswith(prefix):
			return path.removeprefix(prefix)[:140]
	return f"{request.method} {path}"[:140]


def summarize(response) -> tuple[str, str | None]:
	"""A one-line result, and the Agent Proposal it touched, if any."""
	try:
		body = json.loads(response.get_data(as_text=True)) if response.mimetype == "application/json" else {}
	except ValueError:
		body = {}
	if response.status_code >= 400:
		text = body.get("exc_type") or ""
		messages = body.get("_server_messages")
		if messages:
			try:
				text = f"{text}: {json.loads(json.loads(messages)[0]).get('message', '')}"
			except (ValueError, IndexError, AttributeError):
				pass
		return (text or f"HTTP {response.status_code}")[:1000], None
	data = body.get("data", body.get("message"))
	if isinstance(data, dict) and data.get("name"):
		name = str(data["name"])
		return f"{data.get('doctype') or ''} {name}".strip(), name if name.startswith("AP-") else None
	if isinstance(data, list):
		names = [str(d.get("name")) for d in data if isinstance(d, dict) and str(d.get("name", "")).startswith("AP-")]
		return f"{len(data)} rows", names[0] if len(names) == 1 else None
	return "OK", None


def after_request(response, request):
	try:
		user = frappe.session.user if getattr(frappe.local, "session", None) else None
		if response is None or not request.path.startswith("/api/") or not is_agent(user):
			return
		args = {k: v for k, v in (frappe.local.form_dict or {}).items() if k not in ("cmd",)}
		result, proposal = summarize(response)
		started = getattr(frappe.local, "agent_tools_started", None)
		status = response.status_code
		frappe.get_doc({
			"doctype": "Agent Action Log",
			"user": user,
			"personal": int(personal(user, request.path)),
			"tool": tool_name(request),
			"outcome": "OK" if status < 400 else "Denied" if status == 403 else "Error",
			"http_method": request.method,
			"path": request.path[:500],
			"status_code": status,
			"duration_ms": int((time.monotonic() - started) * 1000) if started else None,
			"proposal": proposal if proposal and frappe.db.exists("Agent Proposal", proposal) else None,
			"args": json.dumps(args, default=str, sort_keys=True)[:MAX_ARGS],
			"result_summary": result,
		}).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.log_error("Agent Action Log write failed")
