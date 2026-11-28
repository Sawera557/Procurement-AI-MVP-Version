"""AgentMail channel: inbound manager emails -> chat; outbound approval notifications. Shares state with the dashboard."""
import logging
import re
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import session_scope
from ..integrations import agentmail
from ..models import Approval, ProcessedMarker, Project
from . import chat, workflow

log = logging.getLogger(__name__)
TAG = re.compile(r"\[GMT-P(\d+)\]", re.I)


def _mark(db: Session, key: str) -> bool:
    """True if newly marked (i.e. not processed before)."""
    if db.scalar(select(ProcessedMarker.id).where(ProcessedMarker.key == key)):
        return False
    db.add(ProcessedMarker(key=key))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return False
    return True


def strip_quoted(text: str) -> str:
    out = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^On .+ wrote:\s*$", line) or re.match(r"^-{2,}\s*Original Message", line, re.I):
            break
        out.append(line)
    return "\n".join(out).strip()


def _is_registered_manager(sender: str) -> bool:
    return sender in get_settings().manager_email_list


def _authorized(db: Session, sender: str) -> list[Project]:
    sender = sender.lower()
    mine = list(db.scalars(select(Project).where(Project.manager_email.ilike(sender), Project.stage != "closed")))
    if mine:
        return mine
    if _is_registered_manager(sender):
        return list(db.scalars(select(Project).where(Project.stage != "closed")))
    return []


NEW_PROJECT = re.compile(r"^\s*(?:new|start)\s+(?:procurement\s+)?project\s*[:\-]?\s*(.+)$", re.I)


def _ingest_attachments(db: Session, project: Project, m: dict) -> list[str]:
    """Files attached to a manager email go where the workflow needs them (spec / vendor list / contract)."""
    from . import contracts as contracts_svc, documents as docs, vendors as vendor_svc
    done: list[str] = []
    for att in m.get("attachments", []):
        name = att.get("filename") or att.get("name") or "attachment"
        try:
            data = agentmail.download_attachment(m["message_id"], att)
        except Exception as exc:
            log.warning("attachment download failed: %s", exc)
            done.append(f"{name}: could not download ({exc})")
            continue
        low = name.lower()
        if project.stage == "contract" and project.selected_vendor_id:
            doc = docs.store_document(db, project, name, data, kind="contract", vendor_id=project.selected_vendor_id)
            contracts_svc.register_contract(db, project, project.selected_vendor_id, doc)
            done.append(f"{name}: registered as the contract and analysed")
        elif project.stage in ("vendor_discovery",) and low.endswith((".csv", ".xlsx", ".xls")) or "vendor" in low:
            doc = docs.store_document(db, project, name, data, kind="vendor_list")
            res = vendor_svc.import_vendor_list(db, project, doc)
            project.vendor_source = project.vendor_source or "upload"
            for ap in db.scalars(select(Approval).where(Approval.project_id == project.id, Approval.type == "vendor_source",
                                                        Approval.status == "pending")):
                ap.status, ap.decided_by, ap.decision_data = "approved", "manager", {"mode": "upload"}
            done.append(f"{name}: imported vendor list ({res.get('added', '?')} vendors)")
        else:
            kind = "template" if "template" in low else "technical"
            doc = docs.store_document(db, project, name, data, kind=kind)
            if kind == "template":
                project.email_template = doc.text
            done.append(f"{name}: stored as {kind} document")
        audit.log(db, "manager", "attachment_ingested", project.id, "project", project.id, filename=name, via="agentmail")
    return done


def handle_inbound(db: Session, raw: dict) -> str | None:
    m = agentmail.normalize(raw)
    if not m["message_id"] or not _mark(db, f"agentmail:{m['message_id']}"):
        return None
    sender = parseaddr(m["from"])[1].lower()
    if not sender or sender == get_settings().agentmail_inbox.lower():
        return None
    projects = _authorized(db, sender)
    if not projects and not _is_registered_manager(sender):  # not a registered manager: ignore silently, but record it
        audit.log(db, "system", "agentmail_unauthorized_sender", None, detail_sender=sender)
        db.commit()
        return None
    if agentmail.live() and not m["message_id"].startswith("dev-"):  # list results may be previews: get the full message
        try:
            m = {**m, **{k: v for k, v in agentmail.normalize(agentmail.get_message(m["message_id"])).items() if v}}
        except Exception as exc:
            log.warning("could not fetch full message: %s", exc)
    tag = TAG.search(m["subject"])
    text = strip_quoted(m["text"]) or m["subject"]
    subject = m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + m["subject"]

    new = NEW_PROJECT.match(re.sub(r"\[GMT-P\d+\]", "", m["subject"]).strip()) or NEW_PROJECT.match(text.splitlines()[0] if text else "")
    if new and not tag:
        project = Project(name=new.group(1).strip()[:200], manager_email=sender)
        db.add(project)
        db.flush()
        audit.log(db, "manager", "project_created", project.id, "project", project.id, name=project.name, via="agentmail")
        files = _ingest_attachments(db, project, m)
        db.commit()
        workflow.advance_async(project.id)
        reply = (f"Project #{project.id} '{project.name}' created." + chr(10) + chr(10).join(files) + (chr(10) if files else "") +
                 ("I am reading your documents and will email you the requirements to confirm." if files else
                  "Attach the technical specification (PDF/Excel/Word) in a reply to start."))
        subject = f"Re: {m['subject']} [GMT-P{project.id}]"
        agentmail.send(sender, subject, reply, reply_to_message_id=m["message_id"])
        db.commit()
        return reply

    project = next((p for p in projects if tag and p.id == int(tag.group(1))), None)
    if project is None and len(projects) == 1:
        project = projects[0]
    if project is None:
        reply = ("Which project do you mean? Reply with the project tag in the subject:" + chr(10) +
                 chr(10).join(f"  [GMT-P{p.id}] {p.name}" for p in projects)) if projects else             "No open projects. Start one by emailing me with the subject `New project: <name>` and the technical spec attached."
    else:
        files = _ingest_attachments(db, project, m)
        if files:
            db.commit()
            workflow.advance_async(project.id)
        has_text = bool(strip_quoted(m["text"]))
        answer = chat.handle_message(db, project, text, channel="agentmail", by=f"manager:{sender}") if (has_text or not files) else ""
        reply = chr(10).join(x for x in [chr(10).join(files), answer] if x) or chat.status_summary(db, project)
        if not TAG.search(subject):
            subject += f" [GMT-P{project.id}]"
    agentmail.send(sender, subject, reply, reply_to_message_id=m["message_id"])
    db.commit()
    return reply


def poll_inbox() -> int:
    n = 0
    try:
        msgs = agentmail.list_messages(30)
    except Exception as exc:
        log.warning("AgentMail poll failed: %s", exc)
        return 0
    for raw in msgs:
        with session_scope() as db:
            try:
                n += handle_inbound(db, raw) is not None
            except Exception:
                log.exception("inbound handling failed")
    return n


def notify_pending_approvals() -> int:
    """Kept for the scheduler: the owner channel lives in services.owner."""
    from . import owner
    return owner.notify_pending_approvals() + owner.notify_events()
