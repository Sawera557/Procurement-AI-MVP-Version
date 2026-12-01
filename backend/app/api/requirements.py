from __future__ import annotations

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Requirement
from ..services import approvals as appr
from ..services import lots as lots_svc
from ..services import req_defaults
from ..services import req_normalize
from ..services import requirements as req_svc, workflow
from .projects import project_detail
from .common import get_project, router, row


# =============================================================== requirements
@router.get("/projects/{pid}/requirements")
def list_requirements(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    out = []
    for r in db.scalars(select(Requirement).where(Requirement.project_id == pid).order_by(Requirement.id)):
        s = req_defaults.for_requirement(r)  # what the screen pre-ticks as a pass/fail gate, and why
        out.append({**row(r), "suggested_non_negotiable": s["suggested"], "suggestion_reason": s["reason"]})
    return out


@router.post("/projects/{pid}/requirements/extract")
def reextract(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    created = req_svc.extract_requirements(db, p)
    db.commit()
    return {"count": len(created)}


class ReqPatch(BaseModel):
    text: str | None = None
    category: str | None = None
    non_negotiable: bool | None = None
    constraint: dict | None = None
    label: str | None = None
    value: str | None = None
    unit: str | None = None
    operator: str | None = None
    priority: str | None = None


@router.patch("/requirements/{rid}")
def patch_requirement(rid: int, body: ReqPatch, db: Session = Depends(get_db)):
    r = db.get(Requirement, rid)
    if not r:
        raise HTTPException(404)
    data = body.model_dump(exclude_none=True)
    if data.get("operator", "") not in ("", ">=", "<=", "="):
        raise HTTPException(400, "operator must be >=, <= or =")
    if data.get("priority", "info") not in req_normalize.PRIORITIES:
        raise HTTPException(400, "priority must be mandatory, preferred or info")
    for k, v in data.items():
        setattr(r, k, v)
    if "priority" in data:
        r.mandatory = r.priority == "mandatory"
    if {"label", "value", "unit", "operator"} & data.keys():  # the manager clarified it: re-validate instead of keeping stale warnings
        norm = dict(r.normalized or {})
        if norm.get("kind") == "money" and r.unit:
            norm["currency"] = r.unit
        r.normalized = norm
        r.issues = req_normalize.validate_one({"label": r.label, "value": r.value, "unit": r.unit, "operator": r.operator,
                                               "norm": norm, "category": r.category, "generic": not r.label})
    db.commit()
    return row(r)


class ReqIn(BaseModel):
    category: str = "other"
    text: str
    non_negotiable: bool = True
    constraint: dict | None = None


@router.post("/projects/{pid}/requirements")
def add_requirement(pid: int, body: ReqIn, db: Session = Depends(get_db)):
    from ..services.compliance import infer_constraint
    get_project(db, pid)
    r = Requirement(project_id=pid, category=body.category, text=body.text, mandatory=True, non_negotiable=body.non_negotiable,
                    constraint=body.constraint or infer_constraint(body.text, body.category))
    db.add(r)
    audit.log(db, "manager", "requirement_added", pid, "requirement", None, text=body.text)
    db.commit()
    return row(r)


class ConfirmIn(BaseModel):
    requirements: list[dict] = []  # [{id, non_negotiable, text?, constraint?}]
    extra: list[dict] = []         # [{category, text, constraint?}] e.g. budget, warranty not in documents
    nda_required: bool | None = None
    nda_signed: bool | None = None
    shareable: dict | None = None


@router.post("/projects/{pid}/requirements/confirm")
def confirm_requirements(pid: int, body: ConfirmIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    ap = appr.request(db, p, "requirements_confirmation", "Confirm non-negotiables, NDA and information sharing")
    try:
        res = appr.decide(db, ap.id, "approved", "manager", body.model_dump(exclude_none=True))
    except appr.ApprovalError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    workflow.submit(workflow.finish_decision, pid, res["send_email_ids"])
    return project_detail(pid, db)


class LotIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    requirement_ids: list[int] = []


class SplitIn(BaseModel):
    lots: list[LotIn] = Field(min_length=1, max_length=12)
    shared_ids: list[int] = []


@router.get("/projects/{pid}/lots/proposal")
def lots_proposal(pid: int, db: Session = Depends(get_db)):
    """Ask the AI how this specification divides into lots. Nothing is created until the manager confirms."""
    p = get_project(db, pid)
    prop = lots_svc.propose_lots(db, p)
    reqs = {r.id: r.text for r in db.scalars(select(Requirement).where(Requirement.project_id == pid))}
    for lot in prop["lots"]:
        lot["requirements"] = [reqs.get(i, "") for i in lot["requirement_ids"]]
    prop["shared"] = [reqs.get(i, "") for i in prop["shared_ids"]]
    return prop


@router.post("/projects/{pid}/lots/split")
def lots_split(pid: int, body: SplitIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    owned = {r.id for r in db.scalars(select(Requirement).where(Requirement.project_id == pid))}
    for lot in body.lots:
        if any(i not in owned for i in lot.requirement_ids):
            raise HTTPException(400, "A lot refers to a requirement that is not in this purchase")
    made = lots_svc.create_lots(db, p, [l.model_dump() for l in body.lots], [i for i in body.shared_ids if i in owned])
    db.commit()
    return {"package": p.package, "lots": [{"id": m.id, "name": m.name} for m in made]}
