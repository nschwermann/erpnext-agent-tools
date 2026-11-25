"""Server-side audit: every API request by a user with the Agent role becomes an Agent Action Log row.

It's written by request hooks, not by the agent's client, so it can't be skipped. Denied
requests are logged too. A client may label calls with `X-Agent-Tool: <tool name>`.
"""

import json
import time

import frappe

MAX_ARGS = 5000


def before_request():
	frappe.local.agent_tools_started = time.monotonic()


def is_agent(user) -> bool:
	return bool(user) and user not in ("Guest", "Administrator") and "Agent" in frappe.get_roles(user)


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
