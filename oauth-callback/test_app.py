"""Run: uv run --no-project --with-requirements oauth-callback/requirements.txt --with pytest pytest oauth-callback"""

import pytest

from app import app


@pytest.fixture
def client():
    return app.test_client()


def test_callback_leaves_the_code_alone(client):
    r = client.get("/callback?code=AB123secret&state=xyz&realmId=9130")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "Authorization received" in body
    for value in ("AB123secret", "xyz", "9130"):  # nothing from the query string is echoed back
        assert value not in body


def test_callback_headers(client):
    r = client.get("/callback?code=x")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def test_callback_error(client):
    r = client.get("/callback?error=access_denied")
    assert r.status_code == 400
    assert "access_denied" not in r.get_data(as_text=True)


def test_health_and_index(client):
    assert client.get("/healthz").get_data(as_text=True) == "ok"
    assert client.get("/").status_code == 200
