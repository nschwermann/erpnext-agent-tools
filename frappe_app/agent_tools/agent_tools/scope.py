"""Which companies the caller may see: the agent's company scope.

A site can hold more than one company (a business and its owner's personal books, say). An agent
user is limited to some of them with ERPNext's own User Permissions on Company (`eat agent provision
--company`). Frappe applies those to `frappe.get_list`, but not to raw SQL, `get_all` or
`get_value`, which the tools use for speed. So every agent-facing read and every proposal filing
checks the caller's companies here as well.

A user with no Company User Permission sees every company, as before.
"""

import frappe
from frappe import _

NONE = ("",)  # an IN () list that matches no company: `IN ()` itself is a SQL error


def companies() -> tuple[str, ...]:
	"""The companies the session user may read, by name (cached for the request)."""
	key = ("agent_tools_scope", frappe.session.user)
	if key not in frappe.local.cache:
		frappe.local.cache[key] = tuple(frappe.get_list("Company", pluck="name", limit_page_length=0, order_by="name"))
	return frappe.local.cache[key]


def sql_list() -> tuple[str, ...]:
	"""`companies()` as a value for `company IN %(...)s`."""
	return companies() or NONE


def require(company: str | None):
	"""Refuse a company outside the caller's scope."""
	if company and company not in companies():
		frappe.throw(_("Company {0} is outside what this user may see").format(company), frappe.PermissionError)


def require_line(name: str | None):
	"""Refuse a bank transaction whose company is outside the caller's scope."""
	if name:
		require(frappe.db.get_value("Bank Transaction", name, "company") or "?")


def one(company: str | None = None) -> str:
	"""The company a call is about: `company` if given (and in scope), else the only one the caller sees."""
	if company:
		require(company)
		return company
	mine = companies()
	if len(mine) != 1:
		frappe.throw(_("Pass company: this user sees {0}").format(", ".join(mine) or _("no company")))
	return mine[0]
