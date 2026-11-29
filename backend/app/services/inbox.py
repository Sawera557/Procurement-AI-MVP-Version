"""AgentMail channel: inbound manager emails -> chat; outbound approval notifications. Shares state with the dashboard."""
import logging
import re
from email.utils import parseaddr
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import session_scope
from ..integrations import agentmail
from ..models import Approval, ProcessedMarker, Project
from . import chat, manager_identity, workflow

log = logging.getLogger(__name__)
TAG = re.compile(r"\[GMT-P(\d+)\]", re.I)
_REF_IN_TEXT = re.compile(r"\bGMT[-\s]?P?\s?(\d{1,6})\b|\bproject\s*(?:id|ref(?:erence)?|no\.?|number)?\s*[#:]?\s*(?:GMT[-\s]?)?P?(\d{1,6})\b", re.I)


def mentioned_ref(subject: str, body: str) -> int | None:
    """A project ID the manager wrote in the subject or text: 'GMT-P8', 'GMT8', 'project 8', 'project ID: P8'."""
    for text in (subject or "", body or ""):
        m = _REF_IN_TEXT.search(text)
        if m:
            return int(m.group(1) or m.group(2))
    return None


COMMAND_LINE = re.compile(r"^(approve|reject|nda|share|non-negotiable|non negotiable|select|discover|upload|confirm|choose|status|budget|competing)\b", re.I)
REPORT_REQUEST = re.compile(r"\b(report|excel|spreadsheet|xlsx|ranking)\b", re.I)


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
    if not manager_identity.is_verified(db, sender):  # any address may be a manager, but only after proving it owns it
        return []
    mine = list(db.scalars(select(Project).where(Project.manager_email.ilike(sender), Project.stage != "closed")))
    if mine:
        return mine
    if _is_registered_manager(sender):
        return list(db.scalars(select(Project).where(Project.stage != "closed")))
    return []


