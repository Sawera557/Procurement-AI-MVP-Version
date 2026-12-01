from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Approval, Project, Vendor
from ..services import blockers as blockers_svc
from ..services import chasers
from .common import router

STAGE_LABEL = {"requirements": "Understanding the spec", "vendor_discovery": "Finding suppliers", "evaluation": "Ranking suppliers",
               "outreach": "Contacting suppliers", "monitoring": "Collecting quotes", "selection": "Choosing a supplier",
               "contract": "Contract and legal", "closed": "Done"}


def deadline_state(deadline: datetime | None, today: date | None = None) -> tuple[int | None, bool]:
    """(days left, overdue). Days left is negative once the deadline has passed."""
    if deadline is None:
        return None, False
    left = (deadline.date() - (today or datetime.now(timezone.utc).date())).days
    return left, left < 0


def urgency(row: dict) -> int:
    """Lower sorts first: things waiting on the manager, then overdue, then close deadlines, then chasers, then the rest."""
    if row["pending_approvals"]:
        return 0
    if row["overdue"]:
        return 1
    if row["days_left"] is not None and row["days_left"] <= 3:
        return 2
    if row["chasers_due"]:
        return 3
    return 4 if row["blocked"] else 5


@router.get("/pipeline")
def pipeline(db: Session = Depends(get_db)):
    """Every open purchase with what it needs next, most urgent first: the manager's daily worklist."""
    out = []
    for p in db.scalars(select(Project).where(Project.archived.is_(False), Project.stage != "closed").order_by(Project.id.desc())):
        pend = db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.status == "pending")).all()
        by: dict[str, int] = {}
        for v in db.scalars(select(Vendor.status).where(Vendor.project_id == p.id)):
            by[v] = by.get(v, 0) + 1
        summ = blockers_svc.summary(blockers_svc.project_blockers(db, p))
        left, overdue = deadline_state(p.rfq_deadline)
        due = len(chasers.due_vendors(db, p)) if p.stage == "monitoring" else 0
        row = {"id": p.id, "name": p.name, "package": p.package, "stage": p.stage, "stage_label": STAGE_LABEL.get(p.stage, p.stage),
               "pending_approvals": len(pend), "pending_titles": [a.title for a in pend][:3], "blocked": summ["blocked"],
               "headline": summ["headline"] if summ["blocked"] else p.status, "rfq_deadline": p.rfq_deadline.date().isoformat() if p.rfq_deadline else None,
               "days_left": left, "overdue": overdue, "contacted": by.get("contacted", 0), "responded": by.get("responded", 0),
               "chasers_due": due, "updated_at": p.updated_at}
        row["urgency"] = urgency(row)
        out.append(row)
    out.sort(key=lambda r: (r["urgency"], r["days_left"] if r["days_left"] is not None else 9999, -r["id"]))
    return out


@router.post("/projects/{pid}/chase")
def chase_now(pid: int, db: Session = Depends(get_db)):
    """Draft chasers for suppliers who have gone quiet now (the daily job does this too). Needs the manager's approval to send."""
    from .common import get_project
    p = get_project(db, pid)
    n = chasers.draft_chasers(db, p)
    db.commit()
    return {"drafted": n}
