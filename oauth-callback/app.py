#!/usr/bin/env python3
"""A stateless HTTPS landing page for QuickBooks Online's OAuth redirect.

Intuit only redirects to an https URL registered on the app, never to localhost. This service is that URL.
It holds nothing: it doesn't read, store, log or forward the `code`, `realmId` or `state` Intuit puts on the
URL. They stay in the browser's address bar, where you copy them into `eat qbo exchange`, which exchanges the
code on your own machine, where the client secret lives. A code is single-use, expires in minutes, and is
useless without the client secret.

Routes:
  GET /callback  the page Intuit redirects to; the query string stays in the address bar
  GET /healthz   200 "ok", for the host's health check
  GET /          a short info page
"""

import os

from flask import Flask, request

app = Flask(__name__)

_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <title>QuickBooks authorization</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
           background: #0f172a; color: #e2e8f0; display: flex; min-height: 100vh;
           align-items: center; justify-content: center; margin: 0; padding: 0 16px; }}
    .card {{ background: #1e293b; padding: 2.5rem 3rem; border-radius: 14px;
            box-shadow: 0 10px 40px rgba(0,0,0,.4); text-align: center; max-width: 460px; }}
    h1 {{ font-size: 1.4rem; margin: 0 0 .5rem; }}
    p {{ color: #94a3b8; line-height: 1.5; margin: .4rem 0 0; }}
    .mark {{ font-size: 2.6rem; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="mark">{mark}</div>
    <h1>{title}</h1>
    <p>{body}</p>
  </div>
</body>
</html>"""

# The callback URL carries a live auth code: no caching anywhere, no Referer to anything the page links to,
# and no framing.
_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
}


def _page(status, mark, title, body):
    return _PAGE.format(mark=mark, title=title, body=body), status, _HEADERS


@app.get("/callback")
def callback():
    """The values are read from the address bar, not by this server."""
    if request.args.get("error"):
        return _page(400, "⚠️", "Authorization was not completed",
                     "Nothing was connected. Close this tab and run <code>eat qbo auth-url</code> again.")
    return _page(200, "✅", "Authorization received",
                 "Copy <code>code</code>, <code>state</code> and <code>realmId</code> from the address bar into "
                 "<code>eat qbo exchange</code>, then close this tab. The code expires in a few minutes.")


@app.get("/healthz")
def healthz():
    return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.get("/")
def index():
    return _page(200, "\U0001f9fe", "QuickBooks OAuth callback",
                 "A redirect target for a QuickBooks integration. It stores nothing.")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
