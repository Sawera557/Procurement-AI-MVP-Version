"""Outreach setup, draft generation and guarded, paced sending (Gmail via Maton)."""
import random
import re
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..config import get_settings
from ..guardrails import GuardrailError, check_can_send, find_leaks
from ..integrations import maton
from ..models import Approval, Document, EmailMessage, OutreachEmail, Project, Requirement, Vendor
from . import blockers, maton_keys, rfq_text, storage

DEFAULT_TEMPLATE = """Subject: Request for Quotation - {{project_name}}

Dear {{contact_name}},

{{company}} is sourcing {{project_name}} and we would like to invite {{vendor_name}} to submit a quotation.

{{shared_info}}
{{questionnaire}}
Please include in your response:
- Unit and total price (with currency) and validity period
- Delivery lead time
- Warranty terms
- Relevant certifications
- Any exceptions to the requirements

{{doc_links}}
This message is a request for information only and does not constitute a purchase commitment.

{{signature}}
"""


def auto_setup(db: Session, project: Project) -> None:
    """Do the boring setup without asking: connect the Maton Gmail account, default template and signature."""
    creds = maton_keys.creds(db, project.id)
    if not project.gmail_connected and maton.gmail_live(creds):
        try:
            addr = maton.gmail_profile(creds).get("emailAddress", "")
            if addr:
                project.gmail_address, project.gmail_connected = addr, True
                audit.log(db, "ai", "gmail_connected", project.id, "project", project.id, address=addr, via="maton")
        except Exception as exc:
            audit.log(db, "system", "gmail_connect_failed", project.id, "project", project.id, error=str(exc)[:200])
    if not project.email_template.strip():
        project.email_template = DEFAULT_TEMPLATE
    if not project.signature.strip():
        project.signature = f"Best regards," + chr(10) + f"{get_settings().company_name} Procurement Team"


def setup_status(db: Session, project: Project) -> dict:
    docs = db.scalars(select(Document).where(Document.project_id == project.id, Document.kind == "technical")).all()
    approved = [d for d in docs if d.approved_for_sharing]
    checks = {
        "requirements_confirmed": project.requirements_confirmed,
        "gmail_connected": project.gmail_connected,
        "template": bool(project.email_template.strip()),
        "signature": bool(project.signature.strip()),
        "budget_confirmed": blockers.budget_confirmed(db, project),
        "competing_quotes_configured": project.competing_quotes_configured,
        "nda_answered": project.nda_required is not None,
        "nda_cleared_for_documents": (not approved) or (project.nda_required is False) or project.nda_signed,
        "legal_act_confirmed": (not get_settings().require_legal_act_confirmation) or project.legal_act_status != "unconfirmed",
    }
    labels = {
        "requirements_confirmed": "Confirm requirements & what can be shared",
        "gmail_connected": "Connect Gmail (Maton)",
        "template": "Provide or generate an email template",
        "signature": "Provide the company signature",
        "budget_confirmed": "Confirm the budget",
        "competing_quotes_configured": "Set the competing-quotes policy",
        "nda_answered": "Answer whether an NDA is required",
        "nda_cleared_for_documents": "NDA must be signed before documents are shared",
        "legal_act_confirmed": "Legal must confirm Procurement Act 2023 applicability",
    }
    return {"ready": all(checks.values()), "checks": checks, "missing": [labels[k] for k, v in checks.items() if not v],
            "approved_documents": [{"id": d.id, "filename": d.filename} for d in approved],
            "maton_live": maton_keys.has_key(db, project.id),
            "blockers": [b for b in blockers.project_blockers(db, project) if b["severity"] == "blocker"]}


def generate_template(db: Session, project: Project) -> str:
    text = None
    if llm.available():
        text = llm.complete(
            "You write concise, professional procurement RFQ emails. Never mention budgets or other vendors.",
            f"Write an RFQ email template for {get_settings().company_name} project '{project.name}'. First line 'Subject: ...'. "
            "Use these placeholders exactly: {{vendor_name}}, {{contact_name}}, {{project_name}}, {{company}}, {{shared_info}}, "
            "{{doc_links}}, {{signature}}. Put {{shared_info}}, {{questionnaire}} and {{doc_links}} each on their own line, never inside a sentence "
            "(they may be empty or span several lines). State it is not a purchase commitment.", 900)
    project.email_template = text.strip() if text else DEFAULT_TEMPLATE
    audit.log(db, "ai", "template_generated", project.id, "project", project.id, llm=bool(text))
    return project.email_template


