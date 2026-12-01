from __future__ import annotations

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditLog, ChatMessage
from ..services import chat as chat_svc
from ..services import guide as guide_svc
from .common import get_project, router, row


# =============================================================== chat / audit
class ChatIn(BaseModel):
    message: str = Field(min_length=1)
    voice: bool = False


@router.get("/projects/{pid}/chat")
def chat_history(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [row(m) for m in db.scalars(select(ChatMessage).where(ChatMessage.project_id == pid).order_by(ChatMessage.id))]


@router.post("/projects/{pid}/chat")
def chat(pid: int, body: ChatIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    reply = chat_svc.handle_message(db, p, body.message, channel="voice" if body.voice else "web", voice=body.voice)
    return {"reply": reply}


@router.get("/projects/{pid}/guide")
def guide(pid: int, db: Session = Depends(get_db)):
    db.expire_all()
    return guide_svc.guide(db, get_project(db, pid))


@router.get("/projects/{pid}/audit")
def audit_log(pid: int, limit: int = 200, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [row(a) for a in db.scalars(select(AuditLog).where(AuditLog.project_id == pid).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))]
