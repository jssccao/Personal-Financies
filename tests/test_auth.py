import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.auth import CSRF_HEADER, User, require_csrf
from tests.conftest import HUSBAND, ME, as_user


def test_no_identity_is_rejected(client):
    r = client.get("/api/me")
    assert r.status_code == 401


def test_browser_without_identity_gets_html_page(client):
    r = client.get("/", headers={"Accept": "text/html"})
    assert r.status_code == 401
    assert "Tailscale" in r.text


def test_unknown_email_is_rejected(client):
    assert client.get("/api/me", headers=as_user("stranger@example.com")).status_code == 403


@pytest.mark.parametrize("email,person", [(ME, "me"), (HUSBAND, "husband"), (ME.upper(), "me")])
def test_allowed_emails(client, email, person):
    r = client.get("/api/me", headers=as_user(email))
    assert r.status_code == 200
    assert r.json()["person"] == person


def test_identity_header_ignored_when_not_from_loopback(migrated):
    from app.main import create_app

    remote = TestClient(create_app(), client=("100.64.0.9", 50000))
    assert remote.get("/api/me", headers=as_user(ME)).status_code == 401


def test_health_needs_no_login(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_dashboard_served_with_nonce_and_headers(client):
    r = client.get("/", headers=as_user(ME))
    assert r.status_code == 200
    nonce = r.headers["Content-Security-Policy"].split("'nonce-")[1].split("'")[0]
    assert f'<script nonce="{nonce}">' in r.text
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Strict-Transport-Security"]


def test_dev_user_requires_development(env, monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("DEV_USER_EMAIL", ME)
    with pytest.raises(ValueError):
        Settings()
    monkeypatch.setenv("APP_ENV", "development")
    assert Settings().dev_user_email == ME


@pytest.fixture
def csrf_client(migrated):
    from app.main import create_app

    app = create_app()

    @app.post("/test-change")
    def change(user: User = Depends(require_csrf)) -> dict:
        return {"ok": True}

    return TestClient(app, client=("127.0.0.1", 50000))


def test_csrf_required_for_changes(csrf_client):
    h = as_user(ME)
    assert csrf_client.post("/test-change", headers=h).status_code == 403
    assert csrf_client.post("/test-change", headers={**h, CSRF_HEADER: "wrong"}).status_code == 403
    token = csrf_client.get("/api/me", headers=h)  # just to show a GET never needs it
    assert token.status_code == 200

    from app.auth import csrf_token_for
    from app.config import get_settings

    good = csrf_token_for(ME, get_settings())
    assert csrf_client.post("/test-change", headers={**h, CSRF_HEADER: good}).status_code == 200
    # Form posts can send it as a field instead.
    assert csrf_client.post("/test-change", headers=h, data={"csrf_token": good}).status_code == 200
    # A token for one person doesn't work for the other.
    assert csrf_client.post("/test-change", headers={**as_user(HUSBAND), CSRF_HEADER: good}).status_code == 403
    # Cross-site requests are refused even with a valid token.
    assert csrf_client.post(
        "/test-change", headers={**h, CSRF_HEADER: good, "Sec-Fetch-Site": "cross-site"}
    ).status_code == 403