def _shared_info(db: Session, project: Project) -> str:
    sh = project.shareable or {}
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()
    lines = []
    if sh.get("technical_specs"):
        lines += rfq_text.rfq_lines([r for r in reqs if r.category in ("technical", "certification", "warranty")])
    if sh.get("timeline"):
        lines += rfq_text.rfq_lines([r for r in reqs if r.category == "delivery"])
    if not lines:
        return "Technical details will be shared on request.\n"
    return "Summary of requirements:\n" + "\n".join(lines[:40]) + "\n"


def _questionnaire(db: Session, project: Project) -> str:
    """The compliance questions go out with the RFQ only when the manager allowed technical details to be shared."""
    from . import gates
    if not (project.shareable or {}).get("technical_specs"):
        return ""
    return gates.questionnaire_text(gates.gate_requirements(db, project))


def render(db: Session, project: Project, vendor: Vendor, doc_ids: list[int]) -> tuple[str, str]:
    tpl = project.email_template or DEFAULT_TEMPLATE
    subject = f"Request for Quotation - {project.name}"
    m = re.match(r"\s*Subject:\s*(.+)\n", tpl)
    if m:
        subject, tpl = m.group(1).strip(), tpl[m.end():]
    contact = next((c.get("name") for c in vendor.contacts or [] if c.get("email") == vendor.email and c.get("name")), None) \
        or next((c.get("name") for c in vendor.contacts or [] if c.get("name")), None) or "Sir/Madam"
    docs = db.scalars(select(Document).where(Document.id.in_(doc_ids))).all() if doc_ids else []
    links = ("Technical documents (restricted, shared only with your address):\n" +
             "\n".join(f"- {d.filename}: [secure link added when sent]" for d in docs) + "\n") if docs else ""
    q = _questionnaire(db, project)
    if q and "{{questionnaire}}" not in tpl:  # a template written before the questionnaire existed: put it above the signature
        tpl = tpl.replace("{{signature}}", "{{questionnaire}}\n{{signature}}") if "{{signature}}" in tpl else tpl + "\n{{questionnaire}}\n"
    vals = {"questionnaire": q, "vendor_name": vendor.name, "contact_name": contact, "project_name": project.name,
            "company": get_settings().company_name, "shared_info": _shared_info(db, project),
            "doc_links": links, "signature": project.signature}
    body = tpl
    if not links:  # nothing to link: drop the sentence that introduces the links instead of leaving "...located at ."
        body = re.sub(r"[^.\n]*\{\{doc_links\}\}\.?[ \t]*", "", body)
    for k, v in vals.items():
        body = body.replace("{{" + k + "}}", v)
        subject = subject.replace("{{" + k + "}}", v)
    body = re.sub(r"(?m)^\s*\.\s*$", "", body)  # a full stop left on its own line after a multi-line block
    body = re.sub(r"(?m)^(.*:)\s*\n\s*\.(?=\s)", r"\1", body)
    return subject.strip(), re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"


def draft_outreach(db: Session, project: Project) -> list[OutreachEmail]:
    doc_ids = [d.id for d in db.scalars(select(Document).where(
        Document.project_id == project.id, Document.kind == "technical", Document.approved_for_sharing.is_(True)))]
    existing = {e.vendor_id for e in db.scalars(select(OutreachEmail).where(
        OutreachEmail.project_id == project.id, OutreachEmail.kind == "outreach",
        OutreachEmail.status.in_(["draft", "approved", "sent"])))}
    drafts = []
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status == "shortlisted")
                        .order_by(Vendor.rank)):
        if v.id in existing:
            continue
        to = v.email or next((c["email"] for c in v.contacts or [] if c.get("email")), "")
        subject, body = render(db, project, v, doc_ids)
        e = OutreachEmail(project_id=project.id, vendor_id=v.id, kind="outreach", to_email=to, subject=subject,
                          body=body, doc_ids=doc_ids,
                          error="" if to else "No contact email, add one before this vendor can be approved")
        db.add(e)
        drafts.append(e)
    db.flush()
    audit.log(db, "ai", "outreach_drafted", project.id, "project", project.id, count=len(drafts))
    return drafts


