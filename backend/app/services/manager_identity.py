"""Manager identity: the manager gives ANY email address; we prove they own it before trusting it.

Flow: manager enters their email (dashboard) -> AgentMail sends a 6-digit code to it -> the manager either replies to that
email with the code or types it in the dashboard -> the address becomes verified and from then on AgentMail talks to it
(approvals, progress, final details) and accepts its commands. Unverified addresses are never written to except with the
single verification message, and never obeyed. MANAGER_EMAILS in the environment remains an optional pre-trusted list.
"""
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..integrations import agentmail
from ..models import ManagerEmail

CODE_TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 3
EMAIL_RX = re.compile(r"^[^@\s<>\",;]+@[^@\s<>\",;]+\.[A-Za-z]{2,}$")
CODE_RX = re.compile(r"(?<!\d)(\d{6})(?!\d)")


class IdentityError(Exception):
    pass


def normalize(email: str) -> str:
    return (email or "").strip().lower()


def _hash(email: str, code: str) -> str:
    return hashlib.sha256(f"{email}:{code}".encode()).hexdigest()


def is_verified(db: Session, email: str) -> bool:
    email = normalize(email)
    if not email:
        return False
    if email in get_settings().manager_email_list:
        return True
    return bool(db.scalar(select(ManagerEmail.id).where(ManagerEmail.email == email, ManagerEmail.verified.is_(True))))


def has_pending_code(db: Session, email: str) -> bool:
    """A still-valid code was already sent: stray emails must not replace it (that would invalidate the code in their inbox)."""
    row = db.scalar(select(ManagerEmail).where(ManagerEmail.email == normalize(email)))
    if not row or not row.code_hash or not row.code_expires_at:
        return False
    exp = row.code_expires_at if row.code_expires_at.tzinfo else row.code_expires_at.replace(tzinfo=timezone.utc)
    return exp > datetime.now(timezone.utc) and row.attempts < MAX_ATTEMPTS


def request_verification(db: Session, email: str) -> dict:
    """Send a fresh code. Returns {"verified": bool, "sent": bool}. Rate-limited so this cannot be used to spam an address."""
    email = normalize(email)
    if not EMAIL_RX.match(email) or len(email) > 200:
        raise IdentityError("That does not look like a valid email address.")
    if email == get_settings().agentmail_inbox.lower():
        raise IdentityError("Use your own email address, not the AI mailbox.")
    if is_verified(db, email):
        return {"verified": True, "sent": False}
    now = datetime.now(timezone.utc)
    row = db.scalar(select(ManagerEmail).where(ManagerEmail.email == email))
    if not row:
        row = ManagerEmail(email=email, sent_log=[])
        db.add(row)
    recent = [t for t in (row.sent_log or []) if datetime.fromisoformat(t) > now - timedelta(hours=1)]
    if len(recent) >= MAX_CODES_PER_HOUR:
        raise IdentityError("Too many codes were requested for this address. Try again in an hour.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    row.code_hash, row.code_expires_at, row.attempts = _hash(email, code), now + CODE_TTL, 0
    row.sent_log = recent + [now.isoformat()]
    db.flush()
    agentmail.send_verification(email, code, int(CODE_TTL.total_seconds() // 60))
    audit.log(db, "system", "manager_email_code_sent", None, "manager_email", row.id, email=email)
    return {"verified": False, "sent": True}


def confirm(db: Session, email: str, code: str) -> bool:
    """True when the code is right. Wrong/expired codes count against a small attempt budget."""
    email = normalize(email)
    row = db.scalar(select(ManagerEmail).where(ManagerEmail.email == email))
    if not row:
        return False
    if row.verified:
        return True
    if not row.code_hash:
        return False
    exp = row.code_expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if row.attempts >= MAX_ATTEMPTS or not exp or exp < datetime.now(timezone.utc):
        return False
    row.attempts += 1
    if not hmac.compare_digest(row.code_hash, _hash(email, (code or "").strip())):
        db.flush()
        return False
    row.verified, row.verified_at, row.code_hash = True, datetime.now(timezone.utc), ""
    db.flush()
    audit.log(db, "manager", "manager_email_verified", None, "manager_email", row.id, email=email)
    return True


def confirm_from_reply(db: Session, sender: str, text: str) -> bool:
    """The manager replied to the verification email with the code (the sender address also proves mailbox ownership)."""
    m = CODE_RX.search(text or "")
    return bool(m) and confirm(db, sender, m.group(1))
