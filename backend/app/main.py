import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pathlib import Path

from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import security
from .api import public, router
from .config import get_settings
from .filetypes import UnsupportedFile
from .db import init_db
from .services import workflow
from .workers import scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    security.log_findings()
    from .graph import orchestrator
    orchestrator.graph()  # compile + create checkpoint tables
    workflow.submit(orchestrator.recover_all)  # workflow recovery after restart
    scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="GMT Procurement AI Employee", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"], allow_credentials=True)


@app.exception_handler(UnsupportedFile)
async def _unsupported_file(_: Request, exc: UnsupportedFile):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.middleware("http")
async def _fresh_dashboard(request: Request, call_next):
    """The dashboard files are re-checked on every load, so a new deployment is never hidden behind a stale cached copy."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


app.include_router(public)
app.include_router(router)

# HTML dashboard, served by FastAPI itself (same origin as /api). Mounted last so API routes win.
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "static", html=True), name="dashboard")
