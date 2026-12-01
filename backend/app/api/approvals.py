from __future__ import annotations

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Approval, OutreachEmail, Vendor
from ..services import approvals as appr
from ..services import workflow
from .common import get_project, router, row


# =============================================================== approvals
@router.get("/projects/{pid}/approvals")
def list_approvals(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    out = []
    for a in db.scalars(select(Approval).where(Approval.project_id == pid).order_by(Approval.id.desc())):
        item = row(a)
        ids = a.payload.get("email_ids")
        if ids:
            item["emails"] = [{**row(e), "vendor_name": (db.get(Vendor, e.vendor_id).name if db.get(Vendor, e.vendor_id) else "")}
                              for e in db.scalars(select(OutreachEmail).where(OutreachEmail.id.in_(ids)))]
        out.append(item)
    return out


class DecisionIn(BaseModel):
    decision: str
    data: dict = {}
    comment: str = ""
    decided_by: str = "manager"


@router.post("/approvals/{aid}/decide")
def decide(aid: int, body: DecisionIn, db: Session = Depends(get_db)):
    ap = db.get(Approval, aid)
    if not ap:
        raise HTTPException(404)
    if ap.type == "legal_review":
        raise HTTPException(403, "Legal approvals are recorded by GMT legal on the contract (legal-decision endpoint).")
    try:
        res = appr.decide(db, aid, body.decision, "manager", body.data, body.comment)
    except appr.ApprovalError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    db.commit()
    workflow.submit(workflow.finish_decision, ap.project_id, res["send_email_ids"])
    return row(db.get(Approval, aid))
