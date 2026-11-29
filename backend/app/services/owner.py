"""The owner channel. Everything GMT's manager/legal receive from the AI employee goes through AgentMail
(procure-ai@agentmail.to) - decisions requested, progress, final details. Vendors are NEVER written to from here:
vendor email goes only through the manager's Gmail via Maton (see outreach.send_one).
"""
import logging
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import session_scope
from ..integrations import agentmail
from . import rfq_text
from ..models import Approval, Contract, OutreachEmail, Project, ProcessedMarker, Vendor, VendorResponse, Requirement

log = logging.getLogger(__name__)


def owner_email(db: Session, project: Project) -> str:
    """The project's manager address, only if they verified it (unverified addresses are never written to)."""
    from . import manager_identity
    to = (project.manager_email or (get_settings().manager_email_list or [""])[0]).lower()
    return to if manager_identity.is_verified(db, to) else ""


def allowed_recipient(to: str) -> bool:
    """AgentMail may only write to registered managers or GMT legal, never to vendors."""
    s = get_settings()
    to = (to or "").strip().lower()
    if not to:
        return False
    if to in s.manager_email_list or (s.legal_email and to == s.legal_email.lower()):
        return True
    from . import manager_identity
    with session_scope() as db:
        return manager_identity.is_verified(db, to)


def _mark(db: Session, key: str) -> bool:
    if db.scalar(select(ProcessedMarker.id).where(ProcessedMarker.key == key)):
        return False
    db.add(ProcessedMarker(key=key))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return False
    return True


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def report_attachment(db: Session, project: Project) -> list[tuple[str, bytes, str]]:
    """The vendor-ranking Excel as an email attachment (also kept with the project's files). Never blocks the email if it cannot be built."""
    try:
        from . import export
        name, data, _doc = export.export_ranking(db, project)
        return [(name, data, XLSX)]
    except Exception as exc:
        log.warning("could not build the ranking report for project %s: %s", project.id, exc)
        return []


def tell_owner(db: Session, project: Project, key: str, subject: str, body: str, attachments=None) -> bool:
    """Send once per `key`. Returns True if an email went out."""
    to = owner_email(db, project)
    if not to or not _mark(db, key):
        return False
    try:
        files = attachments() if callable(attachments) else attachments  # built only now, after the once-only check, never on every poll
        agentmail.send(to, f"[GMT-P{project.id}] {subject}", body, attachments=files)
    except Exception as exc:
        log.warning("owner email failed (%s): %s", key, exc)
        db.rollback()
        return False
    audit.log(db, "ai", "owner_notified", project.id, "project", project.id, channel="agentmail", subject=subject)
    return True


def _money(x) -> str:
    return f"{x:,.0f}" if isinstance(x, (int, float)) else "-"


