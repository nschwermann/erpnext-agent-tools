"""QBO OAuth setup, ported from qbo-tools' qb_auth_setup.py.

Two steps, normally driven from a browser session:
  1) `eat qbo auth-url`  -> {"auth_url", "state"}; open auth_url, sign in, consent
  2) `eat qbo exchange --code .. --realm-id .. --state <original> --returned-state ..`
     exchanges the code locally (where the client secret lives) and stores the
     tokens in the 1Password item named by EAT_QBO_OP_ITEM, creating it if needed.

The client id/secret are read from that same item when it already holds them
(e.g. a dedicated sandbox app), else from EAT_QBO_APP_ITEM.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import urllib.parse
from datetime import datetime, timedelta
from typing import Optional

import requests

from .client import OAUTH_TOKEN_URL, OP_ITEM, OP_VAULT, TIMEOUT, QuickBooksAuthError

AUTH_URL = "https://appcenter.intuit.com/connect/oauth2"
SCOPES = "com.intuit.quickbooks.accounting"
APP_ITEM = os.environ.get("EAT_QBO_APP_ITEM", "claude_code_assist_production")


def _op(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["op", *args], capture_output=True, text=True, timeout=120)


def _read(item: str, name: str) -> Optional[str]:
    r = _op("read", f"op://{OP_VAULT}/{item}/{name}")
    return r.stdout.strip() if r.returncode == 0 else None


def redirect_uri() -> str:
    """The OAuth redirect registered on your Intuit app. Required: there is no default, because Intuit only
    redirects to a URL listed on the app, so a default could only fail or send codes to someone else's server."""
    uri = os.environ.get("EAT_QBO_REDIRECT_URI", "").strip()
    if not uri:
        raise QuickBooksAuthError("set EAT_QBO_REDIRECT_URI to a redirect URL registered on your Intuit app")
    return uri


def app_keys() -> tuple[str, str]:
    """Client id/secret from the target item if it holds them, else from the app item."""
    for item in (OP_ITEM, APP_ITEM):
        cid, secret = _read(item, "client id"), _read(item, "client secret")
        if cid and secret:
            return cid, secret
    raise QuickBooksAuthError(f"client id/secret not found in op://{OP_VAULT}/{OP_ITEM} or {APP_ITEM}")


def auth_url() -> dict:
    client_id, _ = app_keys()
    uri = redirect_uri()
    state = secrets.token_urlsafe(32)
    q = urllib.parse.urlencode({"client_id": client_id, "response_type": "code", "scope": SCOPES,
                                "redirect_uri": uri, "state": state})
    return {"auth_url": f"{AUTH_URL}?{q}", "state": state, "redirect_uri": uri}


def exchange(code: str, realm_id: str, state: str, returned_state: str, environment: str) -> dict:
    if returned_state != state:
        raise QuickBooksAuthError("OAuth state mismatch (possible CSRF); aborting")
    client_id, client_secret = app_keys()
    r = requests.post(OAUTH_TOKEN_URL, auth=(client_id, client_secret), timeout=TIMEOUT,
                      data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri()},
                      headers={"Accept": "application/json"})
    if not r.ok:
        raise QuickBooksAuthError(f"Code exchange failed: {r.status_code} {r.text[:300]}")
    t = r.json()
    expires_at = (datetime.now() + timedelta(seconds=t["expires_in"])).isoformat()
    fields = [f"access_token={t['access_token']}", f"refresh_token={t['refresh_token']}",
              f"expires_at={expires_at}", f"realm_id={realm_id}", f"environment={environment}"]
    if _op("item", "get", OP_ITEM, "--vault", OP_VAULT).returncode == 0:
        res, mode = _op("item", "edit", OP_ITEM, "--vault", OP_VAULT, *fields), "updated"
    else:
        res, mode = _op("item", "create", "--category", "API Credential", "--vault", OP_VAULT,
                        "--title", OP_ITEM, f"client id={client_id}", f"client secret={client_secret}",
                        *fields), "created"
    if res.returncode != 0:
        raise QuickBooksAuthError(f"Saving tokens to 1Password failed: {res.stderr.strip()}")
    return {"status": "ok", "stored": mode, "item": OP_ITEM, "realm_id": realm_id, "environment": environment}
