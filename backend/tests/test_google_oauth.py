"""Sign in with Google: the client's own Gmail, connected by approving on Google's page (no Maton key pasted)."""
from urllib.parse import parse_qs, urlparse

import httpx

from app.config import get_settings
from app.integrations import google_oauth, maton
from app.services import maton_keys


class _R:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.content, self.text = data, status, b"x", str(data)

    def json(self):
        return self._d


def _enable(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid.apps.googleusercontent.com")
    monkeypatch.setattr(s, "google_client_secret", "secret-value")


def test_start_needs_configuration_then_returns_googles_page(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "")
    monkeypatch.setattr(s, "google_client_secret", "")
    p = client.post("/api/projects", json={"name": "Google test"}).json()
    assert client.post(f"/api/projects/{p['id']}/outreach/google/start", json={}).status_code == 400
    _enable(monkeypatch)
    url = client.post(f"/api/projects/{p['id']}/outreach/google/start", json={"address": "buyer@gmt.example"}).json()["url"]
    q = parse_qs(urlparse(url).query)
    assert urlparse(url).netloc == "accounts.google.com" and q["access_type"] == ["offline"] and q["login_hint"] == ["buyer@gmt.example"]
    assert "gmail.send" in q["scope"][0] and q["redirect_uri"][0].endswith("/api/oauth/google/callback")
    assert client.get("/api/health").json()["integrations"]["google_oauth"] is True


def test_callback_connects_and_mail_is_sent_through_the_gmail_api(client, monkeypatch):
    _enable(monkeypatch)
    p = client.post("/api/projects", json={"name": "Google test two"}).json()
    state = parse_qs(urlparse(client.post(f"/api/projects/{p['id']}/outreach/google/start", json={}).json()["url"]).query)["state"][0]
    calls = []

    def fake_post(url, data=None, **kw):
        calls.append(("POST", url, data))
        return _R({"refresh_token": "rt-123", "access_token": "at-1", "expires_in": 3600})

    def fake_request(method, url, headers=None, **kw):
        calls.append((method, url, headers))
        return _R({"emailAddress": "buyer@gmt.example"} if url.endswith("/profile") else {"id": "m1", "threadId": "t1"})

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "request", fake_request)
    google_oauth._cache.clear()
    r = client.get("/api/oauth/google/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].endswith(f"/p/{p['id']}?gmail=ok")
    got = client.get(f"/api/projects/{p['id']}").json()
    assert got["gmail_connected"] and got["gmail_address"] == "buyer@gmt.example"
    from app.db import session_scope
    with session_scope() as db:
        c = maton_keys.creds(db, p["id"])
    assert c["provider"] == "google" and c["key"] == "rt-123"
    res = maton.gmail_send(c, "buyer@gmt.example", "s@acme.example", "RFQ", "Hello")
    assert res["id"] == "m1"
    send = [x for x in calls if x[0] == "POST" and "messages/send" in x[1]][0]
    assert send[1].startswith("https://gmail.googleapis.com/gmail/v1/users/me/") and send[2]["Authorization"] == "Bearer at-1"


def test_bad_or_expired_state_connects_nothing(client, monkeypatch):
    _enable(monkeypatch)
    r = client.get("/api/oauth/google/callback", params={"code": "abc", "state": "garbage"}, follow_redirects=False)
    assert r.status_code in (302, 307) and "gmail=error" in r.headers["location"]


def test_reusing_a_google_connection_keeps_it_a_google_connection(client):
    from app.db import session_scope
    from app.models import Project
    a = client.post("/api/projects", json={"name": "First"}).json()["id"]
    b = client.post("/api/projects", json={"name": "Second"}).json()["id"]
    with session_scope() as db:
        maton_keys.set_google(db, a, "1//refresh-token-value")
        db.get(Project, a).gmail_address = "buyer@gmt.example"
    r = client.post(f"/api/projects/{b}/outreach/gmail-reuse", json={"from_project_id": a, "confirm": True})
    assert r.status_code == 200
    with session_scope() as db:
        c = maton_keys.creds(db, b)
    assert c["provider"] == "google" and c["key"] == "1//refresh-token-value"


def test_transient_google_token_failure_is_retried(monkeypatch):
    calls = []

    def fake_post(url, data=None, timeout=None):
        calls.append(1)
        return _R({"error": "internal_failure"}, 500) if len(calls) < 3 else _R({"access_token": "tok", "expires_in": 3000})

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(google_oauth.time, "sleep", lambda s: None)
    assert google_oauth._token({"x": 1})["access_token"] == "tok" and len(calls) == 3


def test_real_google_refusal_is_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (calls.append(1), _R({"error": "invalid_grant"}, 400))[1])
    monkeypatch.setattr(google_oauth.time, "sleep", lambda s: None)
    import pytest
    with pytest.raises(google_oauth.GoogleOAuthError):
        google_oauth._token({"x": 1})
    assert len(calls) == 1
