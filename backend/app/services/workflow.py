"""Glue: run workflow steps off the request thread, serialised per project."""
import logging
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from sqlalchemy import select

from ..db import session_scope
from ..models import OutreachEmail, Project

log = logging.getLogger(__name__)
_locks: dict[int, threading.RLock] = defaultdict(threading.RLock)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wf")
SYNC = False  # tests flip this to run inline


@contextmanager
def project_lock(project_id: int):
    with _locks[project_id]:
        yield


def advance(project_id: int) -> dict:
    from ..graph import orchestrator

    with project_lock(project_id):
        return orchestrator.advance(project_id)


def finish_decision(project_id: int, send_email_ids: list[int]) -> None:
    """After an approval: send non-graph emails (follow-ups, negotiation, meetings), then let the graph proceed."""
    from . import outreach

    try:
        with project_lock(project_id):
            if send_email_ids:
                with session_scope() as db:
                    p = db.get(Project, project_id)
                    emails = db.scalars(select(OutreachEmail).where(OutreachEmail.id.in_(send_email_ids),
                                                                    OutreachEmail.status == "approved")).all()
                    outreach.send_emails(db, p, list(emails), auto_within_bounds=False)
        advance(project_id)
    except Exception:
        log.exception("finish_decision failed for project %s", project_id)


def submit(fn, *args) -> None:
    if SYNC:
        fn(*args)
    else:
        _pool.submit(fn, *args)


def advance_async(project_id: int) -> None:
    submit(_safe_advance, project_id)


def _safe_advance(project_id: int) -> None:
    try:
        advance(project_id)
    except Exception:
        log.exception("advance failed for project %s", project_id)
