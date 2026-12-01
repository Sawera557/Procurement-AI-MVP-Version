from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..models import Approval, ChatMessage, Contract, DocChunk, Document, EmailMessage, OutreachEmail, Project, ProjectMatonKey, Requirement, STAGES, Vendor, VendorEvidence, VendorResponse
from ..services import blockers as blockers_svc
from ..services import manager_identity, maton_keys
from ..services import outreach, requirements as req_svc, workflow
from ..services import storage
from .common import get_project, router, row


# =============================================================== projects
class ProjectIn(BaseModel):
    name: str = Field(min_length=2)
    description: str = ""
    manager_email: str = ""
    package: str = Field(default="", max_length=120)  # optional: the big purchase this is one lot of


@router.post("/projects")
def create_project(body: ProjectIn, db: Session = Depends(get_db)):
    p = Project(name=body.name, description=body.description, package=body.package.strip(),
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


def _best_quotes(db: Session, projects: list[Project]) -> dict[int, dict]:
    """Per lot, the quote that stands for it in a package total: the selected supplier's, else the cheapest (GBP).
    Two queries for all projects (the home page refreshes every few seconds), not one per supplier."""
    from ..services.compliance import price_gbp
    ids = [p.id for p in projects]
    if not ids:
        return {}
    vendors = db.scalars(select(Vendor).where(Vendor.project_id.in_(ids), Vendor.status != "rejected")).all()
    merged: dict[int, dict] = {}
    for r in db.scalars(select(VendorResponse).where(VendorResponse.project_id.in_(ids)).order_by(VendorResponse.id)):
        m = merged.setdefault(r.vendor_id, {})
        m.update({k: v for k, v in (r.extracted or {}).items() if v not in (None, "", [], {})})  # same rule as compliance.merged_response_data
    selected = {p.id: p.selected_vendor_id for p in projects}
    best: dict[int, tuple] = {}  # project -> (gbp, name, is_selected)
    for v in vendors:
        g = price_gbp(merged.get(v.id, {}))
        if not g:
            continue
        cur = best.get(v.project_id)
        if v.id == selected.get(v.project_id):
            best[v.project_id] = (g, v.name, True)
        elif cur is None or (not cur[2] and g < cur[0]):
            best[v.project_id] = (g, v.name, False)
    return {pid: {"best_price_gbp": b[0], "best_vendor": b[1], "best_is_selected": b[2]} for pid, b in best.items()}


@router.get("/projects")
def list_projects(include_archived: bool = False, db: Session = Depends(get_db)):
    out = []
    q = select(Project).order_by(Project.id.desc())
    if not include_archived:
        q = q.where(Project.archived.is_(False))
    projects = db.scalars(q).all()
    bests = _best_quotes(db, projects)
    for p in projects:
        pend = db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.status == "pending").order_by(Approval.id)).all()
        summ = blockers_svc.summary(blockers_svc.project_blockers(db, p))
        out.append({**row(p), "pending_approvals": len(pend), "pending_titles": [a.title for a in pend],
                    **bests.get(p.id, {"best_price_gbp": None, "best_vendor": "", "best_is_selected": False}),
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
    package: str | None = Field(default=None, max_length=120)
    rfq_deadline: str | None = None  # YYYY-MM-DD; empty string clears it


@router.patch("/projects/{pid}")
def edit_project(pid: int, body: ProjectEdit, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    changed = body.model_dump(exclude_none=True)
    if "rfq_deadline" in changed:
        raw = changed.pop("rfq_deadline").strip()
        try:
            p.rfq_deadline = datetime.combine(date.fromisoformat(raw), time(23, 59), tzinfo=timezone.utc) if raw else None
        except ValueError:
            raise HTTPException(400, "Use a date like 2026-12-31")
        audit.log(db, "manager", "deadline_set", pid, "project", pid, deadline=raw or None)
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
