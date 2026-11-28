from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import get_db, session_scope
from .integrations import agentmail, maton
from .models import (Approval, AuditLog, ChatMessage, Contract, Document, EmailMessage, OutreachEmail, Project,
                     Requirement, Vendor, VendorResponse, WorkerRun)
from .services import approvals as appr
from .services import chat as chat_svc
from .services import guide as guide_svc
from .services import contracts as contracts_svc
from .services import documents as docs_svc
from .services import evaluation, inbox, outreach, requirements as req_svc, selection, vendors as vendor_svc, workflow
from .services.negotiation import DEFAULT_BOUNDS


def require_token(authorization: str = Header(default="")):
    token = get_settings().api_token
    if token and not hmac.compare_digest(authorization.removeprefix("Bearer ").strip(), token):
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
    required = get_settings().legal_token
    if required and not hmac.compare_digest(token or "", required):
        raise HTTPException(403, "Legal token required for this action")


@public.get("/health")
def health():
    s = get_settings()
    return {"ok": True, "integrations": {"llm": bool(s.anthropic_api_key or s.gemini_api_key or s.nvidia_api_key), "maton_gmail": maton.live(),
                                         "agentmail": agentmail.live(), "google_search": bool(s.google_api_key and s.google_cse_id),
                                         "google_maps": bool(s.google_api_key), "apollo": bool(s.apollo_api_key),
                                         "nuextract": bool(s.nuextract_url or s.nuextract_api_key), "uk_find_a_tender": s.find_tender_enabled, "reevol": s.reevol_enabled, "companies_house": bool(s.company_info_api)},
            "legal_act_gate": s.require_legal_act_confirmation, "dev_mode": s.dev_mode}


# =============================================================== projects
class ProjectIn(BaseModel):
    name: str = Field(min_length=2)
    description: str = ""
    manager_email: str = ""


@router.post("/projects")
def create_project(body: ProjectIn, db: Session = Depends(get_db)):
    p = Project(name=body.name, description=body.description,
                manager_email=(body.manager_email or (get_settings().manager_email_list or [""])[0]).lower())
    db.add(p)
    db.flush()
    audit.log(db, "manager", "project_created", p.id, "project", p.id, name=p.name)
    db.commit()
    return project_detail(p.id, db)


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)):
    out = []
    for p in db.scalars(select(Project).order_by(Project.id.desc())):
        pending = len(db.scalars(select(Approval.id).where(Approval.project_id == p.id, Approval.status == "pending")).all())
        out.append({**row(p), "pending_approvals": pending})
    return out


@router.get("/projects/{pid}")
def project_detail(pid: int, db: Session = Depends(get_db)):
    db.expire_all()  # background workflow steps may have advanced the project since this session loaded it
    p = get_project(db, pid)
    pending = db.scalars(select(Approval).where(Approval.project_id == pid, Approval.status == "pending").order_by(Approval.id)).all()
    return {**row(p), "setup": outreach.setup_status(db, p), "pending_approvals": [row(a) for a in pending],
            "legal_act_gate": get_settings().require_legal_act_confirmation,
            "open_questions": req_svc.open_questions(db, p) if p.stage == "requirements" else []}


class SettingsIn(BaseModel):
    nda_required: bool | None = None
    nda_signed: bool | None = None
    shareable: dict | None = None
    signature: str | None = None
    email_template: str | None = None
    manager_email: str | None = None


