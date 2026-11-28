"""AgentMail: the AI employee's own mailbox (procure-ai@agentmail.to) for manager communication."""
import logging
from collections import deque

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)
OUTBOX: deque = deque(maxlen=200)  # visible via /api/dev/outbox when running unconfigured


def live() -> bool:
    return bool(get_settings().agentmail_api_key)


def _h():
    return {"Authorization": f"Bearer {get_settings().agentmail_api_key}"}


def _base() -> str:
    s = get_settings()
    return f"{s.agentmail_base_url.rstrip('/')}/inboxes/{s.agentmail_inbox}"


def send(to: str, subject: str, text: str, reply_to_message_id: str = "") -> dict:
    from ..services.owner import allowed_recipient
    if not allowed_recipient(to):  # AgentMail is the owner channel only; vendors are contacted via Gmail (Maton)
        raise PermissionError(f"AgentMail may only write to registered managers or GMT legal, not {to!r}")
    if not live():
        OUTBOX.append({"to": to, "subject": subject, "text": text})
        return {"simulated": True}
    if reply_to_message_id:
        r = httpx.post(f"{_base()}/messages/{reply_to_message_id}/reply", headers=_h(), json={"text": text}, timeout=30)
    else:
        r = httpx.post(f"{_base()}/messages/send", headers=_h(),
                       json={"to": [to], "subject": subject, "text": text}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"AgentMail send failed {r.status_code}: {r.text[:200]}")
    return r.json()


def list_messages(limit: int = 30) -> list[dict]:
    if not live():
        return []
    r = httpx.get(f"{_base()}/messages", headers=_h(), params={"limit": limit}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"AgentMail list failed {r.status_code}: {r.text[:200]}")
    data = r.json()
    return data.get("messages", data if isinstance(data, list) else [])


def get_message(message_id: str) -> dict:
    r = httpx.get(f"{_base()}/messages/{message_id}", headers=_h(), timeout=30)
    r.raise_for_status()
    return r.json()


def normalize(m: dict) -> dict:
    """Accepts AgentMail message objects (webhook or API) and returns a flat dict."""
    frm = m.get("from_") or m.get("from") or ""
    if isinstance(frm, list):
        frm = frm[0] if frm else ""
    if isinstance(frm, dict):
        frm = frm.get("email", "")
    to = m.get("to") or []
    return {"message_id": m.get("message_id") or m.get("id") or "", "thread_id": m.get("thread_id", ""),
            "from": str(frm), "to": to, "subject": m.get("subject", "") or "",
            "text": m.get("text") or m.get("extracted_text") or m.get("preview") or "",
            "attachments": [a for a in (m.get("attachments") or []) if isinstance(a, dict)]}


def download_attachment(message_id: str, att: dict) -> bytes:
    """Fetch an attachment of a received message (AgentMail returns metadata + a download_url)."""
    aid = att.get("attachment_id") or att.get("id") or ""
    r = httpx.get(f"{_base()}/messages/{message_id}/attachments/{aid}", headers=_h(), timeout=60, follow_redirects=True)
    r.raise_for_status()
    if "json" in r.headers.get("content-type", ""):
        url = r.json().get("download_url")
        if url:
            d = httpx.get(url, timeout=120, follow_redirects=True)
            d.raise_for_status()
            return d.content
    return r.content
