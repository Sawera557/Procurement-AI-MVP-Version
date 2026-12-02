"""Sign in with Google for the client's own Gmail (an alternative to pasting a Maton key).

The manager clicks "Connect with Google", approves on Google's page, and a refresh token is stored encrypted for THAT purchase
only. Mail is then sent and read through the Gmail API directly (same paths the Maton gateway proxies). The app only ever fetches
threads it sent, by id; it never searches the mailbox. Needs GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (a Google Cloud OAuth web client)
with {base}/api/oauth/google/callback as an authorised redirect URI.
"""
import time
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken

from ..config import get_settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_BASE = "https://gmail.googleapis.com"
SCOPES = "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly"
_cache: dict[str, tuple[str, float]] = {}


class GoogleOAuthError(Exception):
    pass


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret)


def redirect_uri(base: str) -> str:
    return (get_settings().public_base_url or base).rstrip("/") + "/api/oauth/google/callback"


def make_state(project_id: int) -> str:
    from ..services.maton_keys import _cipher
    return _cipher().encrypt(str(project_id).encode()).decode()


def read_state(state: str) -> int:
    from ..services.maton_keys import _cipher
    try:
        return int(_cipher().decrypt(state.encode(), ttl=900).decode())
    except (InvalidToken, ValueError):
        raise GoogleOAuthError("This sign-in link has expired. Start again from the purchase page.")


def auth_url(project_id: int, base: str, login_hint: str = "") -> str:
    s = get_settings()
    q = {"client_id": s.google_client_id, "redirect_uri": redirect_uri(base), "response_type": "code", "scope": SCOPES,
         "access_type": "offline", "prompt": "consent", "state": make_state(project_id)}
    if login_hint:
        q["login_hint"] = login_hint
    return AUTH_URL + "?" + urlencode(q)


def _token(data: dict) -> dict:
    """POST to Google's token endpoint. Transient failures (5xx, 429, "internal_failure") are retried; a real refusal is not."""
    last = ""
    for attempt in range(4):
        try:
            r = httpx.post(TOKEN_URL, data=data, timeout=30)
        except httpx.TransportError as exc:
            last = str(exc)[:200]
        else:
            if r.status_code < 400:
                return r.json()
            last = r.text[:200]
            if not (r.status_code >= 500 or r.status_code == 429 or "internal_failure" in r.text):
                break
        if attempt < 3:
            time.sleep(1.5 * (attempt + 1))
    raise GoogleOAuthError(f"Google refused the request: {last}")


def exchange_code(code: str, base: str) -> str:
    """Returns the refresh token."""
    s = get_settings()
    t = _token({"code": code, "client_id": s.google_client_id, "client_secret": s.google_client_secret,
                "redirect_uri": redirect_uri(base), "grant_type": "authorization_code"})
    if not t.get("refresh_token"):
        raise GoogleOAuthError("Google did not return long-lived access. Remove this app from your Google account permissions and connect again.")
    return t["refresh_token"]


def access_token(refresh_token: str) -> str:
    hit = _cache.get(refresh_token)
    if hit and hit[1] > time.time() + 60:
        return hit[0]
    s = get_settings()
    t = _token({"refresh_token": refresh_token, "client_id": s.google_client_id, "client_secret": s.google_client_secret, "grant_type": "refresh_token"})
    _cache[refresh_token] = (t["access_token"], time.time() + int(t.get("expires_in", 3000)))
    return t["access_token"]
