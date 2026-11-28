"""The two scheduled LangGraph workers.

Agent 1 (response collection):  select_threads -> fetch -> extract -> finalize
Agent 2 (evaluation & negotiation): select_projects -> compare -> negotiate -> finalize

Both run on a checkpointed thread per run, commit per project, and log a WorkerRun row, so a crash mid-run loses nothing.
Both are strictly limited to approved vendor threads (see guardrails.approved_thread_ids).
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from .. import audit
from ..db import session_scope
from ..graph.checkpointer import get_checkpointer
from ..guardrails import approved_thread_ids
from ..models import Project, Vendor, WorkerRun
from ..services import evaluation, negotiation, responses, workflow

log = logging.getLogger(__name__)
ACTIVE_STAGES = ("monitoring", "selection", "contract")


class WState(TypedDict, total=False):
    run_id: int
    project_ids: list[int]
    results: dict


# ------------------------------------------------------------------ Agent 1
def a1_select(state: WState):
    with session_scope() as db:
        ids = sorted({pid for (pid, _, _) in approved_thread_ids(db)})
        ids = [i for i in ids if db.get(Project, i).stage in ACTIVE_STAGES]
    return {"project_ids": ids, "results": {}}


def a1_fetch(state: WState):
    res = dict(state.get("results", {}))
    for pid in state["project_ids"]:
        try:
            with session_scope() as db:
                p = db.get(Project, pid)
                n = sum(responses.fetch_thread(db, p, vid, tid) for (_, vid, tid) in approved_thread_ids(db, pid))
                res[str(pid)] = {"fetched": n}
        except Exception as exc:
            log.exception("fetch failed for project %s", pid)
            res[str(pid)] = {"error": str(exc)[:200]}
    return {"results": res}


def a1_extract(state: WState):
    res = dict(state.get("results", {}))
    for pid in state["project_ids"]:
        if "error" in res.get(str(pid), {}):
            continue
        try:
            with session_scope() as db:
                p = db.get(Project, pid)
                res[str(pid)] = {**res.get(str(pid), {}), **responses.process_inbound(db, p)}
        except Exception as exc:
            log.exception("extract failed for project %s", pid)
            res[str(pid)] = {"error": str(exc)[:200]}
    return {"results": res}


# ------------------------------------------------------------------ Agent 2
def a2_select(state: WState):
    with session_scope() as db:
        ids = []
        for p in db.scalars(select(Project).where(Project.stage.in_(ACTIVE_STAGES))):
            if db.scalar(select(Vendor.id).where(Vendor.project_id == p.id, Vendor.status.in_(["responded", "selected"]))):
                ids.append(p.id)
    return {"project_ids": ids, "results": {}}


def a2_compare(state: WState):
    res = dict(state.get("results", {}))
    for pid in state["project_ids"]:
        try:
            with session_scope() as db:
                ranked = evaluation.score_vendors(db, db.get(Project, pid), reshortlist=False)
                res[str(pid)] = {"ranked": [(v.name, v.total_score) for v in ranked[:5]]}
        except Exception as exc:
            log.exception("compare failed for project %s", pid)
            res[str(pid)] = {"error": str(exc)[:200]}
    return {"results": res}


def a2_negotiate(state: WState):
    res = dict(state.get("results", {}))
    for pid in state["project_ids"]:
        if "error" in res.get(str(pid), {}):
            continue
        try:
            with session_scope() as db:
                p = db.get(Project, pid)
                if p.stage == "monitoring":  # negotiation only while we are still collecting offers
                    with workflow.project_lock(pid):
                        res[str(pid)] = {**res.get(str(pid), {}), **negotiation.prepare_negotiations(db, p)}
        except Exception as exc:
            log.exception("negotiate failed for project %s", pid)
            res[str(pid)] = {**res.get(str(pid), {}), "error": str(exc)[:200]}
    return {"results": res}


def finalize(worker: str):
    def _fin(state: WState):
        with session_scope() as db:
            run = db.get(WorkerRun, state["run_id"])
            errs = [k for k, v in state.get("results", {}).items() if "error" in v]
            run.status = "error" if errs else "ok"
            run.summary = {"projects": state.get("project_ids", []), "results": state.get("results", {})}
            run.finished_at = datetime.now(timezone.utc)
            audit.log(db, f"worker:{worker}", "worker_run", None, "worker_run", run.id, status=run.status,
                      projects=len(state.get("project_ids", [])))
        return {}
    return _fin


def _build(worker: str, steps: list[tuple[str, callable]]):
    g = StateGraph(WState)
    prev = START
    for name, fn in steps + [("finalize", finalize(worker))]:
        g.add_node(name, fn)
        g.add_edge(prev, name)
        prev = name
    g.add_edge(prev, END)
    return g.compile(checkpointer=get_checkpointer())


_graphs: dict = {}


def run_worker(worker: str) -> dict:
    if worker not in _graphs:
        _graphs[worker] = _build(
            worker,
            {"response_collection": [("select_threads", a1_select), ("fetch", a1_fetch), ("extract", a1_extract)],
             "evaluation_negotiation": [("select_projects", a2_select), ("compare", a2_compare), ("negotiate", a2_negotiate)]}[worker])
    with session_scope() as db:
        run = WorkerRun(worker=worker)
        db.add(run)
        db.flush()
        run_id = run.id
    cfg = {"configurable": {"thread_id": f"worker-{worker}-{run_id}-{uuid.uuid4().hex[:6]}"}}
    try:
        out = _graphs[worker].invoke({"run_id": run_id}, cfg)
        return {"run_id": run_id, "results": out.get("results", {})}
    except Exception as exc:
        log.exception("worker %s crashed", worker)
        with session_scope() as db:
            run = db.get(WorkerRun, run_id)
            run.status, run.summary, run.finished_at = "error", {"error": str(exc)[:500]}, datetime.now(timezone.utc)
        return {"run_id": run_id, "error": str(exc)}
