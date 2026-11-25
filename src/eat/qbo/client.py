"""Read-only QuickBooks Online client.

Ported from qbo-tools' qb_common.py. Changes from the original: credentials
load once per process, every request has a timeout and backs off on 429/5xx,
queries page through all results, and nothing here can write to QBO.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterator, Optional

import requests

OP_VAULT = os.environ.get("EAT_QBO_OP_VAULT", "claude_code")
OP_ITEM = os.environ.get("EAT_QBO_OP_ITEM", "claude_code_assist_sandbox")

SANDBOX_BASE_URL = "https://sandbox-quickbooks.api.intuit.com"
PRODUCTION_BASE_URL = "https://quickbooks.api.intuit.com"
OAUTH_TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
MINOR_VERSION = "75"
PAGE_SIZE = 1000  # QBO's maximum MAXRESULTS
TIMEOUT = 60
RETRIES = 5

FIELDS = ["client id", "client secret", "access_token", "refresh_token",
          "realm_id", "expires_at", "environment"]


class QuickBooksAuthError(Exception):
    """Raised when credentials can't be read or refreshed."""


class QuickBooksAPIError(Exception):
    """Raised when an API request fails."""

    def __init__(self, message: str, status_code: Optional[int] = None,
                 response: Optional[dict] = None):
        super().__init__(message)
        self.status_code = status_code
        self.response = response


def escape(value: str) -> str:
    """Escape backslashes and single quotes for QBO query string literals."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _op_read(name: str) -> str:
    try:
        out = subprocess.run(["op", "read", f"op://{OP_VAULT}/{OP_ITEM}/{name}"],
                             capture_output=True, text=True, check=True, timeout=120)
        return out.stdout.strip()
    except FileNotFoundError:
        raise QuickBooksAuthError("1Password CLI (op) not found")
    except subprocess.CalledProcessError as e:
        raise QuickBooksAuthError(f"Failed to read {name} from 1Password item {OP_ITEM}: {e.stderr.strip()}")
    except subprocess.TimeoutExpired:
        raise QuickBooksAuthError(f"Timed out reading {name} from 1Password (prompt not approved?)")


@dataclass
class Credentials:
    """QBO OAuth credentials, read once from the cache file and/or 1Password."""

    values: dict[str, str] = field(default_factory=dict)
    cred_file: Optional[str] = field(default_factory=lambda: os.environ.get("QBO_CRED_FILE") or None)

    @classmethod
    def load(cls) -> "Credentials":
        creds = cls()
        if creds.cred_file and os.path.exists(creds.cred_file):
            with open(creds.cred_file) as f:
                creds.values.update(json.load(f))
        for name in FIELDS:
            if not creds.values.get(name):
                creds.values[name] = _op_read(name)
        return creds

    def __getitem__(self, name: str) -> str:
        return self.values[name]

    @property
    def sandbox(self) -> bool:
        return self.values.get("environment", "sandbox").lower() == "sandbox"

    def expired(self) -> bool:
        try:
            expires_at = datetime.fromisoformat(self.values["expires_at"])
        except (KeyError, ValueError):
            return True
        return datetime.now() >= expires_at - timedelta(minutes=5)

    def save_tokens(self, access_token: str, refresh_token: str, expires_in: int) -> None:
        """Cache first, so a rotated refresh token is never lost; then sync to 1Password."""
        expires_at = (datetime.now() + timedelta(seconds=expires_in)).isoformat()
        updates = {"access_token": access_token, "refresh_token": refresh_token, "expires_at": expires_at}
        self.values.update(updates)
        if self.cred_file:
            tmp = self.cred_file + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.values, f)
            os.replace(tmp, self.cred_file)
        try:
            subprocess.run(["op", "item", "edit", OP_ITEM, "--vault", OP_VAULT,
                            *(f"{k}={v}" for k, v in updates.items())],
                           capture_output=True, text=True, check=True, timeout=60)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
            if not self.cred_file:
                raise QuickBooksAuthError(f"Refreshed tokens could not be saved anywhere: {e}")
            print(f"Warning: tokens saved to {self.cred_file} but not to 1Password; "
                  f"sync them before unsetting QBO_CRED_FILE ({e})", file=sys.stderr)


class QBOClient:
    """Read-only QBO Accounting API client."""

    def __init__(self, creds: Optional[Credentials] = None, session: Optional[requests.Session] = None):
        self.creds = creds or Credentials.load()
        self.http = session or requests.Session()
        self.base_url = SANDBOX_BASE_URL if self.creds.sandbox else PRODUCTION_BASE_URL
        self.realm_id = self.creds["realm_id"]

    # -- auth -----------------------------------------------------------------

    def _refresh(self) -> None:
        r = self.http.post(OAUTH_TOKEN_URL, auth=(self.creds["client id"], self.creds["client secret"]),
                           data={"grant_type": "refresh_token", "refresh_token": self.creds["refresh_token"]},
                           headers={"Accept": "application/json"}, timeout=TIMEOUT)
        if not r.ok:
            raise QuickBooksAuthError(f"Token refresh failed: {r.status_code} {r.text[:300]}")
        t = r.json()
        self.creds.save_tokens(t["access_token"], t["refresh_token"], t["expires_in"])

    # -- transport ------------------------------------------------------------

    def get(self, endpoint: str, params: Optional[dict] = None) -> dict:
        """GET /v3/company/{realm}/{endpoint}, with refresh, timeout and backoff."""
        if self.creds.expired():
            self._refresh()
        url = f"{self.base_url}/v3/company/{self.realm_id}/{endpoint}"
        params = {**(params or {}), "minorversion": MINOR_VERSION}
        refreshed = False
        for attempt in range(RETRIES):
            try:
                r = self.http.get(url, params=params, timeout=TIMEOUT, headers={
                    "Authorization": f"Bearer {self.creds['access_token']}",
                    "Accept": "application/json"})
            except requests.RequestException as e:
                if attempt == RETRIES - 1:
                    raise QuickBooksAPIError(f"Request failed: {e}")
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 401 and not refreshed:
                self._refresh()
                refreshed = True
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(int(r.headers.get("Retry-After", 0)) or 2 ** attempt)
                continue
            if not r.ok:
                try:
                    body = r.json()
                except ValueError:
                    body = None
                raise QuickBooksAPIError(f"{r.status_code} {r.reason} for {endpoint}",
                                         status_code=r.status_code, response=body)
            return r.json()
        raise QuickBooksAPIError(f"Gave up on {endpoint} after {RETRIES} attempts")

    # -- reads ----------------------------------------------------------------

    def query_all(self, entity: str, where: Optional[str] = None) -> Iterator[dict]:
        """Yield every row of `SELECT * FROM <entity> [WHERE ...]`, paging 1000 at a time."""
        start = 1
        while True:
            sql = f"SELECT * FROM {entity}"
            if where:
                sql += f" WHERE {where}"
            sql += f" ORDERBY Id STARTPOSITION {start} MAXRESULTS {PAGE_SIZE}"
            rows = self.get("query", {"query": sql}).get("QueryResponse", {}).get(entity, [])
            yield from rows
            if len(rows) < PAGE_SIZE:
                return
            start += PAGE_SIZE

    def report(self, name: str, **params: Any) -> dict:
        """Fetch a report, e.g. report("TrialBalance", start_date=..., end_date=...)."""
        return self.get(f"reports/{name}", {k: v for k, v in params.items() if v is not None})

    def company_info(self) -> dict:
        return self.get(f"companyinfo/{self.realm_id}").get("CompanyInfo", {})

    def preferences(self) -> dict:
        return self.get("preferences").get("Preferences", {})
