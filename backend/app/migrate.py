"""Database migrations (Alembic), run from code so no alembic.ini or extra files have to ship with the container.

    python -m app.migrate            upgrade the configured database to the latest schema
    python -m app.migrate new "msg"  write a new migration from the model changes (review it before committing)

A database created before migrations existed (tables but no alembic_version) is first brought up to the current models with the
old add-missing-columns step, then stamped as being at the latest revision, so nothing is lost or re-created."""
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

HERE = Path(__file__).resolve().parent


def config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(HERE / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(url: str | None = None) -> str:
    """Bring the database at `url` (default: the app database) to the latest schema. Returns 'stamped' or 'upgraded'."""
    from .db import Base, _add_missing_columns, engine as app_engine

    eng = create_engine(url) if url else app_engine
    insp = inspect(eng)
    legacy = insp.has_table("projects") and not insp.has_table("alembic_version")
    cfg = config(str(eng.url.render_as_string(hide_password=False)))
    if legacy:
        if eng is app_engine:
            _add_missing_columns()  # old databases may lack newer columns; add them, then declare the schema current
        else:
            _add_missing_columns_for(eng)
        command.stamp(cfg, "head")
        return "stamped"
    with eng.begin() as conn:
        if conn.dialect.name == "postgresql":  # several instances may start at once: the first migrates, the others wait and find it done
            from sqlalchemy import text
            from .db import SCHEMA_LOCK_KEY
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SCHEMA_LOCK_KEY})
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    return "upgraded"


def _add_missing_columns_for(eng) -> None:
    from . import db
    old, db.engine = db.engine, eng
    try:
        db._add_missing_columns()
    finally:
        db.engine = old


def new(message: str) -> None:
    from .db import engine

    command.revision(config(str(engine.url.render_as_string(hide_password=False))), message=message, autogenerate=True)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "new":
        new(sys.argv[2])
    else:
        print("database", upgrade())
