from __future__ import annotations

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Vendor, VendorResponse, WorkerRun
from ..services.negotiation import DEFAULT_BOUNDS
from .common import get_project, router, row


# =============================================================== monitoring / negotiation
@router.get("/projects/{pid}/responses")
def responses(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    vnames = {v.id: v.name for v in db.scalars(select(Vendor).where(Vendor.project_id == pid))}
    return [{**row(r), "vendor_name": vnames.get(r.vendor_id, "")} for r in
            db.scalars(select(VendorResponse).where(VendorResponse.project_id == pid).order_by(VendorResponse.id.desc()))]


@router.get("/projects/{pid}/negotiation")
def get_bounds(pid: int, db: Session = Depends(get_db)):
    return {**DEFAULT_BOUNDS, **(get_project(db, pid).negotiation_bounds or {})}


class BoundsIn(BaseModel):
    approved: bool
    topics: list[str] = ["price", "delivery", "warranty"]
    max_discount_pct: float = Field(10, ge=0, le=50)
    max_rounds: int = Field(2, ge=1, le=5)
    auto_send: bool = False


@router.put("/projects/{pid}/negotiation")
def set_bounds(pid: int, body: BoundsIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    p.negotiation_bounds = body.model_dump()
    audit.log(db, "manager", "negotiation_bounds_set", pid, "project", pid, **body.model_dump())
    db.commit()
    return p.negotiation_bounds


@router.post("/projects/{pid}/workers/{name}/run")
def run_worker_now(pid: int, name: str):
    from ..workers.graphs import run_worker
    if name not in ("response_collection", "evaluation_negotiation"):
        raise HTTPException(404, "unknown worker")
    return run_worker(name)


@router.get("/workers/runs")
def worker_runs(db: Session = Depends(get_db)):
    return [row(r) for r in db.scalars(select(WorkerRun).order_by(WorkerRun.id.desc()).limit(30))]
