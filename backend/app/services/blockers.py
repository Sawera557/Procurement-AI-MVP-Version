"""Explicit blockers and recovery actions.

A status label such as "Preparing supplier emails" tells the manager nothing when the workflow is actually stuck. This
module inspects the real project state and returns every condition that is stopping progress, why it matters, what the
manager has to do, and how (a tab to open, an API call the UI can make, or something to do outside the app).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..integrations import maton
from . import maton_keys
from ..models import Approval, Document, OutreachEmail, Project, Requirement, Vendor


def _action(label: str, kind: str, target: str = "", **extra) -> dict:
    """kind: tab (open a dashboard tab) | api (the UI can call it) | external (done outside the app)."""
    return {"label": label, "kind": kind, "target": target, **extra}


def budget_confirmed(db: Session, p: Project) -> bool:
    """Settled either explicitly, or because a numeric budget ceiling was confirmed as non-negotiable."""
    if p.budget_confirmed:
        return True
    for r in db.scalars(select(Requirement).where(Requirement.project_id == p.id, Requirement.category == "budget")):
        if (r.non_negotiable or r.confirmed) and isinstance((r.constraint or {}).get("value"), (int, float)):
            return True
    return False


def _b(code: str, title: str, detail: str, action: dict, *, blocks: str = "outreach", severity: str = "blocker") -> dict:
    return {"code": code, "severity": severity, "title": title, "detail": detail, "action": action, "blocks": blocks}


def project_blockers(db: Session, p: Project) -> list[dict]:
    s = get_settings()
    out: list[dict] = []
    reqs = list(db.scalars(select(Requirement).where(Requirement.project_id == p.id)))
    docs = list(db.scalars(select(Document).where(Document.project_id == p.id, Document.kind == "technical")))
    vendors = list(db.scalars(select(Vendor).where(Vendor.project_id == p.id)))

    from . import manager_identity
    if not manager_identity.is_verified(db, p.manager_email):
        out.append(_b("manager_email_unverified", "Confirm your email",
                      ("Tell me your email address and I will send you a confirmation code through AgentMail. " if not p.manager_email else
                       f"I sent a code to {p.manager_email}. Reply to that email with the code, or enter it here. ") +
                      "Approvals and progress are only ever emailed to a confirmed address.",
                      _action("Confirm email", "api", f"/projects/{p.id}/manager-email", needs_input="email"), blocks="outreach"))

    if p.stage == "requirements" and not docs:
        out.append(_b("no_documents", "Technical documents needed",
                      "Nothing can start until there is a specification to read (PDF, Excel, Word or a Google Sheet).",
                      _action("Upload documents", "tab", "Documents"), blocks="requirements"))
    if not p.requirements_confirmed and docs:
        out.append(_b("requirements_unconfirmed", "Confirm the requirements",
                      "Pick which requirements are non-negotiable, answer the NDA question and choose what may be shared with suppliers.",
                      _action("Review requirements", "tab", "Requirements"), blocks="vendor discovery"))
    unclear = [r for r in reqs if r.issues]
    if unclear:
        out.append(_b("requirements_unclear", f"{len(unclear)} requirement(s) need clarifying",
                      "; ".join(f"{r.label or r.category}: {r.issues[0]}" for r in unclear[:3]) + ("..." if len(unclear) > 3 else ""),
                      _action("Fix in Requirements", "tab", "Requirements"), blocks="quote comparison", severity="warning"))

    if p.requirements_confirmed and p.stage in ("vendor_discovery",) and not vendors and p.vendor_source:
        out.append(_b("no_vendors", "No suppliers yet",
                      "Upload your supplier list, add suppliers by hand, or let the AI discover them.",
                      _action("Add suppliers", "tab", "Vendors"), blocks="evaluation"))
    review = [v for v in vendors if (v.qualification or {}).get("status") == "needs_review" and v.status != "rejected"]
    if review:
        out.append(_b("vendors_need_review", f"{len(review)} supplier(s) could not be verified",
                      "Not enough public information to confirm they can supply this item: "
                      + ", ".join(v.name for v in review[:3]) + ("..." if len(review) > 3 else ""),
                      _action("Check suppliers", "tab", "Vendors"), blocks="outreach", severity="warning"))

    if p.stage in ("outreach", "evaluation", "vendor_discovery", "requirements") or not _sent_any(db, p):
        if not p.gmail_connected:
            why = ("Maton is not configured on the server (paste the client Maton API key below), so the account cannot be detected; "
                   "you can still record the address you will send from." if not maton_keys.has_key(db, p.id) else
                   "Supplier emails are sent from your Gmail, one approved message at a time.")
            out.append(_b("gmail_not_connected", "Connect Gmail",
                          "Outreach cannot start until Gmail is connected. " + why,
                          _action("Connect Gmail", "api", f"/projects/{p.id}/outreach/connect-gmail", needs_input="address")))
        elif not maton_keys.has_key(db, p.id):
            out.append(_b("gmail_simulated", "Gmail is in simulation mode",
                          "Gmail is recorded as connected but the client Maton key is not set, so emails are recorded and never delivered.",
                          _action("Configure Maton", "external", "Paste the client Maton API key in Outreach > Connect Gmail"),
                          severity="warning"))
        if not budget_confirmed(db, p):
            out.append(_b("budget_unconfirmed", "Confirm the budget",
                          "No budget ceiling has been confirmed. It stays internal and is never sent to suppliers, but it is used to judge quotes. "
                          "Confirm a figure, or confirm there is no ceiling.",
                          _action("Confirm budget", "tab", "Requirements", api=f"/projects/{p.id}/settings", field="budget_confirmed")))
        if not p.competing_quotes_configured:
            out.append(_b("competing_quotes_unconfigured", "Decide how competing quotes are handled",
                          "Say whether the AI may use one supplier's quote as leverage with another. Prices and names are never disclosed either way; "
                          "this setting controls whether negotiation emails may mention that other quotes exist.",
                          _action("Set competing-quote policy", "tab", "Outreach", api=f"/projects/{p.id}/settings", field="competing_quotes_configured")))
        if p.nda_required is None:
            out.append(_b("nda_unanswered", "Answer the NDA question",
                          "Documents cannot be shared with suppliers until you say whether an NDA is required.",
                          _action("Answer NDA question", "tab", "Requirements")))
        elif p.nda_required and not p.nda_signed and any(d.approved_for_sharing for d in docs):
            out.append(_b("nda_unsigned", "NDA not signed",
                          "Documents are approved for sharing but the NDA is not recorded as signed.",
                          _action("Record NDA as signed", "tab", "Requirements")))
        if p.legal_act_status == "unconfirmed":
            gate = s.require_legal_act_confirmation
            out.append(_b("legal_act_unconfirmed", "Procurement Act 2023 status unconfirmed",
                          "GMT legal has not said whether the Procurement Act 2023 applies to this purchase. "
                          + ("Outreach is blocked until they do." if gate else "This is not enforced because the gate is switched off, which is not recommended."),
                          _action("Ask legal to confirm", "external", "Legal records the decision with PUT /api/projects/{id}/legal-act and the legal token"),
                          severity="blocker" if gate else "warning"))
        no_email = [v for v in vendors if v.status == "shortlisted" and not (v.email or any(c.get("email") for c in v.contacts or []))]
        if no_email:
            out.append(_b("vendors_no_contact", f"{len(no_email)} shortlisted supplier(s) have no email",
                          ", ".join(v.name for v in no_email[:4]) + ". They cannot be contacted until an address is added.",
                          _action("Add contact emails", "tab", "Vendors"), severity="warning"))

    pend = list(db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.status == "pending")))
    for a in pend:
        out.append(_b(f"approval_{a.type}", a.title or "Decision needed", _approval_help(a),
                      _action("Decide", "tab", "Overview"), blocks="next step"))
    failed = db.scalars(select(OutreachEmail.id).where(OutreachEmail.project_id == p.id, OutreachEmail.status == "failed")).all()
    if failed:
        out.append(_b("emails_failed", f"{len(failed)} email(s) failed or were blocked",
                      "See the reason on each email. Fix the cause (recipient, content or setup) and redraft.",
                      _action("Open Outreach", "tab", "Outreach"), severity="warning"))
    # blockers first, then warnings
    out.sort(key=lambda b: 0 if b["severity"] == "blocker" else 1)
    return out


def _sent_any(db: Session, p: Project) -> bool:
    return bool(db.scalars(select(OutreachEmail.id).where(OutreachEmail.project_id == p.id, OutreachEmail.status == "sent")).first())


def _approval_help(a: Approval) -> str:
    return {
        "requirements_confirmation": "Confirm the non-negotiable requirements, the NDA answer and what may be shared.",
        "vendor_source": "Choose whether to upload a supplier list or let the AI find suppliers.",
        "outreach_batch": "Review the drafted supplier emails and approve (or edit) them. Nothing is sent before you do.",
        "vendor_selection": "Choose your preferred supplier. The AI only recommends.",
        "contract_send": "Approve sending the analysed contract to GMT legal.",
        "negotiation": "Review the proposed negotiation message before it is sent.",
        "escalation": "A supplier reply needs your judgement.",
        "meeting": "Approve the proposed meeting email.",
    }.get(a.type, "This needs your decision before the workflow can continue.")


def summary(blockers: list[dict]) -> dict:
    hard = [b for b in blockers if b["severity"] == "blocker"]
    first = hard[0] if hard else None
    return {
        "blocked": bool(hard), "count": len(hard), "warnings": len(blockers) - len(hard),
        "headline": (f"{first['title']}: {first['detail']}" if first else "Nothing is blocking this project."),
        "next_action": first["action"] if first else None,
    }


def status_text(blockers: list[dict], prefix: str) -> str:
    hard = [b for b in blockers if b["severity"] == "blocker" and not b["code"].startswith("approval_")]
    if not hard:
        return prefix
    return f"{prefix}: cannot start until these are resolved: " + "; ".join(b["title"] for b in hard[:4])
