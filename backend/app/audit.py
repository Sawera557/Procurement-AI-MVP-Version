from sqlalchemy.orm import Session

import json
import logging
import queue
import threading
from datetime import datetime, timezone

from .config import get_settings
from .models import AuditLog

_log = logging.getLogger(__name__)
_q: "queue.Queue[list]" = queue.Queue()
_worker: threading.Thread | None = None


def _mirror(row: list) -> None:
    """Queue the record for the activity Google Sheet (only when STORAGE_BACKEND=google). Never blocks or raises."""
    global _worker
    if not get_settings().google_storage:
        return
    _q.put(row)
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_drain, daemon=True, name="activity-sheet")
        _worker.start()


def _drain() -> None:
    from .integrations import maton

    while True:
        try:
            batch = [_q.get(timeout=30)]
        except queue.Empty:
            return
        while len(batch) < 100:
            try:
                batch.append(_q.get_nowait())
            except queue.Empty:
                break
        try:
            maton.sheets_append(get_settings().activity_sheet_id, batch)
        except Exception as exc:  # the DB audit_logs table stays the source of truth
            _log.warning("activity sheet append failed (%d rows dropped): %s", len(batch), exc)


def log(db: Session, actor: str, action: str, project_id: int | None = None,
        entity: str = "", entity_id: int | None = None, **detail) -> AuditLog:
    """Append an audit record. Caller commits."""
    row = AuditLog(project_id=project_id, actor=actor, action=action, entity=entity,
                   entity_id=entity_id, detail=_jsonable(detail))
    db.add(row)
    db.flush()
    _mirror([datetime.now(timezone.utc).isoformat(timespec="seconds"), project_id or "", actor, action, entity,
             entity_id or "", json.dumps(row.detail, default=str)[:2000]])
    return row


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)
