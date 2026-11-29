from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import audit, security
from .config import get_settings
from .db import get_db, session_scope
from .integrations import agentmail, maton
from .models import (STAGES, Approval, AuditLog, ChatMessage, Contract, Document, EmailMessage, OutreachEmail, Project,
                     Requirement, Vendor, VendorEvidence, VendorResponse, WorkerRun, DocChunk, ProjectMatonKey)
from .services import approvals as appr
from .services import blockers as blockers_svc
from .services import chat as chat_svc
from .services import guide as guide_svc
from .services import contracts as contracts_svc
from .services import storage
from .services import reputation as reputation_svc
from .services import export as export_svc
from .services import documents as docs_svc
from .services import req_normalize, vendor_quality as vq
from .services import maton_keys, manager_identity
from .services import evaluation, inbox, outreach, requirements as req_svc, selection, vendors as vendor_svc, workflow
from .services.negotiation import DEFAULT_BOUNDS


def require_token(authorization: str = Header(default="")):
    """Fail closed: with no API_TOKEN the API is only open in DEV_MODE, never silently in production."""
    s = get_settings()
    if not s.api_token:
        if s.dev_mode:
            return
        raise HTTPException(503, "API authentication is not configured. Set API_TOKEN on the server (or DEV_MODE=true for local development).")
    if not hmac.compare_digest(authorization.removeprefix("Bearer ").strip(), s.api_token):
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
    if not hmac.compare_digest(token or "", s.legal_token):
        raise HTTPException(403, "Legal token required for this action")


@public.get("/health")
def health():
    s = get_settings()
    return {"ok": True, "integrations": {"llm": bool(s.anthropic_api_key or s.gemini_api_key or s.nvidia_api_key), "maton_platform": maton.live(),
                                         "agentmail": agentmail.live(), "google_search": bool(s.google_api_key and s.google_cse_id),
                                         "google_maps": bool(s.google_api_key), "apollo": bool(s.apollo_api_key),
                                         "nuextract": bool(s.nuextract_url or s.nuextract_api_key), "uk_find_a_tender": s.find_tender_enabled, "reevol": s.reevol_enabled, "companies_house": bool(s.company_info_api)},
            "legal_act_gate": s.require_legal_act_confirmation, "dev_mode": s.dev_mode,
            "security_ok": not any(f["severity"] == "critical" for f in security.findings())}


@router.get("/security")
def security_report():
    """What is unsafe in the current configuration and how to fix it (no secret values are ever returned)."""
    return {"findings": security.findings()}


@router.get("/integrations/check")
def integrations_check():
    """Make one real, read-only call per configured integration, so 'configured' is not mistaken for 'working'."""
    return {"results": security.probe_integrations()}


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
    if p.manager_email and not manager_identity.is_verified(db, p.manager_email):
        try:  # ask the manager to confirm they own this address; nothing is sent to it until they do
            manager_identity.request_verification(db, p.manager_email)
        except Exception as exc:
            audit.log(db, "system", "manager_email_code_failed", p.id, "project", p.id, error=str(exc)[:200])
    db.commit()
    return project_detail(p.id, db)


@router.get("/projects")
def list_projects(include_archived: bool = False, db: Session = Depends(get_db)):
    out = []
    q = select(Project).order_by(Project.id.desc())
    if not include_archived:
        q = q.where(Project.archived.is_(False))
    for p in db.scalars(q):
        pend = db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.status == "pending").order_by(Approval.id)).all()
        summ = blockers_svc.summary(blockers_svc.project_blockers(db, p))
        out.append({**row(p), "pending_approvals": len(pend), "pending_titles": [a.title for a in pend],
                    "blocked": summ["blocked"], "next_step": summ["headline"] if summ["blocked"] else p.status})
    return out


@router.post("/projects/dedupe")
def dedupe_projects(db: Session = Depends(get_db)):
    """Archive duplicate projects (same name): keep the most advanced one, or the newest on a tie. Nothing is deleted."""
    order = {s: i for i, s in enumerate(STAGES)}
    groups: dict[str, list[Project]] = {}
    for p in db.scalars(select(Project).where(Project.archived.is_(False))):
        groups.setdefault(" ".join(p.name.lower().split()), []).append(p)
    archived = []
    for ps in groups.values():
        if len(ps) < 2:
            continue
        def progress(p: Project):  # furthest stage, then the one with real work in it (documents, requirements, vendors), then newest
            work = sum(len(db.scalars(select(m.id).where(m.project_id == p.id)).all()) for m in (Document, Requirement, Vendor))
            return (order.get(p.stage, 0), work, p.id)
        ps.sort(key=progress, reverse=True)
        for dup in ps[1:]:
            dup.archived = True
            archived.append(dup.id)
            audit.log(db, "manager", "project_archived_duplicate", dup.id, "project", dup.id, kept=ps[0].id)
    db.commit()
    return {"archived": archived, "kept": len(groups)}


