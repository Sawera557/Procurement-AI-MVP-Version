import logging

from apscheduler.schedulers.background import BackgroundScheduler

from ..config import get_settings
from ..services import chasers, inbox
from .graphs import run_worker

log = logging.getLogger(__name__)
_sched: BackgroundScheduler | None = None


def start() -> BackgroundScheduler | None:
    global _sched
    s = get_settings()
    if not s.enable_scheduler or _sched:
        return _sched
    _sched = BackgroundScheduler(timezone="UTC")
    opts = dict(max_instances=1, coalesce=True, misfire_grace_time=60)
    _sched.add_job(run_worker, "interval", minutes=s.response_worker_minutes, args=["response_collection"],
                   id="response_collection", **opts)
    _sched.add_job(run_worker, "interval", minutes=s.evaluation_worker_minutes, args=["evaluation_negotiation"],
                   id="evaluation_negotiation", **opts)
    _sched.add_job(lambda: (inbox.poll_inbox(), inbox.notify_pending_approvals()), "interval",
                   minutes=s.agentmail_poll_minutes, id="agentmail", **opts)
    _sched.add_job(chasers.run_all, "interval", hours=6, id="chasers", **opts)  # drafts only; sending still needs approval
    _sched.start()
    log.info("scheduler started")
    return _sched


def stop() -> None:
    global _sched
    if _sched:
        _sched.shutdown(wait=False)
        _sched = None
