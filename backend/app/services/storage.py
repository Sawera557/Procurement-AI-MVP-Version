"""File storage: local disk by default; ONE Google Drive folder (via Maton) when STORAGE_BACKEND=google."""
import logging
import re
import uuid
from pathlib import Path

import httpx

from ..config import get_settings
from ..integrations import maton

log = logging.getLogger(__name__)


def save(project_id: int, filename: str, data: bytes) -> dict:
    """Returns {"path", "drive_file_id", "drive_link"}. In google mode nothing is written to local disk."""
    s = get_settings()
    safe = f"{uuid.uuid4().hex[:8]}_{re.sub(r'[^A-Za-z0-9._-]', '_', filename)}"
    if s.supabase_storage:
        try:
            key = f"p{project_id}/{safe}"
            _sb_put(key, data)
            return {"path": "", "drive_file_id": f"sb:{key}", "drive_link": ""}
        except Exception as exc:
            log.warning("Supabase upload failed, falling back to local disk: %s", exc)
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


def _sb_headers() -> dict:
    return {"apikey": get_settings().supabase_secret_key}


def _sb_base() -> str:
    return get_settings().supabase_url.rstrip("/") + "/storage/v1"


def _sb_put(key: str, data: bytes) -> None:
    """Upload to the PRIVATE bucket (created on first use). Files are only reachable through this backend's secret key."""
    bucket = get_settings().supabase_bucket
    url = f"{_sb_base()}/object/{bucket}/{key}"
    r = httpx.post(url, headers={**_sb_headers(), "Content-Type": "application/octet-stream", "x-upsert": "true"}, content=data, timeout=60)
    if r.status_code in (400, 404) and "ucket" in r.text:
        httpx.post(f"{_sb_base()}/bucket", headers=_sb_headers(), json={"id": bucket, "name": bucket, "public": False}, timeout=30)
        r = httpx.post(url, headers={**_sb_headers(), "Content-Type": "application/octet-stream", "x-upsert": "true"}, content=data, timeout=60)
    r.raise_for_status()


def delete(doc) -> None:
    """Remove a Document's file from Supabase storage (local files are left alone). Never raises."""
    if (getattr(doc, "drive_file_id", "") or "").startswith("sb:"):
        try:
            httpx.delete(f"{_sb_base()}/object/{get_settings().supabase_bucket}/{doc.drive_file_id[3:]}", headers=_sb_headers(), timeout=30)
        except Exception as exc:
            log.warning("Supabase delete failed: %s", exc)


def read(doc) -> bytes:
    """Bytes of a stored Document (local path, else Drive file, else its extracted text)."""
    if doc.path and Path(doc.path).exists():
        return Path(doc.path).read_bytes()
    if (doc.drive_file_id or "").startswith("sb:"):
        r = httpx.get(f"{_sb_base()}/object/{get_settings().supabase_bucket}/{doc.drive_file_id[3:]}", headers=_sb_headers(), timeout=60)
        r.raise_for_status()
        return r.content
    if doc.drive_file_id and not doc.drive_file_id.startswith("sim-") and maton.live():
        return maton.drive_download(doc.drive_file_id)
    return (doc.text or "").encode()