class ProjectEdit(BaseModel):
    name: str | None = Field(default=None, min_length=2)
    description: str | None = None


@router.patch("/projects/{pid}")
def edit_project(pid: int, body: ProjectEdit, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    changed = body.model_dump(exclude_none=True)
    for k, v in changed.items():
        setattr(p, k, v.strip())
    audit.log(db, "manager", "project_edited", pid, "project", pid, **changed)
    db.commit()
    return project_detail(pid, db)


@router.post("/projects/{pid}/complete")
def complete_project(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    p.stage, p.status = "closed", "Completed"
    audit.log(db, "manager", "project_completed", pid, "project", pid)
    db.commit()
    return project_detail(pid, db)


@router.delete("/projects/{pid}")
def delete_project(pid: int, db: Session = Depends(get_db)):
    """Permanently delete a project and everything attached to it (the audit trail is kept)."""
    p = get_project(db, pid)
    p.selected_vendor_id = None
    db.flush()
    vids = select(Vendor.id).where(Vendor.project_id == pid)
    db.execute(delete(VendorEvidence).where(VendorEvidence.vendor_id.in_(vids)))
    db.execute(delete(ProjectMatonKey).where(ProjectMatonKey.project_id == pid))
    for d in db.scalars(select(Document).where(Document.project_id == pid)):
        storage.delete(d)  # files in Supabase storage go too (best effort)
    for m in (Approval, ChatMessage, Contract, DocChunk, Document, EmailMessage, OutreachEmail, Requirement, VendorResponse, Vendor):
        db.execute(delete(m).where(m.project_id == pid))
    audit.log(db, "manager", "project_deleted", pid, "project", pid, name=p.name)
    db.delete(p)
    db.commit()
    return {"id": pid, "deleted": True}


@router.post("/projects/{pid}/archive")
def archive_project(pid: int, restore: bool = False, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    p.archived = not restore
    audit.log(db, "manager", "project_restored" if restore else "project_archived", pid, "project", pid)
    db.commit()
    return {"id": pid, "archived": p.archived}


@router.get("/projects/{pid}")
def project_detail(pid: int, db: Session = Depends(get_db)):
    db.expire_all()  # background workflow steps may have advanced the project since this session loaded it
    p = get_project(db, pid)
    pending = db.scalars(select(Approval).where(Approval.project_id == pid, Approval.status == "pending").order_by(Approval.id)).all()
    bl = blockers_svc.project_blockers(db, p)
    return {**row(p), "gmail_key_set": maton_keys.has_key(db, pid), "gmail_key_ends_with": maton_keys.last4(db, pid),
            "gmail_previous": maton_keys.previous_options(db, pid) if not maton_keys.has_key(db, pid) else [],
            "manager_email_verified": manager_identity.is_verified(db, p.manager_email),
            "setup": outreach.setup_status(db, p), "pending_approvals": [row(a) for a in pending],
            "blockers": bl, "blocker_summary": blockers_svc.summary(bl),
            "legal_act_gate": get_settings().require_legal_act_confirmation,
            "open_questions": req_svc.open_questions(db, p) if p.stage == "requirements" else []}


class ManagerEmailIn(BaseModel):
    email: str = ""


class ManagerCodeIn(BaseModel):
    code: str = ""


@router.post("/projects/{pid}/manager-email")
def set_manager_email(pid: int, body: ManagerEmailIn, db: Session = Depends(get_db)):
    """The manager gives ANY email address; a confirmation code is sent to it through AgentMail."""
    p = get_project(db, pid)
    email = manager_identity.normalize(body.email)
    try:
        res = manager_identity.request_verification(db, email)
    except manager_identity.IdentityError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Could not send the confirmation email: {str(exc)[:150]}")
    p.manager_email = email
    audit.log(db, "manager", "manager_email_set", pid, "project", pid, email=email, verified=res["verified"])
    db.commit()
    return {"email": email, **res}


@router.post("/projects/{pid}/manager-email/confirm")
def confirm_manager_email(pid: int, body: ManagerCodeIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if not p.manager_email:
        raise HTTPException(400, "Enter your email address first.")
    ok = manager_identity.confirm(db, p.manager_email, body.code)
    db.commit()
    if not ok:
        raise HTTPException(400, "That code is wrong or has expired. Request a new one.")
    workflow.advance_async(pid)
    return {"email": p.manager_email, "verified": True}


class SettingsIn(BaseModel):
    nda_required: bool | None = None
    nda_signed: bool | None = None
    shareable: dict | None = None
    signature: str | None = None
    email_template: str | None = None
    manager_email: str | None = None
    budget_confirmed: bool | None = None
    competing_quotes_configured: bool | None = None
    competing_quotes_allowed: bool | None = None


@router.patch("/projects/{pid}/settings")
def update_settings(pid: int, body: SettingsIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    changed = {}
    for k, v in body.model_dump(exclude_none=True).items():
        if k == "shareable":
            v = req_svc.sanitize_shareable(v)
        if k == "manager_email":
            v = v.strip().lower()
            if v != p.manager_email:
                p.manager_email = v
                try:
                    manager_identity.request_verification(db, v)
                except manager_identity.IdentityError as exc:
                    raise HTTPException(400, str(exc))
        else:
            setattr(p, k, v)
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


# =============================================================== outreach
@router.get("/projects/{pid}/outreach/setup")
def outreach_setup(pid: int, db: Session = Depends(get_db)):
    return outreach.setup_status(db, get_project(db, pid))


class GmailIn(BaseModel):
    address: str = ""
    api_key: str = ""         # the client's own Maton key for THIS project (stored encrypted, never echoed)
    connection_id: str = ""


class GmailReuseIn(BaseModel):
    from_project_id: int
    confirm: bool = False     # the manager must explicitly agree to reuse an earlier project's Gmail


@router.post("/projects/{pid}/outreach/connect-gmail")
def connect_gmail(pid: int, body: GmailIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if body.api_key.strip():
        try:
            maton_keys.set_key(db, pid, body.api_key, body.connection_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    creds = maton_keys.creds(db, pid)
    try:
        prof = maton.gmail_profile(creds)
    except maton.MatonError as exc:
        db.rollback()
        raise HTTPException(400, f"Maton could not reach Gmail with that key: {exc}")
    p.gmail_address = prof.get("emailAddress") or body.address or p.gmail_address
    if not p.gmail_address:
        raise HTTPException(400, "Paste the client Maton API key (or, to record the sending address only, type the Gmail address).")
    p.gmail_connected = True
    simulated = not maton.gmail_live(creds)
    audit.log(db, "manager", "gmail_connected", pid, "project", pid, address=p.gmail_address, simulated=simulated,
              key_ends_with=maton_keys.last4(db, pid))
    db.commit()
    workflow.advance_async(pid)
    return {"address": p.gmail_address, "simulated": simulated, "key_ends_with": maton_keys.last4(db, pid)}


@router.get("/projects/{pid}/outreach/gmail-previous")
def gmail_previous(pid: int, db: Session = Depends(get_db)):
    """Earlier projects whose Gmail connection could be reused. The UI must ASK the manager before using one."""
    get_project(db, pid)
    return {"options": maton_keys.previous_options(db, pid)}


@router.post("/projects/{pid}/outreach/gmail-reuse")
def gmail_reuse(pid: int, body: GmailReuseIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if not body.confirm:
        raise HTTPException(400, "Ask the manager first: reuse needs their explicit confirmation.")
    try:
        res = maton_keys.reuse(db, body.from_project_id, p)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    workflow.advance_async(pid)
    return {**res, "simulated": False, "key_ends_with": maton_keys.last4(db, pid)}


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


@router.post("/projects/{pid}/vendors/research-reputation")
def research_reputation(pid: int, db: Session = Depends(get_db)):
    """Search the public web for reviews / testimonials / complaints about each shortlisted vendor. Results are stored verbatim with links."""
    p = get_project(db, pid)
    res = reputation_svc.research_shortlist(db, p)
    db.commit()
    return {"researched": res}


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
