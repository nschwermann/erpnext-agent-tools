"""ERPNext / Frappe REST client.

Auth: an API key + secret (`Authorization: token key:secret`), or a username and
password for local development (session cookie). Configured from the environment:
  EAT_ERP_URL                      default http://localhost:8080
  EAT_ERP_API_KEY / _API_SECRET    token auth
  EAT_ERP_USER / EAT_ERP_PASSWORD  session auth (local dev)
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

import requests

TIMEOUT = 120
RETRIES = 4


class ERPError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None, detail: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _error_text(r: requests.Response) -> tuple[str, Any]:
    try:
        body = r.json()
    except ValueError:
        return r.text[:500], None
    msgs = []
    for m in json.loads(body.get("_server_messages") or "[]"):
        try:
            msgs.append(json.loads(m).get("message", m))
        except (ValueError, AttributeError):
            msgs.append(m)
    exc = body.get("exception") or body.get("exc_type") or ""
    return "; ".join(str(m) for m in msgs) or str(exc) or r.text[:500], body


class ERPClient:
    def __init__(self, url: Optional[str] = None, api_key: Optional[str] = None, api_secret: Optional[str] = None,
                 user: Optional[str] = None, password: Optional[str] = None):
        self.url = (url or os.environ.get("EAT_ERP_URL") or "http://localhost:8080").rstrip("/")
        self.http = requests.Session()
        api_key = api_key or os.environ.get("EAT_ERP_API_KEY")
        api_secret = api_secret or os.environ.get("EAT_ERP_API_SECRET")
        if api_key and api_secret:
            self.http.headers["Authorization"] = f"token {api_key}:{api_secret}"
        else:
            user = user or os.environ.get("EAT_ERP_USER")
            password = password or os.environ.get("EAT_ERP_PASSWORD")
            if not (user and password):
                raise ERPError("Set EAT_ERP_API_KEY/EAT_ERP_API_SECRET or EAT_ERP_USER/EAT_ERP_PASSWORD")
            self._request("POST", "/api/method/login", data={"usr": user, "pwd": password})
        self.http.headers["Accept"] = "application/json"

    def _request(self, method: str, path: str, **kw) -> Any:
        for attempt in range(RETRIES):
            try:
                r = self.http.request(method, self.url + path, timeout=TIMEOUT, **kw)
            except requests.RequestException as e:
                if attempt == RETRIES - 1:
                    raise ERPError(f"{method} {path}: {e}")
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if not r.ok:
                text, body = _error_text(r)
                raise ERPError(f"{method} {path}: {r.status_code} {text}", r.status_code, body)
            body = r.json() if r.content else {}
            return body.get("data", body.get("message", body))
        raise ERPError(f"{method} {path}: gave up after {RETRIES} attempts")

    # -- documents ------------------------------------------------------------

    def get_list(self, doctype: str, filters: Any = None, fields: Optional[list] = None,
                 order_by: Optional[str] = None, limit: int = 0, group_by: Optional[str] = None) -> list[dict]:
        params = {"fields": json.dumps(fields or ["name"]), "limit_page_length": limit or 0}
        if group_by:
            params["group_by"] = group_by
        if filters:
            params["filters"] = json.dumps(filters)
        if order_by:
            params["order_by"] = order_by
        return self._request("GET", f"/api/resource/{doctype}", params=params)

    def get_doc(self, doctype: str, name: str) -> dict:
        return self._request("GET", f"/api/resource/{doctype}/{requests.utils.quote(name, safe='')}")

    def exists(self, doctype: str, filters: dict) -> Optional[str]:
        rows = self.get_list(doctype, filters=filters, limit=1)
        return rows[0]["name"] if rows else None

    def insert(self, doc: dict) -> dict:
        """Insert a document. A docstatus of 1 in `doc` inserts and submits it."""
        return self._request("POST", f"/api/resource/{doc['doctype']}", json=doc)

    def update(self, doctype: str, name: str, values: dict) -> dict:
        return self._request("PUT", f"/api/resource/{doctype}/{requests.utils.quote(name, safe='')}", json=values)

    def call(self, method: str, http_method: str = "POST", **kwargs) -> Any:
        if http_method == "GET":
            return self._request("GET", f"/api/method/{method}", params=kwargs)
        return self._request("POST", f"/api/method/{method}", json=kwargs)

    def get_single_value(self, doctype: str, field: str) -> Any:
        return self.call("frappe.client.get_single_value", "GET", doctype=doctype, field=field)
