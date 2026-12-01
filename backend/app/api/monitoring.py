from __future__ import annotations

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Vendor, VendorResponse, WorkerRun
from ..services.negotiation import DEFAULT_BOUNDS
from .common import _own, get_project, router, row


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


class QuoteIn(BaseModel):
    price: float | None = Field(default=None, gt=0)
    currency: str = ""
    delivery_days: int | None = Field(default=None, gt=0)
    warranty_months: int | None = Field(default=None, gt=0)
    annual_running_cost: float | None = Field(default=None, ge=0)  # energy, consumables, maintenance per year
    lifetime_years: int | None = Field(default=None, gt=0, le=50)


@router.put("/projects/{pid}/vendors/{vid}/quote")
def confirm_quote(pid: int, vid: int, body: QuoteIn, db: Session = Depends(get_db)):
    """The manager checks or corrects the figures read from a supplier's reply. Recorded as a new, verified response so the
    original extraction stays on file, and the supplier is re-ranked straight away."""
    from ..services import evaluation
    get_project(db, pid)
    v = _own(db, Vendor, vid, pid)
    from ..services.compliance import merged_response_data
    data = {k: val for k, val in body.model_dump().items() if val not in (None, "")}
    if not data:
        raise HTTPException(400, "Enter at least one figure")
    sources = {**(merged_response_data(db, vid).get("sources") or {}),  # keep where the other figures came from; edited ones now say so
               **{k: {"text": "Confirmed by the manager", "file": ""} for k in data if k in ("price", "delivery_days", "warranty_months")}}
    db.add(VendorResponse(project_id=pid, vendor_id=vid, extracted={**data, "sources": sources, "price_confidence": "high", "verified_by_manager": True}, missing=[]))
    if v.status in ("candidate", "shortlisted", "contacted"):
        v.status = "responded"
    audit.log(db, "manager", "quote_confirmed", pid, "vendor", vid, **data)
    evaluation.score_vendors(db, get_project(db, pid), reshortlist=False)
    db.commit()
    return {"ok": True, "vendor_id": vid, **data}
