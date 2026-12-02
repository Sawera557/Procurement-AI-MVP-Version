"""Per-project Maton credentials for the client's Gmail (vendor outreach, replies, negotiation only).

Each project carries its own client Maton key, stored encrypted at rest and never returned by the API (only its last 4
characters). The platform key (Drive / Sheets) is separate and lives in the server environment. A manager who already
connected a Gmail on an earlier project may be OFFERED that key for a new project; it is copied only after they say yes.
"""
import logging
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import Project, ProjectMatonKey

log = logging.getLogger(__name__)
_fernet: Fernet | None = None


def _cipher() -> Fernet:
    """Master key from SECRETS_KEY, else a key file next to the database (created once). Losing it means re-entering keys."""
    global _fernet
    if _fernet is None:
        s = get_settings()
        key = (s.secrets_key or "").encode()
        if not key:
            path = Path(s.upload_dir).parent / "secret.key"
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_bytes(Fernet.generate_key())
            key = path.read_bytes().strip()
        _fernet = Fernet(key)
    return _fernet


def reset_cipher() -> None:  # tests
    global _fernet
    _fernet = None


def set_key(db: Session, project_id: int, api_key: str, connection_id: str = "") -> ProjectMatonKey:
    api_key = (api_key or "").strip()
    if len(api_key) < 8:
        raise ValueError("That does not look like a Maton API key.")
    row = db.scalar(select(ProjectMatonKey).where(ProjectMatonKey.project_id == project_id))
    if not row:
        row = ProjectMatonKey(project_id=project_id)
        db.add(row)
    row.key_enc = _cipher().encrypt(api_key.encode()).decode()
    row.connection_id = (connection_id or "").strip()
    row.last4 = api_key[-4:]
    db.flush()
    return row


GOOGLE = "google:"


def set_google(db: Session, project_id: int, refresh_token: str) -> ProjectMatonKey:
    """Store a Google OAuth refresh token for this project's Gmail (same table and encryption as a Maton key)."""
    row = db.scalar(select(ProjectMatonKey).where(ProjectMatonKey.project_id == project_id))
    if not row:
        row = ProjectMatonKey(project_id=project_id)
        db.add(row)
    row.key_enc = _cipher().encrypt((GOOGLE + refresh_token).encode()).decode()
    row.connection_id = ""
    row.last4 = "OAuth"
    db.flush()
    return row


def creds(db: Session, project_id: int) -> dict | None:
    """{"key", "conn"} for this project's Gmail, or None (then Gmail is simulated). Never falls back to another project."""
    row = db.scalar(select(ProjectMatonKey).where(ProjectMatonKey.project_id == project_id))
    if not row or not row.key_enc:
        return None
    try:
        raw = _cipher().decrypt(row.key_enc.encode()).decode()
        if raw.startswith(GOOGLE):
            return {"key": raw[len(GOOGLE):], "conn": "", "provider": "google"}
        return {"key": raw, "conn": row.connection_id}
    except InvalidToken:
        log.error("Stored Maton key for project %s cannot be decrypted (SECRETS_KEY changed?)", project_id)
        return None


def has_key(db: Session, project_id: int) -> bool:
    return creds(db, project_id) is not None


def last4(db: Session, project_id: int) -> str:
    row = db.scalar(select(ProjectMatonKey).where(ProjectMatonKey.project_id == project_id))
    return row.last4 if row else ""


def clear(db: Session, project_id: int) -> None:
    row = db.scalar(select(ProjectMatonKey).where(ProjectMatonKey.project_id == project_id))
    if row:
        db.delete(row)


def previous_options(db: Session, exclude_project_id: int) -> list[dict]:
    """Earlier projects that already have a connected Gmail key: what we can ASK the manager about reusing. No secrets."""
    out = []
    for row in db.scalars(select(ProjectMatonKey).where(ProjectMatonKey.project_id != exclude_project_id)
                          .order_by(ProjectMatonKey.id.desc())):
        p = db.get(Project, row.project_id)
        if p and p.gmail_address and creds(db, p.id):
            out.append({"project_id": p.id, "project_name": p.name, "gmail_address": p.gmail_address, "key_ends_with": row.last4})
    return out


def reuse(db: Session, from_project_id: int, to_project: Project) -> dict:
    """Copy an earlier project's Maton key + Gmail address to this project. Call only after the manager agreed."""
    src = db.get(Project, from_project_id)
    c = creds(db, from_project_id) if src else None
    if not src or not c:
        raise ValueError("That project has no saved Gmail connection.")
    if c.get("provider") == "google":  # a Sign-in-with-Google refresh token must stay a Google credential, not become a "Maton key"
        set_google(db, to_project.id, c["key"])
    else:
        set_key(db, to_project.id, c["key"], c["conn"])
    to_project.gmail_address, to_project.gmail_connected = src.gmail_address, True
    audit.log(db, "manager", "gmail_reused_from_previous_project", to_project.id, "project", to_project.id,
              from_project=from_project_id, address=src.gmail_address)
    return {"gmail_address": src.gmail_address}