def create_batch_approval(db: Session, project: Project, emails: list[OutreachEmail], kind: str = "outreach_batch",
                          title: str = "") -> Approval:
    ap = Approval(project_id=project.id, type=kind, title=title or f"Approve {len(emails)} vendor email(s)",
                  payload={"email_ids": [e.id for e in emails]})
    db.add(ap)
    db.flush()
    for e in emails:
        e.approval_id = ap.id
    audit.log(db, "ai", "approval_requested", project.id, "approval", ap.id, type=kind, emails=len(emails))
    return ap


def _ensure_drive_links(db: Session, project: Project, email: OutreachEmail, vendor: Vendor, share_with: str = "") -> str:
    lines = []
    for d in db.scalars(select(Document).where(Document.id.in_(email.doc_ids or []))):
        if not d.drive_file_id:
            data = storage.read(d)
            up = maton.drive_upload(d.filename, data, "application/octet-stream")
            d.drive_file_id, d.drive_link = up["id"], up.get("webViewLink", "")
        maton.drive_share_restricted(d.drive_file_id, share_with or email.to_email)  # named user only, no public link
        audit.log(db, "ai", "drive_shared_restricted", project.id, "document", d.id, vendor=vendor.name, to=email.to_email)
        lines.append(f"- {d.filename}: {d.drive_link}")
    return "\n".join(lines)


def send_one(db: Session, project: Project, email: OutreachEmail, *, auto_within_bounds: bool = False) -> bool:
    vendor = db.get(Vendor, email.vendor_id)
    try:
        check_can_send(db, project, email, auto_within_bounds=auto_within_bounds)  # always checked against the REAL vendor contact
        body = email.body
        deliver_to, subject = email.to_email, email.subject
        redirect = get_settings().demo_redirect_email.strip()
        if redirect:  # demo mode: nothing reaches a real supplier; it all lands in one test inbox
            deliver_to, subject = redirect, f"[DEMO for {vendor.name} <{email.to_email}>] {email.subject}"
        if email.doc_ids:
            links = _ensure_drive_links(db, project, email, vendor, share_with=deliver_to)
            body = re.sub(r"(?m)^- (.+?): \[secure link added when sent\]$", lambda m: next(
                (l for l in links.splitlines() if l.startswith(f"- {m.group(1)}:")), m.group(0)), body)
        res = maton.gmail_send(maton_keys.creds(db, project.id), project.gmail_address, deliver_to, subject, body,
                               thread_id=email.reply_to_thread)
    except GuardrailError as exc:
        email.status, email.error = "failed", f"Blocked by guardrail: {exc}"
        audit.log(db, "system", "email_blocked", project.id, "email", email.id, reason=str(exc))
        return False
    except Exception as exc:
        email.status, email.error = "failed", str(exc)[:500]
        audit.log(db, "system", "email_failed", project.id, "email", email.id, error=str(exc)[:300])
        return False
    email.status, email.thread_id, email.message_id = "sent", res["threadId"], res["id"]
    email.simulated, email.sent_at, email.error = res.get("simulated", False), datetime.now(timezone.utc), ""
    db.add(EmailMessage(project_id=project.id, vendor_id=vendor.id, thread_id=email.thread_id, message_id=email.message_id,
                        direction="out", sender=project.gmail_address or "gmail", subject=email.subject, body=body, processed=True))
    if vendor.status in ("candidate", "shortlisted"):
        vendor.status = "contacted"
    audit.log(db, "ai", "email_sent", project.id, "email", email.id, vendor=vendor.name, to=email.to_email,
              approval=email.approval_id, simulated=email.simulated, kind=email.kind)
    return True


def send_emails(db: Session, project: Project, emails: list[OutreachEmail], *, auto_within_bounds: bool = False,
                sleep=time.sleep) -> dict:
    """Send with 2-3 s pacing between messages. Commits after each so a crash never re-sends."""
    s = get_settings()
    sent = failed = 0
    for i, e in enumerate(emails):
        if e.status != "approved":
            continue
        if sent + failed > 0:
            sleep(random.uniform(s.send_delay_min, s.send_delay_max))
        ok = send_one(db, project, e, auto_within_bounds=auto_within_bounds)
        sent, failed = sent + ok, failed + (not ok)
        db.commit()
    return {"sent": sent, "failed": failed}
