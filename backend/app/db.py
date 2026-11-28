from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

_s = get_settings()
if _s.is_sqlite and ":memory:" not in _s.database_url:
    from pathlib import Path
    Path(_s.database_url.split("///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
_kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}} if _s.is_sqlite else {"pool_pre_ping": True}
engine = create_engine(_s.database_url, **_kwargs)
if _s.is_sqlite:  # WAL lets readers and the one writer coexist; avoids "database is locked" with background workers
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    from . import models  # noqa: F401

    Base.metadata.create_all(engine)
