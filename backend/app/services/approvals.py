"""Human approvals. Every consequential action waits on a row here; decisions are logged with who made them."""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..models import Approval, Project, Requirement, Vendor, OutreachEmail
from . import req_defaults
from .compliance import infer_constraint
from .requirements import sanitize_shareable


class ApprovalError(ValueError):
    pass


EMAIL_TYPES = ("outreach_batch", "negotiation", "meeting")


def request(db: Session, project: Project, type: str, title: str, payload: dict | None = None, dedupe_key: str | None = None) -> Approval:
    """Create a pending approval, reusing an existing pending one of the same type (and key)."""
    for ap in db.scalars(select(Approval).where(Approval.project_id == project.id, Approval.type == type,
                                                Approval.status == "pending")):
        if dedupe_key is None or ap.payload.get("key") == dedupe_key:
            return ap
    ap = Approval(project_id=project.id, type=type, title=title, payload={**(payload or {}), **({"key": dedupe_key} if dedupe_key else {})})
    db.add(ap)
    db.flush()
    audit.log(db, "ai", "approval_requested", project.id, "approval", ap.id, type=type, title=title)
    return ap


def apply_requirements_confirmation(db: Session, project: Project, data: dict) -> None:
    """Persist the manager's answers: non-negotiables, NDA, shareable info."""
    if data.get("nda_required") is None and project.nda_required is None:
        raise ApprovalError("Please answer whether an NDA is required before sharing technical documents.")
    if data.get("nda_required") is not None:
        project.nda_required = bool(data["nda_required"])
    if data.get("nda_signed") is not None:
        project.nda_signed = bool(data["nda_signed"])
    if "shareable" in data or not project.shareable:
        project.shareable = sanitize_shareable(data.get("shareable", project.shareable))
    reqs = {r.id: r for r in db.scalars(select(Requirement).where(Requirement.project_id == project.id))}
    for item in data.get("requirements", []):
        r = reqs.get(item.get("id"))
        if not r:
            continue
        r.non_negotiable = bool(item.get("non_negotiable", r.non_negotiable))
        if item.get("text"):
            r.text = item["text"]
        if item.get("constraint") is not None:
            r.constraint = item["constraint"]
        elif item.get("text") and not r.constraint:
            r.constraint = infer_constraint(r.text, r.category)
        r.confirmed = True
    for r in reqs.values():
        r.confirmed = True
    for extra in data.get("extra", []):  # manager-supplied non-negotiables e.g. budget not in the documents
        cat = extra.get("category", "other")
        r = Requirement(project_id=project.id, category=cat, text=extra["text"], mandatory=True, non_negotiable=True,
                        confirmed=True, constraint=extra.get("constraint") or infer_constraint(extra["text"], cat))
        db.add(r)
    if "requirements" not in data and not any(r.non_negotiable for r in reqs.values()):
        for r in reqs.values():  # "approve - confirm as shown" (email / chat): what the list marks (MUST) is non-negotiable, so quotes are checked against it
            r.non_negotiable = req_defaults.for_requirement(r)["suggested"]
    project.requirements_confirmed = True
    audit.log(db, "manager", "requirements_confirmed", project.id, "project", project.id,
              non_negotiables=[r.text for r in reqs.values() if r.non_negotiable] + [e["text"] for e in data.get("extra", [])],
              nda_required=project.nda_required, shareable=project.shareable)


def decide(db: Session, approval_id: int, decision: str, by: str, data: dict | None = None, comment: str = "") -> dict:
    """Record a decision and apply its direct effects. Returns {"approval", "resume": bool, "send_email_ids": [...]}."""
    if decision not in ("approved", "rejected"):
        raise ApprovalError("decision must be 'approved' or 'rejected'")
    ap = db.get(Approval, approval_id)
    if not ap:
        raise ApprovalError("approval not found")
    if ap.status != "pending":
        raise ApprovalError(f"approval already {ap.status}")
    project = db.get(Project, ap.project_id)
    data = data or {}
    result = {"approval": ap, "resume": True, "send_email_ids": []}

    if ap.type == "requirements_confirmation" and decision == "approved":
        apply_requirements_confirmation(db, project, data)
    elif ap.type == "vendor_source" and decision == "approved":
        mode = data.get("mode")
        if mode not in ("upload", "discover"):
            raise ApprovalError("choose mode 'upload' or 'discover'")
        project.vendor_source = mode
    elif ap.type in EMAIL_TYPES or ap.type == "outreach_batch":
        ids = ap.payload.get("email_ids", [])
        explicit = "approved_email_ids" in data
        approved_ids = set(data.get("approved_email_ids", ids)) if decision == "approved" else set()
        for e in db.scalars(select(OutreachEmail).where(OutreachEmail.id.in_(ids))):
            if e.status != "draft":
                continue
            if e.id in approved_ids:
                if not e.to_email:
                    if explicit:
                        raise ApprovalError(f"email #{e.id} has no recipient, add the vendor's email first")
                    e.status, e.error = "rejected", "No email address found for this vendor: add one and redraft"  # "approve all" skips it
                    approved_ids.discard(e.id)
                    continue
                e.status = "approved"
            else:
                e.status = "rejected"
        initial = ap.type == "outreach_batch" and project.stage == "outreach" and \
            any(db.get(OutreachEmail, i) and db.get(OutreachEmail, i).kind == "outreach" for i in ids)
        result["resume"] = initial  # initial outreach is sent by the LangGraph outreach node
        if not initial:
            result["send_email_ids"] = [i for i in ids if i in approved_ids]
    elif ap.type == "vendor_selection" and decision == "approved":
        vid = data.get("vendor_id")
        v = db.get(Vendor, vid) if vid else None
        if not v or v.project_id != project.id:
            raise ApprovalError("select one of this project's vendors")
        project.selected_vendor_id = v.id
        v.status = "selected"
        for other in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.id != v.id, Vendor.status == "selected")):
            other.status = "responded"
    elif ap.type == "contract_send" and decision == "approved":
        from ..models import Contract
        from .contracts import send_to_legal
        c = db.get(Contract, ap.payload.get("contract_id"))
        if c:
            send_to_legal(db, project, c)
    elif ap.type == "escalation":
        result["resume"] = False

    ap.status, ap.decided_by, ap.decision_data, ap.comment = decision, by, data, comment
    ap.decided_at = datetime.now(timezone.utc)
    audit.log(db, by if by.startswith(("legal", "policy")) else "manager", f"approval_{decision}", project.id, "approval", ap.id,
              type=ap.type, comment=comment)
    db.flush()
    return result