@router.patch("/projects/{pid}/settings")
def update_settings(pid: int, body: SettingsIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    changed = {}
    for k, v in body.model_dump(exclude_none=True).items():
        if k == "shareable":
            v = req_svc.sanitize_shareable(v)
        setattr(p, k, v.lower() if k == "manager_email" else v)
        changed[k] = v
    audit.log(db, "manager", "settings_updated", pid, "project", pid, **changed)
    db.commit()
    workflow.advance_async(pid)
    return project_detail(pid, db)


@router.post("/projects/{pid}/advance")
def advance(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    workflow.advance_async(pid)
    return {"queued": True}


# =============================================================== documents
@router.post("/projects/{pid}/documents")
async def upload_document(pid: int, file: UploadFile = File(...), kind: str = Form("technical"), db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if kind not in ("technical", "template", "other"):
        raise HTTPException(400, "kind must be technical, template or other (use the vendors/contracts endpoints for those)")
    data = await file.read()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "File too large (50MB max)")
    doc = docs_svc.store_document(db, p, file.filename or "upload", data, kind=kind)
    if kind == "template":
        p.email_template = doc.text
    db.commit()
    workflow.advance_async(pid)
    return {**row(doc, ("text",)), "chars": len(doc.text), "warning": None if doc.text.strip() else
            "No text could be extracted (scanned file? install Tesseract for OCR)."}


class SheetIn(BaseModel):
    url: str
    kind: str = "technical"  # technical | vendor_list


def _sheet_id(url: str) -> str:
    import re
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if not m:
        raise HTTPException(400, "Not a Google Sheets URL")
    return m.group(1)


@router.post("/projects/{pid}/documents/google-sheet")
def import_sheet(pid: int, body: SheetIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    try:
        rows = maton.sheets_get_rows(_sheet_id(body.url))
    except maton.MatonError as exc:
        raise HTTPException(400, str(exc))
    text = docs_svc.rows_to_text(rows)
    kind = "vendor_list" if body.kind == "vendor_list" else "technical"
    doc = docs_svc.store_document(db, p, f"Google Sheet {_sheet_id(body.url)[:8]}", text.encode(), kind=kind,
                                  source="google_sheet", text=text)
    result = None
    if kind == "vendor_list":
        result = _after_vendor_list(db, p, doc)
    db.commit()
    workflow.advance_async(pid)
    return {**row(doc, ("text",)), "import": result}


@router.get("/projects/{pid}/documents")
def list_documents(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [{**row(d, ("text",)), "chars": len(d.text)} for d in
            db.scalars(select(Document).where(Document.project_id == pid).order_by(Document.id))]


class DocPatch(BaseModel):
    approved_for_sharing: bool | None = None
    confidential: bool | None = None


@router.patch("/documents/{did}")
def patch_document(did: int, body: DocPatch, db: Session = Depends(get_db)):
    d = db.get(Document, did)
    if not d:
        raise HTTPException(404)
    p = db.get(Project, d.project_id)
    if body.approved_for_sharing is not None:
        if body.approved_for_sharing and p.nda_required is None:
            raise HTTPException(409, "Answer the NDA question first, documents can only be approved for sharing once it is known.")
        d.approved_for_sharing = body.approved_for_sharing
        audit.log(db, "manager", "document_sharing_set", p.id, "document", d.id, approved=body.approved_for_sharing)
    if body.confidential is not None:
        d.confidential = body.confidential
    db.commit()
    workflow.advance_async(p.id)
    return row(d, ("text",))


# =============================================================== requirements
@router.get("/projects/{pid}/requirements")
def list_requirements(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [row(r) for r in db.scalars(select(Requirement).where(Requirement.project_id == pid).order_by(Requirement.id))]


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


@router.patch("/requirements/{rid}")
def patch_requirement(rid: int, body: ReqPatch, db: Session = Depends(get_db)):
    r = db.get(Requirement, rid)
    if not r:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(r, k, v)
    db.commit()
    return row(r)


class ReqIn(BaseModel):
    category: str = "other"
    text: str
    non_negotiable: bool = True
    constraint: dict | None = None


@router.post("/projects/{pid}/requirements")
def add_requirement(pid: int, body: ReqIn, db: Session = Depends(get_db)):
    from .services.compliance import infer_constraint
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


# =============================================================== vendors
def _after_vendor_list(db: Session, p: Project, doc: Document) -> dict:
    result = vendor_svc.import_vendor_list(db, p, doc)
    if p.vendor_source is None:
        p.vendor_source = "upload"
    for ap in db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.type == "vendor_source",
                                                Approval.status == "pending")):
        ap.status, ap.decided_by, ap.decision_data = "approved", "manager", {"mode": "upload"}
    return result


@router.post("/projects/{pid}/vendors/upload")
async def upload_vendor_list(pid: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    p = get_project(db, pid)
    doc = docs_svc.store_document(db, p, file.filename or "vendors", await file.read(), kind="vendor_list")
    result = _after_vendor_list(db, p, doc)
    db.commit()
    workflow.advance_async(pid)
    return result


@router.post("/projects/{pid}/vendors/discover")
def discover(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if p.vendor_source is None or p.vendor_source == "upload":
        p.vendor_source = "discover" if p.vendor_source is None else p.vendor_source
    for ap in db.scalars(select(Approval).where(Approval.project_id == pid, Approval.type == "vendor_source", Approval.status == "pending")):
        ap.status, ap.decided_by, ap.decision_data = "approved", "manager", {"mode": "discover"}
    res = vendor_svc.discover_vendors(db, p)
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


@router.post("/projects/{pid}/vendors/rescore")
def rescore(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    evaluation.score_vendors(db, p, reshortlist=p.stage in ("evaluation", "outreach"))
    db.commit()
    return list_vendors(pid, db)


# =============================================================== outreach
@router.get("/projects/{pid}/outreach/setup")
def outreach_setup(pid: int, db: Session = Depends(get_db)):
    return outreach.setup_status(db, get_project(db, pid))


class GmailIn(BaseModel):
    address: str = ""


@router.post("/projects/{pid}/outreach/connect-gmail")
def connect_gmail(pid: int, body: GmailIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    try:
        prof = maton.gmail_profile()
    except maton.MatonError as exc:
        raise HTTPException(400, f"Maton could not reach Gmail: {exc}")
    p.gmail_address = prof.get("emailAddress") or body.address
    if not p.gmail_address:
        raise HTTPException(400, "Provide the Gmail address (Maton is not configured, so it cannot be detected).")
    p.gmail_connected = True
    audit.log(db, "manager", "gmail_connected", pid, "project", pid, address=p.gmail_address, simulated=not maton.live())
    db.commit()
    workflow.advance_async(pid)
    return {"address": p.gmail_address, "simulated": not maton.live()}


@router.post("/projects/{pid}/outreach/template/generate")
def gen_template(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    t = outreach.generate_template(db, p)
    db.commit()
    workflow.advance_async(pid)
    return {"template": t}


@router.post("/projects/{pid}/outreach/redraft")
def redraft(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    for e in db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == pid, OutreachEmail.kind == "outreach",
                                                    OutreachEmail.status == "draft")):
        e.status = "rejected"
    db.commit()
    workflow.advance_async(pid)
    return {"queued": True}


@router.get("/projects/{pid}/emails")
def list_emails(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    vnames = {v.id: v.name for v in db.scalars(select(Vendor).where(Vendor.project_id == pid))}
    return [{**row(e), "vendor_name": vnames.get(e.vendor_id, "")} for e in
            db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == pid).order_by(OutreachEmail.id))]


class EmailPatch(BaseModel):
    subject: str | None = None
    body: str | None = None
    to_email: str | None = None


@router.patch("/emails/{eid}")
def patch_email(eid: int, body: EmailPatch, db: Session = Depends(get_db)):
    e = db.get(OutreachEmail, eid)
    if not e:
        raise HTTPException(404)
    if e.status != "draft":
        raise HTTPException(409, f"Only drafts can be edited (this one is {e.status}).")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(e, k, v)
    e.error = ""
    audit.log(db, "manager", "email_edited", e.project_id, "email", e.id)
    db.commit()
    return row(e)


@router.get("/projects/{pid}/threads")
def thread_messages(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [row(m) for m in db.scalars(select(EmailMessage).where(EmailMessage.project_id == pid).order_by(EmailMessage.id))]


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
    from .workers.graphs import run_worker
    if name not in ("response_collection", "evaluation_negotiation"):
        raise HTTPException(404, "unknown worker")
    return run_worker(name)


@router.get("/workers/runs")
def worker_runs(db: Session = Depends(get_db)):
    return [row(r) for r in db.scalars(select(WorkerRun).order_by(WorkerRun.id.desc()).limit(30))]


# =============================================================== selection / meetings / contracts
@router.get("/projects/{pid}/comparison")
def comparison(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    c = selection.build_comparison(db, p)
    db.commit()
    return c


@router.post("/projects/{pid}/prepare-selection")
def prepare_selection(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if p.stage != "monitoring":
        raise HTTPException(409, f"Selection can start from monitoring (current stage: {p.stage}).")
    p.stage, p.status = "selection", "Preparing final comparison"
    audit.log(db, "manager", "selection_started", pid, "project", pid)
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


# =============================================================== AgentMail webhook
@public.post("/agentmail/webhook")
def agentmail_webhook(payload: dict[str, Any]):
    """Receives AgentMail `message.received` events. Only emails from registered managers are acted upon."""
    msg = payload.get("message") or payload.get("data") or payload
    with session_scope() as db:
        inbox.handle_inbound(db, msg)
    return {"ok": True}


# =============================================================== dev simulation (disabled unless DEV_MODE)
def _dev():
    if not get_settings().dev_mode:
        raise HTTPException(404)


class SimReply(BaseModel):
    vendor_id: int
    body: str
    subject: str = "Re: Request for Quotation"


@router.post("/dev/projects/{pid}/simulate-reply")
def simulate_reply(pid: int, body: SimReply, db: Session = Depends(get_db)):
    """Inject a vendor reply on an already-approved, sent thread (for demos when Gmail is not connected)."""
    _dev()
    sent = db.scalar(select(OutreachEmail).where(OutreachEmail.project_id == pid, OutreachEmail.vendor_id == body.vendor_id,
                                                 OutreachEmail.status == "sent", OutreachEmail.thread_id != ""))
    if not sent:
        raise HTTPException(409, "No sent email thread for this vendor, the vendor must be approved and contacted first.")
    import uuid
    v = db.get(Vendor, body.vendor_id)
    db.add(EmailMessage(project_id=pid, vendor_id=v.id, thread_id=sent.thread_id, message_id=f"sim-in-{uuid.uuid4().hex[:10]}",
                        direction="in", sender=sent.to_email, subject=body.subject, body=body.body))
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
