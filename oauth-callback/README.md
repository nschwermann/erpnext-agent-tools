# QuickBooks OAuth callback

A small, stateless Flask app to use as the redirect URI on your Intuit app. Intuit only redirects to an `https` URL on a public domain, never to `http://localhost`, so `eat qbo auth-url` needs somewhere to land. Any `https` page on a domain you control works; this is one you can deploy in a few minutes.

## What it does

- `GET /callback` shows "Authorization received", or "not completed" if Intuit sent an error. Intuit's `code`, `state` and `realmId` stay in the address bar. You copy them into `eat qbo exchange`, which exchanges the code on your own machine, where the client secret lives.
- `GET /healthz` returns `ok`, for the host's health check.
- `GET /` is a short info page.

## What it doesn't do

It doesn't read, store, log or forward the query string, and it has no secrets or configuration. The page sends `Cache-Control: no-store` and `Referrer-Policy: no-referrer`, loads nothing external, and can't be framed.

One caveat: your host's own request logs (Railway's HTTP logs, a CDN, a reverse proxy) may record the full URL, code included. That's acceptable because a code is single-use, expires in minutes, and can't be exchanged without the client secret, which never leaves your machine. If it matters to you, turn off query-string logging on the host.

## Run locally

```sh
pip install -r requirements.txt
python app.py                                  # http://localhost:8080
gunicorn app:app --bind 0.0.0.0:8080           # as deployed
```

Tests, from the repo root:

```sh
uv run --no-project --with-requirements oauth-callback/requirements.txt --with pytest pytest oauth-callback
```

## Deploy

Railway: create a service from this repo with its root directory set to `oauth-callback/`. `railway.json` has the start command and health check. Add a custom domain (or use the generated `*.up.railway.app` one), then register `https://<your-domain>/callback` on your Intuit app and set the same value in `EAT_QBO_REDIRECT_URI`.

Anywhere else that runs a Python web app works the same way: `pip install -r requirements.txt`, then `gunicorn app:app --bind 0.0.0.0:$PORT`.
