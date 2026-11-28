"""File storage: local disk by default; ONE Google Drive folder (via Maton) when STORAGE_BACKEND=google."""
import logging
import re
import uuid
from pathlib import Path

from ..config import get_settings
from ..integrations import maton

log = logging.getLogger(__name__)


def save(project_id: int, filename: str, data: bytes) -> dict:
    """Returns {"path", "drive_file_id", "drive_link"}. In google mode nothing is written to local disk."""
    s = get_settings()
    safe = f"{uuid.uuid4().hex[:8]}_{re.sub(r'[^A-Za-z0-9._-]', '_', filename)}"
    if s.google_storage:
        try:
            up = maton.drive_upload(f"p{project_id}_{safe}", data, "application/octet-stream", s.drive_folder_id)
            return {"path": "", "drive_file_id": up["id"], "drive_link": up.get("webViewLink", "")}
        except Exception as exc:
            log.warning("Drive upload failed, falling back to local disk: %s", exc)
    updir = Path(s.upload_dir) / str(project_id)
    updir.mkdir(parents=True, exist_ok=True)
    path = updir / safe
    path.write_bytes(data)
    return {"path": str(path), "drive_file_id": "", "drive_link": ""}


def read(doc) -> bytes:
    """Bytes of a stored Document (local path, else Drive file, else its extracted text)."""
    if doc.path and Path(doc.path).exists():
        return Path(doc.path).read_bytes()
    if doc.drive_file_id and not doc.drive_file_id.startswith("sim-") and maton.live():
        return maton.drive_download(doc.drive_file_id)
    return (doc.text or "").encode()
