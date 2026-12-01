from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Approval, Document, Project
from ..services import vendors as vendor_svc


def _same(a: str, b: str) -> bool:
    """Constant-time compare on bytes: hmac.compare_digest raises TypeError (a 500) on non-ASCII str input."""
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def require_token(authorization: str = Header(default="")):
    """Fail closed: with no API_TOKEN the API is only open in DEV_MODE, never silently in production."""
    s = get_settings()
    if not s.api_token:
        if s.dev_mode:
            return
        raise HTTPException(503, "API authentication is not configured. Set API_TOKEN on the server (or DEV_MODE=true for local development).")
    if not _same(authorization.removeprefix("Bearer ").strip(), s.api_token):
        raise HTTPException(401, "Invalid or missing API token")


router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])
public = APIRouter(prefix="/api")


def row(o, exclude: tuple[str, ...] = ()) -> dict:
    return {c.key: getattr(o, c.key) for c in sa_inspect(o).mapper.column_attrs if c.key not in exclude}


def get_project(db: Session, pid: int) -> Project:
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


def _own(db, model, id_, pid):
    o = db.get(model, id_)
    if not o or getattr(o, "project_id", pid) != pid:
        raise HTTPException(404, f"{model.__name__} not found")
    return o


def check_legal_token(token: str):
    s = get_settings()
    if not s.legal_token:
        if s.dev_mode:
            return
        raise HTTPException(503, "LEGAL_TOKEN is not configured, so legal decisions cannot be recorded safely.")
    if not _same(token, s.legal_token):
        raise HTTPException(403, "Legal token required for this action")


def _after_vendor_list(db: Session, p: Project, doc: Document) -> dict:
    result = vendor_svc.import_vendor_list(db, p, doc)
    if p.vendor_source is None:
        p.vendor_source = "upload"
    for ap in db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.type == "vendor_source",
                                                Approval.status == "pending")):
        ap.status, ap.decided_by, ap.decision_data = "approved", "manager", {"mode": "upload"}
    return result
