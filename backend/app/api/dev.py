from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..integrations import agentmail
from ..models import EmailMessage, OutreachEmail, Vendor
from ..services import inbox
from .common import router


# =============================================================== dev simulation (disabled unless DEV_MODE)
def _dev():
    if not get_settings().dev_mode:
        raise HTTPException(404)


class SimAttachment(BaseModel):
    filename: str
    content_base64: str


class SimReply(BaseModel):
    vendor_id: int
    body: str
    subject: str = "Re: Request for Quotation"
    attachments: list[SimAttachment] = []  # stored and read exactly as a real Gmail attachment would be


@router.post("/dev/projects/{pid}/simulate-reply")
def simulate_reply(pid: int, body: SimReply, db: Session = Depends(get_db)):
    """Inject a vendor reply on an already-approved, sent thread (for demos when Gmail is not connected)."""
    _dev()
    sent = db.scalar(select(OutreachEmail).where(OutreachEmail.project_id == pid, OutreachEmail.vendor_id == body.vendor_id,
                                                 OutreachEmail.status == "sent", OutreachEmail.thread_id != ""))
    if not sent:
        raise HTTPException(409, "No sent email thread for this vendor, the vendor must be approved and contacted first.")
    import base64
    import uuid

    from ..models import Project
    from ..services import responses
    v = db.get(Vendor, body.vendor_id)
    text, saved = body.body, []
    for a in body.attachments:
        entry, extra = responses.ingest_attachment(db, db.get(Project, pid), v.id, a.filename, base64.b64decode(a.content_base64))
        saved.append(entry)
        text += extra
    db.add(EmailMessage(project_id=pid, vendor_id=v.id, thread_id=sent.thread_id, message_id=f"sim-in-{uuid.uuid4().hex[:10]}",
                        direction="in", sender=sent.to_email, subject=body.subject, body=text, attachments=saved))
    db.commit()
    return {"ok": True}


@router.get("/dev/outbox")
def dev_outbox():
    _dev()
    return list(agentmail.OUTBOX)


@router.post("/dev/agentmail/inbound")
def dev_agentmail_inbound(payload: dict[str, Any], db: Session = Depends(get_db)):
    _dev()
    import uuid
    payload.setdefault("message_id", f"dev-{uuid.uuid4().hex[:8]}")
    return {"reply": inbox.handle_inbound(db, payload)}