def approval_email(db: Session, p: Project, ap: Approval) -> str:
    """Plain-language request with exactly what to reply."""
    a, i = ap.id, ap.payload or {}
    head = f"{ap.title}\nProject: {p.name}\n\n"
    if ap.type == "requirements_confirmation":
        reqs = db.scalars(select(Requirement).where(Requirement.project_id == p.id).order_by(Requirement.id)).all()
        seen, lines = set(), []
        for r in reqs:  # one labelled line per requirement ("Design pressure: 70 bar"), identical lines shown once, problems marked
            line = rfq_text.describe(r)
            key = re.sub(r"[^a-z0-9]", "", line.lower())
            if key in seen:
                continue
            seen.add(key)
            flag = ""
            why = rfq_text.uncertain_reason(r)
            if why:
                flag = f"  (!) {why}"
            elif any("Conflicts" in x for x in (r.issues or [])):
                flag = "  (!) conflicts with another value"
            lines.append(f"  #{r.id} [{r.category}]{' (MUST)' if r.mandatory else ''}{' NON-NEGOTIABLE' if r.non_negotiable else ''} {line}{flag}")
        rows = "\n".join(lines)
        from . import requirements as req_svc
        asks = [q for q in req_svc.open_questions(db, p) if q.startswith(("Confirm before", "The document gives", "The documents do not state"))]
        questions = ("\nPlease clarify before I contact vendors (rows marked (!) are held back from the vendor email until you answer):\n"
                     + "\n".join(f"  - {q}" for q in asks[:12]) + "\n") if asks else ""
        return head + f"I read your documents and found these requirements:\n{rows}\n{questions}\nReply:\n" \
            f"  `approve {a}` - confirm as shown\n  `non-negotiable 3,5` - mark ids as non-negotiable (then approve)\n" \
            "  `nda no` / `nda yes` - is an NDA needed before sharing documents?\n  `share specs, timeline` - what vendors may be told\n"
    if ap.type == "vendor_source":
        return head + "How should I find vendors?\n  `discover vendors` - I search Google Maps/Search + Apollo\n" \
            "  `upload list` - attach your CSV/XLSX vendor list to a reply\n"
    if ap.type in ("outreach_batch", "meeting"):
        emails = db.scalars(select(OutreachEmail).where(OutreachEmail.id.in_(i.get("email_ids", [])))).all()
        rows = "\n".join(f"  - {db.get(Vendor, e.vendor_id).name} <{e.to_email or 'NO EMAIL'}>: {e.subject}" for e in emails)
        sample = emails[0].body[:900] if emails else ""
        via = p.gmail_address or "your connected Gmail"
        return head + f"{len(emails)} email(s) ready. They will be sent from {via} (via Maton), 2-3 s apart, only after you approve:\n" \
            f"{rows}\n\nSample:\n---\n{sample}\n---\n\nReply `approve {a}` to send or `reject {a}` to redraft.\n"
    if ap.type == "vendor_selection":
        vs = db.scalars(select(Vendor).where(Vendor.project_id == p.id, Vendor.total_score > 0, Vendor.status != "rejected").order_by(Vendor.rank)).all()[:6]
        rows = "\n".join(f"  id {v.id}: {v.name} - score {v.total_score:.0f} ({v.status})" for v in vs)
        return head + f"Ranking so far (advice only, the choice is yours):\n{rows}\n\nReply `select vendor <id>` to choose.\n"
    if ap.type == "contract_send":
        c = db.scalar(select(Contract).where(Contract.project_id == p.id).order_by(Contract.id.desc()))
        an = (c.analysis if c else {}) or {}
        disc = "\n".join(f"  - [{d.get('severity')}] {d.get('item')}: expected {d.get('expected')}, found {d.get('found')}"
                         for d in an.get("discrepancies", [])) or "  none"
        risks = "\n".join(f"  - [{r.get('severity')}] {r.get('clause')}" for r in an.get("legal_risks", [])) or "  none"
        return head + f"{an.get('summary', '')}\nDiscrepancies:\n{disc}\nLegal risks:\n{risks}\n\n" \
            f"Reply `approve {a}` to send this review to GMT legal (I cannot approve the contract myself).\n"
    return head + f"Reply `approve {a}` or `reject {a}`. Reply `status` for a summary.\n"


def notify_pending_approvals() -> int:
    sent = 0
    with session_scope() as db:
        for ap in db.scalars(select(Approval).where(Approval.status == "pending").order_by(Approval.id)).all():
            p = db.get(Project, ap.project_id)
            body = approval_email(db, p, ap) if p else ""
            files = None
            if p and ap.type == "vendor_selection":
                body += "\nThe full vendor ranking report (shortlist, scoring metrics, compliance, reputation and sources) is attached as Excel.\n"
                files = lambda p=p: report_attachment(db, p)  # noqa: E731
            if p and tell_owner(db, p, f"notified:approval:{ap.id}", f"Action needed: {ap.title}", body, attachments=files):
                sent += 1
            db.commit()
    return sent


BLOCKER_HOW = {
    "gmail_not_connected": "Open the dashboard > this project > Outreach and paste your Maton Gmail key. It is a secret, so it is never sent by email.",
    "budget_unconfirmed": "Reply `budget confirmed` once a budget is cleared with finance, or `budget none` if there is no ceiling.",
    "competing_quotes_unconfigured": "Reply `competing quotes no` (vendors are never told about other quotes, recommended) or `competing quotes yes`.",
    "legal_act_unconfirmed": "GMT legal must confirm whether the Procurement Act 2023 applies. They record it in the dashboard with the legal token.",
}


