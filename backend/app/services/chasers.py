"""Chasing suppliers who have not replied. The AI only DRAFTS the chaser and asks the manager to approve it, like every other email.

A supplier is due a chaser when it was contacted, has not answered, and the last email to it (the RFQ or a previous chaser) is older
than CHASE_AFTER_DAYS. At most MAX_CHASERS per supplier, and never while a chaser is already waiting for approval or sending."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import EmailMessage, OutreachEmail, Project, Vendor
from . import outreach

MAX_CHASERS = 2


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)  # SQLite returns naive datetimes


def due_vendors(db: Session, project: Project, now: datetime | None = None) -> list[tuple[Vendor, OutreachEmail]]:
    """[(vendor, the email to chase)] for suppliers that have gone quiet."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=get_settings().chase_after_days)
    out = []
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status == "contacted")):
        mails = db.scalars(select(OutreachEmail).where(OutreachEmail.vendor_id == v.id, OutreachEmail.kind.in_(("outreach", "chaser")))
                           .order_by(OutreachEmail.id)).all()
        sent = [m for m in mails if m.status == "sent" and m.sent_at]
        if not sent or any(m.kind == "chaser" and m.status in ("draft", "approved") for m in mails):
            continue
        if sum(1 for m in sent if m.kind == "chaser") >= MAX_CHASERS:
            continue
        if db.scalar(select(EmailMessage.id).where(EmailMessage.vendor_id == v.id, EmailMessage.direction == "in").limit(1)):
            continue  # they have written back; the follow-up logic handles what is missing
        last = max(sent, key=lambda m: _aware(m.sent_at))
        if _aware(last.sent_at) <= cutoff:
            out.append((v, next(m for m in sent if m.kind == "outreach") if any(m.kind == "outreach" for m in sent) else last))
    return out


def draft_chasers(db: Session, project: Project, now: datetime | None = None) -> int:
    """Draft one chaser per quiet supplier (in the RFQ's own thread) and ask the manager to approve the batch. Returns how many."""
    due = due_vendors(db, project, now)
    if not due:
        return 0
    when = (f" We would be grateful for your quotation by {_aware(project.rfq_deadline):%d %B %Y}." if project.rfq_deadline else "")
    drafts = []
    for v, first in due:
        body = (f"Dear {v.name} team,\n\nWe wrote to you recently about {project.name} and have not yet received your quotation.{when} "
                "If you need anything more from us to quote, or if you are unable to bid, please let us know.\n\n"
                f"This is a request for information only and not a purchase commitment.\n\n{project.signature}\n")
        e = OutreachEmail(project_id=project.id, vendor_id=v.id, kind="chaser", to_email=first.to_email or v.email,
                          subject="Re: " + first.subject.removeprefix("Re: "), body=body, reply_to_thread=first.thread_id)
        db.add(e)
        drafts.append(e)
    db.flush()
    names = ", ".join(v.name for v, _ in due[:3]) + ("…" if len(due) > 3 else "")
    outreach.create_batch_approval(db, project, drafts, "outreach_batch", f"Chase {len(drafts)} supplier(s) who have not replied: {names}")
    audit.log(db, "ai", "chasers_drafted", project.id, "project", project.id, count=len(drafts))
    return len(drafts)


def run_all() -> dict:
    """Scheduler entry: draft chasers for every purchase that is collecting quotes."""
    from ..db import session_scope
    res = {}
    with session_scope() as db:
        for p in db.scalars(select(Project).where(Project.stage == "monitoring", Project.archived.is_(False))):
            n = draft_chasers(db, p)
            if n:
                res[str(p.id)] = n
    return res
