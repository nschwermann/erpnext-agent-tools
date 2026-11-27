import pytest

from eat.qbo import auth
from eat.qbo.client import QuickBooksAuthError


def test_redirect_uri_is_required(monkeypatch):
    monkeypatch.delenv("EAT_QBO_REDIRECT_URI", raising=False)
    with pytest.raises(QuickBooksAuthError, match="EAT_QBO_REDIRECT_URI"):
        auth.redirect_uri()


def test_redirect_uri_from_env(monkeypatch):
    monkeypatch.setenv("EAT_QBO_REDIRECT_URI", " https://example.test/callback ")
    assert auth.redirect_uri() == "https://example.test/callback"


def test_auth_url_uses_the_configured_redirect(monkeypatch):
    monkeypatch.setenv("EAT_QBO_REDIRECT_URI", "https://example.test/callback")
    monkeypatch.setattr(auth, "app_keys", lambda: ("client-id", "secret"))
    out = auth.auth_url()
    assert out["redirect_uri"] == "https://example.test/callback"
    assert "redirect_uri=https%3A%2F%2Fexample.test%2Fcallback" in out["auth_url"]