def notify_blockers(db: Session, p: Project) -> bool:
    """When the project is stuck before vendor outreach, email the manager exactly what is missing and how to answer it (once per set of blockers)."""
    from . import blockers
    if p.stage != "outreach":
        return False
    todo = [b for b in blockers.project_blockers(db, p) if b.get("severity") == "blocker" and b["code"] != "manager_email_unverified"
            and not b["code"].startswith("approval_")]  # pending approvals already have their own "Action needed" email
    if not todo:
        return False
    key = f"notified:blockers:{p.id}:" + ",".join(sorted(b["code"] for b in todo))
    lines = "\n".join(f"  - {b['title']}: {BLOCKER_HOW.get(b['code'], b['detail'])}" for b in todo)
    return tell_owner(db, p, key, "Before I can email suppliers",
                      f"Vendors are found and shortlisted for {p.name}, but I cannot contact anyone until these are settled:\n{lines}\n\n"
                      "Reply to this email with the answers (one per line). I will continue as soon as they are all done, "
                      "then ask you to approve the supplier emails.\n")


def notify_events() -> int:
    """Progress + final details, by email, once each."""
    sent = 0
    with session_scope() as db:
        for p in db.scalars(select(Project)).all():
            sent += notify_blockers(db, p)
            new = [r for r in db.scalars(select(VendorResponse).where(VendorResponse.project_id == p.id).order_by(VendorResponse.id))
                   if db.scalar(select(ProcessedMarker.id).where(ProcessedMarker.key == f"notified:response:{r.id}")) is None]
            if new:
                rows = []
                for r in new:
                    x, v = r.extracted or {}, db.get(Vendor, r.vendor_id)
                    rows.append(f"  - {v.name if v else r.vendor_id}: price {_money(x.get('price'))} {x.get('currency', '')}, "
                                f"delivery {x.get('delivery_days', '-')} days, warranty {x.get('warranty_months', '-')} months"
                                + (f"; missing: {', '.join(r.missing)}" if r.missing else ""))
                if tell_owner(db, p, f"notified:responses:{p.id}:{new[-1].id}", f"{len(new)} new vendor quote(s)",
                              f"New vendor responses for {p.name}:\n" + "\n".join(rows) +
                              "\n\nI keep ranking them. Reply `status` any time; I will ask you before choosing anyone.\n"):
                    sent += 1
                for r in new:
                    _mark(db, f"notified:response:{r.id}")
            for c in db.scalars(select(Contract).where(Contract.project_id == p.id, Contract.status.in_(
                    ["legal_approved", "legal_rejected", "legal_changes_requested"]))):
                v = db.get(Vendor, c.vendor_id)
                sent += tell_owner(db, p, f"notified:contract:{c.id}:{c.status}", f"Legal decision: {c.status.replace('legal_', '').replace('_', ' ')}",
                                   f"GMT legal ({c.legal_decision_by or 'legal'}) decided on the contract with {v.name if v else c.vendor_id}: "
                                   f"{c.status.replace('legal_', '').replace('_', ' ')}.\n{c.legal_comment}\n")
            if p.stage == "closed":
                v = db.get(Vendor, p.selected_vendor_id) if p.selected_vendor_id else None
                resp = db.scalar(select(VendorResponse).where(VendorResponse.vendor_id == p.selected_vendor_id).order_by(VendorResponse.id.desc())) \
                    if v else None
                x = (resp.extracted if resp else {}) or {}
                sent += tell_owner(db, p, f"notified:closed:{p.id}", "Project complete, final details",
                                   f"{p.name} is complete.\n\nFinal status: {p.final_status}\nSelected vendor: {v.name if v else '-'}\n"
                                   f"Agreed quote: price {_money(x.get('price'))} {x.get('currency', '')}, delivery {x.get('delivery_days', '-')} days, "
                                   f"warranty {x.get('warranty_months', '-')} months\n\nThe full audit trail is in the dashboard. "
                                   "The final vendor ranking report is attached as Excel.\n", attachments=lambda p=p: report_attachment(db, p))
            db.commit()
    return sent
