from __future__ import annotations

from typing import Any

from ..db import session_scope
from ..services import inbox
from .common import public


# =============================================================== AgentMail webhook
@public.post("/agentmail/webhook")
def agentmail_webhook(payload: dict[str, Any]):
    """Receives AgentMail `message.received` events. Only emails from registered managers are acted upon."""
    msg = payload.get("message") or payload.get("data") or payload
    with session_scope() as db:
        inbox.handle_inbound(db, msg)
    return {"ok": True}
