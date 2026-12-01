from __future__ import annotations

from fastapi import Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Approval, Project, Vendor
from ..services import documents as docs_svc
from ..services import diligence, evaluation, vendors as vendor_svc, workflow
from ..services.compliance import merged_response_data
from ..services import vendor_quality as vq
from .common import _after_vendor_list, get_project, router, row


# =============================================================== vendors
@router.post("/projects/{pid}/vendors/upload")
async def upload_vendor_list(pid: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    p = get_project(db, pid)
    doc = docs_svc.store_document(db, p, file.filename or "vendors", await file.read(), kind="vendor_list")
    result = _after_vendor_list(db, p, doc)
    db.commit()
    workflow.advance_async(pid)
    return result


@router.post("/projects/{pid}/vendors/discover")
def discover(pid: int, region: str = "uk", db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if p.vendor_source is None or p.vendor_source == "upload":
        p.vendor_source = "discover" if p.vendor_source is None else p.vendor_source
    for ap in db.scalars(select(Approval).where(Approval.project_id == pid, Approval.type == "vendor_source", Approval.status == "pending")):
        ap.status, ap.decided_by, ap.decision_data = "approved", "manager", {"mode": "discover"}
    res = vendor_svc.discover_vendors(db, p, region=region)
    db.commit()
    workflow.advance_async(pid)
    return res


class VendorIn(BaseModel):
    name: str
    website: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    previous_gmt_relationship: bool = False
    relationship_notes: str = ""


@router.post("/projects/{pid}/vendors")
def add_vendor(pid: int, body: VendorIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    v = vendor_svc.add_vendor(db, p, **body.model_dump())
    if p.vendor_source is None:
        p.vendor_source = "upload"
    db.commit()
    return vendor_out(v)


def vendor_out(v: Vendor) -> dict:
    return {**row(v), "evidence": [row(e) for e in v.evidence]}


@router.get("/projects/{pid}/vendors")
def list_vendors(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    vs = db.scalars(select(Vendor).where(Vendor.project_id == pid)).all()
    fresh = [v for v in vs if not v.diligence]
    for v in fresh:  # a supplier added since the last scoring still shows its due-diligence result straight away
        v.diligence = diligence.screen(db, v, merged_response_data(db, v.id).get("certifications"))
    if fresh:
        db.commit()
    vs.sort(key=lambda v: (v.rank is None, v.rank or 0, v.id))
    return [vendor_out(v) for v in vs]


class VendorPatch(BaseModel):
    name: str | None = None
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    previous_gmt_relationship: bool | None = None
    relationship_notes: str | None = None
    status: str | None = None


@router.patch("/vendors/{vid}")
def patch_vendor(vid: int, body: VendorPatch, db: Session = Depends(get_db)):
    v = db.get(Vendor, vid)
    if not v:
        raise HTTPException(404)
    if body.status and body.status not in ("candidate", "shortlisted", "rejected"):
        raise HTTPException(400, "Status can only be set to candidate, shortlisted or rejected here (selection requires an approval).")
    for k, val in body.model_dump(exclude_none=True).items():
        setattr(v, k, val)
    audit.log(db, "manager", "vendor_updated", v.project_id, "vendor", v.id, **body.model_dump(exclude_none=True))
    db.commit()
    return vendor_out(v)


@router.post("/vendors/{vid}/enrich")
def enrich_one(vid: int, db: Session = Depends(get_db)):
    """Re-run identity enrichment (Companies House, website, Apollo) and qualification for one vendor."""
    v = db.get(Vendor, vid)
    if not v:
        raise HTTPException(404)
    vendor_svc.enrich_vendor(db, v)
    vendor_svc.verify_company(db, v)
    p = db.get(Project, v.project_id)
    v.qualification = {}
    vq.qualify_all(db, p)
    db.commit()
    return vendor_out(v)


@router.post("/projects/{pid}/vendors/rescore")
def rescore(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    evaluation.score_vendors(db, p, reshortlist=p.stage in ("evaluation", "outreach"))
    db.commit()
    return list_vendors(pid, db)


class PrioritiesIn(BaseModel):
    preset: str = ""  # balanced | lowest_price | fastest_delivery | lowest_risk
    weights: dict[str, float] = {}  # or custom: technical, cost, delivery, reputation, relationship (any scale; normalised)


def _priorities_out(p: Project) -> dict:
    w = evaluation.weights_for(p)
    active = next((k for k, pr in evaluation.PRESETS.items() if all(abs(pr[f] - w[f]) < 0.005 for f in evaluation.WEIGHTS)), "custom")
    return {"weights": {k: round(v, 3) for k, v in w.items()}, "active": active,
            "presets": [{"key": k, "label": pr["label"]} for k, pr in evaluation.PRESETS.items()]}


@router.get("/projects/{pid}/priorities")
def get_priorities(pid: int, db: Session = Depends(get_db)):
    return _priorities_out(get_project(db, pid))


@router.put("/projects/{pid}/priorities")
def set_priorities(pid: int, body: PrioritiesIn, db: Session = Depends(get_db)):
    """What matters most for this purchase. Re-scores every supplier straight away."""
    p = get_project(db, pid)
    if body.preset:
        if body.preset not in evaluation.PRESETS:
            raise HTTPException(400, "Unknown preset")
        new = {k: evaluation.PRESETS[body.preset][k] for k in evaluation.WEIGHTS}
    else:
        new = {k: max(0.0, float(body.weights.get(k, 0))) for k in evaluation.WEIGHTS}
        if sum(new.values()) <= 0:
            raise HTTPException(400, "Give at least one priority a weight above zero")
    p.score_weights = new
    audit.log(db, "manager", "priorities_changed", pid, "project", pid, preset=body.preset or "custom")
    evaluation.score_vendors(db, p, reshortlist=p.stage in ("evaluation", "outreach"))
    db.commit()
    return _priorities_out(p)
