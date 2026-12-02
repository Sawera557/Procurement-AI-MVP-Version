from __future__ import annotations

from fastapi import Depends, File, Form, HTTPException, Header, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Approval, Contract, Document, Project, Vendor
from ..services import contracts as contracts_svc
from ..services import documents as docs_svc
from ..services import export as export_svc
from ..services import reputation as reputation_svc
from ..services import selection, workflow
from .common import _own, check_legal_token, get_project, router, row


# =============================================================== selection / meetings / contracts
@router.get("/projects/{pid}/comparison")
def comparison(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    c = selection.build_comparison(db, p)
    db.commit()
    return c


@router.post("/projects/{pid}/vendors/research-reputation")
def research_reputation(pid: int, db: Session = Depends(get_db)):
    """Search the public web for reviews / testimonials / complaints about each shortlisted vendor. Results are stored verbatim with links."""
    p = get_project(db, pid)
    res = reputation_svc.research_shortlist(db, p)
    db.commit()
    return {"researched": res}


@router.get("/projects/{pid}/decision-pack")
def decision_pack(pid: int, db: Session = Depends(get_db)):
    """Printable HTML for the board and auditors (browser: Print > Save as PDF)."""
    from fastapi.responses import HTMLResponse

    from ..services import decision_pack as pack
    p = get_project(db, pid)
    html = pack.build_pack(db, p)
    audit.log(db, "manager", "decision_pack_generated", pid, "project", pid)
    db.commit()
    return HTMLResponse(html)


@router.get("/projects/{pid}/export.xlsx")
def export_xlsx(pid: int, db: Session = Depends(get_db)):
    """Excel report: every vendor found, the AI's ranking and scores, quotes, pros/cons/risks and the requirements. Also kept in storage."""
    p = get_project(db, pid)
    name, data, doc = export_svc.export_ranking(db, p)
    audit.log(db, "manager", "ranking_exported", pid, "document", doc.id, filename=name)
    db.commit()
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/projects/{pid}/prepare-selection")
def prepare_selection(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if p.stage != "monitoring":
        raise HTTPException(409, f"Selection can start from monitoring (current stage: {p.stage}).")
    p.stage, p.status = "selection", "Preparing final comparison"
    audit.log(db, "manager", "selection_started", pid, "project", pid)
    db.commit()
    try:  # pick up replies that arrived since the last scheduled poll, so "Compare now" never shows an empty table
        from ..services import responses
        responses.collect(db, p)
        db.commit()
    except Exception as exc:  # a mailbox hiccup must not block the comparison
        db.rollback()
        audit.log(db, "system", "collect_before_compare_failed", pid, "project", pid, error=str(exc)[:200])
        db.commit()
    workflow.advance_async(pid)
    return {"queued": True}


@router.post("/projects/{pid}/resume-monitoring")
def resume_monitoring(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if p.stage == "selection" and not p.selected_vendor_id:
        for ap in db.scalars(select(Approval).where(Approval.project_id == pid, Approval.type == "vendor_selection", Approval.status == "pending")):
            ap.status, ap.decided_by = "rejected", "manager"
        p.stage, p.status = "monitoring", "Monitoring vendor responses"
        db.commit()
    return {"stage": p.stage}


class MeetingIn(BaseModel):
    slots: list[str] = Field(min_length=1)
    note: str = ""


@router.post("/projects/{pid}/vendors/{vid}/meeting")
def meeting(pid: int, vid: int, body: MeetingIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    v = _own(db, Vendor, vid, pid)
    e, ap = contracts_svc.propose_meeting(db, p, v, body.slots, body.note)
    db.commit()
    return {"email_id": e.id, "approval_id": ap.id}


@router.get("/projects/{pid}/contracts")
def list_contracts(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    docs = {d.id: d.filename for d in db.scalars(select(Document).where(Document.project_id == pid))}
    vn = {v.id: v.name for v in db.scalars(select(Vendor).where(Vendor.project_id == pid))}
    return [{**row(c), "filename": docs.get(c.document_id, ""), "vendor_name": vn.get(c.vendor_id, "")} for c in
            db.scalars(select(Contract).where(Contract.project_id == pid).order_by(Contract.id.desc()))]


@router.post("/projects/{pid}/contracts")
async def upload_contract(pid: int, file: UploadFile = File(...), vendor_id: int | None = Form(None), db: Session = Depends(get_db)):
    p = get_project(db, pid)
    vid = vendor_id or p.selected_vendor_id
    if not vid:
        raise HTTPException(409, "A vendor must be selected by the manager before a contract is registered.")
    _own(db, Vendor, vid, pid)
    doc = docs_svc.store_document(db, p, file.filename or "contract", await file.read(), kind="contract", vendor_id=vid)
    c = contracts_svc.register_contract(db, p, vid, doc)
    db.commit()
    workflow.advance_async(pid)
    return row(c)


@router.post("/contracts/{cid}/analyze")
def reanalyze(cid: int, db: Session = Depends(get_db)):
    c = db.get(Contract, cid)
    if not c:
        raise HTTPException(404)
    contracts_svc.analyze_contract(db, c)
    db.commit()
    return row(c)


class LegalIn(BaseModel):
    decision: str  # approved | rejected | changes_requested
    by: str = Field(min_length=2)
    comment: str = ""


@router.post("/contracts/{cid}/legal-decision")
def legal_decision(cid: int, body: LegalIn, x_legal_token: str = Header(default=""), db: Session = Depends(get_db)):
    check_legal_token(x_legal_token)
    if body.decision not in ("approved", "rejected", "changes_requested"):
        raise HTTPException(400, "decision must be approved, rejected or changes_requested")
    c = db.get(Contract, cid)
    if not c:
        raise HTTPException(404)
    if c.status != "sent_to_legal":
        raise HTTPException(409, f"Contract is '{c.status}'; it must first be sent to legal (manager approval required).")
    p = db.get(Project, c.project_id)
    contracts_svc.record_legal_decision(db, p, c, body.decision, body.by, body.comment)
    for ap in db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.type == "legal_review", Approval.status == "pending")):
        ap.status = "approved" if body.decision == "approved" else "rejected"
        ap.decided_by, ap.comment, ap.decided_at = f"legal:{body.by}", body.comment, __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    db.commit()
    workflow.advance_async(p.id)
    return row(c)


class ActIn(BaseModel):
    status: str  # applies | not_applicable | unconfirmed
    notes: str = ""
    by: str = Field(min_length=2)


@router.put("/projects/{pid}/legal-act")
def legal_act(pid: int, body: ActIn, x_legal_token: str = Header(default=""), db: Session = Depends(get_db)):
    check_legal_token(x_legal_token)
    if body.status not in ("applies", "not_applicable", "unconfirmed"):
        raise HTTPException(400, "invalid status")
    p = get_project(db, pid)
    p.legal_act_status, p.legal_act_notes = body.status, body.notes
    audit.log(db, "legal", "procurement_act_2023_status", pid, "project", pid, status=body.status, by=body.by, notes=body.notes)
    db.commit()
    workflow.advance_async(pid)
    return {"legal_act_status": p.legal_act_status}