OK_EXT = {".pdf", ".xlsx", ".xlsm", ".xls", ".docx", ".txt", ".md", ".csv", ".tsv", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
MAX_ATTACHMENT = 25_000_000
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
        if Path(low).suffix not in OK_EXT:
            done.append(f"{name}: file type not supported (send PDF, Word, Excel, CSV, text or an image), skipped")
            continue
        if len(data) > MAX_ATTACHMENT:
            done.append(f"{name}: larger than {MAX_ATTACHMENT // 1_000_000} MB, skipped")
            continue
        try:
            with db.begin_nested():  # one unreadable file must not undo the others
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
        except Exception as exc:
            log.warning("attachment %s failed: %s", name, exc)
            done.append(f"{name}: could not be read ({str(exc)[:80]})")
            continue
        audit.log(db, "manager", "attachment_ingested", project.id, "project", project.id, filename=name, via="agentmail")
    return done


def _details_document(db: Session, project: Project, m: dict, first_line_is_command: bool) -> str | None:
    """Details typed in the email body (budget, deadline, quantities...) become a document the requirement reader sees."""
    from . import documents as docs
    body = strip_quoted(m.get("text") or "")
    lines = body.splitlines()
    if first_line_is_command and lines:
        lines = lines[1:]
    body = chr(10).join(lines).strip()
    if len(body) < 20:
        return None
    docs.store_document(db, project, "email_details.txt", (f"Email subject: {m.get('subject', '')}" + chr(10) + chr(10) + body).encode(),
                        kind="technical")
    project.description = project.description or body[:1000]
    return "email_details.txt: your message text was stored as a requirements document"


AUTO_SENDER = re.compile(r"^(no-?reply|do-?not-?reply|mailer-daemon|postmaster|bounce)", re.I)


def _replay_pending(db: Session, sender: str) -> None:
    """The first email an address sent (before it was confirmed) is processed now, not lost."""
    keys = list(db.scalars(select(ProcessedMarker).where(ProcessedMarker.key.like(f"pending:{sender}:%"))))
    for k in keys:
        mid = k.key.split(":", 2)[2]
        db.delete(k)
        done = db.scalar(select(ProcessedMarker).where(ProcessedMarker.key == f"agentmail:{mid}"))
        if done:
            db.delete(done)
        db.commit()
        if agentmail.live() and not mid.startswith("dev-"):
            try:
                handle_inbound(db, {"message_id": mid})
            except Exception:
                log.exception("replaying first email failed")


def handle_inbound(db: Session, raw: dict) -> str | None:
    m = agentmail.normalize(raw)
    if not m["message_id"]:
        return None
    if agentmail.live() and not m["message_id"].startswith("dev-"):
        # never trust the webhook payload for WHO sent it: re-read the message from AgentMail by id
        try:
            m = {**m, **{k: v for k, v in agentmail.normalize(agentmail.get_message(m["message_id"])).items() if v}}
        except Exception as exc:
            log.warning("could not fetch message %s from AgentMail, ignoring it: %s", m["message_id"], exc)
            return None
    if not _mark(db, f"agentmail:{m['message_id']}"):
        return None
    sender = parseaddr(m["from"])[1].lower()
    if not sender or sender == get_settings().agentmail_inbox.lower():
        return None
    if not manager_identity.is_verified(db, sender):
        # an address that asked to be verified answers with its code
        if manager_identity.confirm_from_reply(db, sender, m["text"] or m["subject"]):
            db.commit()  # the recipient check reads the verification from its own session
            agentmail.send(sender, m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + (m["subject"] or "Confirmed"),
                           "Thank you, your email is confirmed. I will send you approvals and progress here. "
                           "You can start a project by emailing me `New project: <name>` with the specification attached "
                           "and any details (budget, deadline, quantities) in the message.",
                           reply_to_message_id=m["message_id"])
            db.commit()
            _replay_pending(db, sender)
            return "verified"
        # first contact from an unknown address: ask them to confirm it is theirs (rate-limited, fixed-content message)
        if not AUTO_SENDER.match(sender) and manager_identity.EMAIL_RX.match(sender):
            try:
                if not manager_identity.has_pending_code(db, sender):
                    manager_identity.request_verification(db, sender)
                if agentmail.live() and not m["message_id"].startswith("dev-"):
                    db.add(ProcessedMarker(key=f"pending:{sender}:{m['message_id']}"))
                db.commit()
                return "verification_sent"
            except Exception as exc:
                log.info("verification not sent to %s: %s", sender, exc)
                db.rollback()
        audit.log(db, "system", "agentmail_unauthorized_sender", None, detail_sender=sender)
        db.commit()
        return None
    projects = _authorized(db, sender)
    tag = TAG.search(m["subject"])
    text = strip_quoted(m["text"]) or m["subject"]
    subject = m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + m["subject"]

    new = NEW_PROJECT.match(re.sub(r"\[GMT-P\d+\]", "", m["subject"]).strip())
    first_line_cmd = False
    if not new and not tag:
        new = NEW_PROJECT.match(text.splitlines()[0] if text else "")
        first_line_cmd = bool(new)
    # a verified manager with no open project who just sends documents: start a project from the subject
    clean_subject = re.sub(r"^\s*((re|fwd?)\s*:\s*)+", "", re.sub(r"\[GMT-P\d+\]", "", m["subject"]), flags=re.I).strip()
    if not new and not tag and not projects and m.get("attachments") and clean_subject:
        new = re.match(r"(.+)", clean_subject)
    if new and not tag:
        project = Project(name=new.group(1).strip()[:200], manager_email=sender)
        db.add(project)
        db.flush()
        audit.log(db, "manager", "project_created", project.id, "project", project.id, name=project.name, via="agentmail")
        files = _ingest_attachments(db, project, m)
        note = _details_document(db, project, m, first_line_cmd)
        if note:
            files.append(note)
        db.commit()
        workflow.advance_async(project.id)
        got_docs = any("stored as technical" in f or "requirements document" in f for f in files)
        reply = (f"Project GMT-P{project.id} '{project.name}' created." + chr(10) +
                 f"Your project ID is GMT-P{project.id}. Mention it in any email to me (for example: status of GMT-P{project.id}, or send the report for GMT-P{project.id}) "
                 "and I will answer about that project." + chr(10) + chr(10).join(files) + (chr(10) if files else "") +
                 ("I am reading your documents and will email you the requirements to confirm." if got_docs else
                  "Reply with the technical specification (PDF/Excel/Word) or type the details to start."))
        subject = f"Re: {m['subject']} [GMT-P{project.id}]"
        agentmail.send(sender, subject, reply, reply_to_message_id=m["message_id"])
        db.commit()
        return reply

    # the project the manager means: its ID in the subject tag, or mentioned anywhere in the email ("status of GMT-P8", "project 8")
    ref_id = int(tag.group(1)) if tag else mentioned_ref(m["subject"], text)
    project = next((p for p in projects if ref_id and p.id == ref_id), None)
    if project is None and ref_id:  # a closed project, or one that is not theirs / does not exist
        cand = db.get(Project, ref_id)
        if cand and (str(cand.manager_email or "").lower() == sender or _is_registered_manager(sender)):
            project = cand
    if project is None and ref_id:
        reply = (f"I could not find project GMT-P{ref_id} for your email address. "
                 + (("Your open projects:" + chr(10) + chr(10).join(f"  GMT-P{p.id}  {p.name}" for p in projects)) if projects else
                    "You have no open projects."))
    elif project is None and len(projects) == 1:
        project = projects[0]
    if project is None and not ref_id:
        reply = ("Which project do you mean? Mention its project ID (for example GMT-P" + (str(projects[0].id) if projects else "8") + ") in your email:" + chr(10) +
                 chr(10).join(f"  GMT-P{p.id}  {p.name}" for p in projects)) if projects else \
            "No open projects. Start one by emailing me with the subject `New project: <name>` and the technical spec attached."
    if project is None:
        pass
    else:
        files = _ingest_attachments(db, project, m)
        if files:
            db.commit()
            workflow.advance_async(project.id)
        has_text = bool(strip_quoted(m["text"]))
        if has_text and REPORT_REQUEST.search(strip_quoted(m["text"]).splitlines()[0]):  # "send me the report / excel / ranking"
            from . import owner
            files = owner.report_attachment(db, project)
            from sqlalchemy import func
            from ..models import Vendor
            n_vendors = db.scalar(select(func.count()).select_from(Vendor).where(Vendor.project_id == project.id)) or 0
            if not files:
                reply = "I could not build the report yet. Reply `status` for where the project stands."
            elif n_vendors == 0:
                reply = (f"No vendors have been found yet (the project is at '{project.stage}'), so the ranking sheets in the attached Excel are empty; "
                         "only the Requirements sheet is filled. Confirm the requirements first, then reply `discover vendors` (or attach your vendor list) "
                         "and ask again for the report once vendors and quotes are in.")
            else:
                reply = "The vendor ranking report is attached (Excel): shortlist, scoring metrics, compliance matrix, quotes, reputation and sources."
            agentmail.send(sender, subject if TAG.search(subject) else subject + f" [GMT-P{project.id}]", reply,
                           reply_to_message_id=m["message_id"], attachments=files)
            db.commit()
            return reply
        cmd_lines = [ln.strip().strip("`") for ln in text.splitlines() if ln.strip()]
        if len(cmd_lines) > 1 and all(COMMAND_LINE.match(ln) for ln in cmd_lines):
            # several commands in one reply ("approve 33 / nda no / share specs, timeline", exactly as the AI's email suggests): run EACH one,
            # otherwise only one of them took effect and the project stalled
            # answers first, decisions last: "approve" needs the NDA and sharing answers that are written on the lines below it
            cmd_lines.sort(key=lambda ln: bool(re.match(r"(approve|reject|select|confirm|choose)\b", ln, re.I)))
            answer = chr(10).join(chat.handle_message(db, project, ln, channel="agentmail", by=f"manager:{sender}", rules_only=True) for ln in cmd_lines)
        else:
            answer = chat.handle_message(db, project, text, channel="agentmail", by=f"manager:{sender}",
                                         rules_only=bool(COMMAND_LINE.match(text.strip()))) if (has_text or not files) else ""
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
