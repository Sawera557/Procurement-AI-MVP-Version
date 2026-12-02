from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

_s = get_settings()
if _s.is_sqlite and ":memory:" not in _s.database_url:
    from pathlib import Path
    Path(_s.database_url.split("///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
import os

if _s.is_sqlite:
    _kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}}
elif os.environ.get("VERCEL"):
    # Serverless: every warm instance would otherwise hold its own pool, and a few instances exhaust a Postgres pooler (Supabase session
    # mode allows ~15 clients in total: "EMAXCONNSESSION"). No pooling here: a connection lives only as long as one request needs it.
    from sqlalchemy.pool import NullPool
    _kwargs = {"poolclass": NullPool, "connect_args": {"prepare_threshold": None}}
else:
    _kwargs = {"pool_pre_ping": True, "pool_size": 2, "max_overflow": 2, "pool_recycle": 300, "connect_args": {"prepare_threshold": None}}  # small pool: hosted Postgres poolers allow only ~15 clients in total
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

    if _s.run_migrations:  # production: versioned, reviewable schema changes (python -m app.migrate new "msg" writes one)
        from .migrate import upgrade
        upgrade()
        return
    if _s.is_sqlite:
        Base.metadata.create_all(engine)
        _add_missing_columns()
        return
    # PostgreSQL: on serverless hosts several instances cold-start at once and used to race each other
    # ("column ... already exists", startup failed). One transaction holds an advisory lock while the schema is set up,
    # so the others wait, then find everything in place.
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SCHEMA_LOCK_KEY})
        Base.metadata.create_all(conn)
        _add_missing_columns(conn)


SCHEMA_LOCK_KEY = 716162001  # any constant shared by every instance of this app


def _add_missing_columns(conn=None) -> None:
    """Tiny forward-only migration: create_all never alters existing tables, so add columns new to the models.
    Pass `conn` to run inside a transaction that already holds the schema lock."""
    import json
    from contextlib import nullcontext

    from sqlalchemy import inspect, text

    with (nullcontext(conn) if conn is not None else engine.begin()) as c:
        insp = inspect(c)
        pg = c.dialect.name == "postgresql"
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {col["name"] for col in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = col.type.compile(dialect=c.dialect)
                c.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN {"IF NOT EXISTS " if pg else ""}"{col.name}" {ddl}'))
                d = col.default.arg if col.default is not None else None
                d = d({}) if callable(d) else d  # SQLAlchemy wraps zero-arg callables as f(ctx)
                if d is not None:
                    d = json.dumps(d) if isinstance(d, (dict, list)) else d
                    c.execute(text(f'UPDATE "{table.name}" SET "{col.name}" = :v'), {"v": d})
