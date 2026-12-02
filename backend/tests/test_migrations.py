"""Alembic migrations: a fresh database is built from them, old databases are stamped, and the models never drift from the migrations."""
import tempfile
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app import migrate
from app.db import Base


def _url():
    return f"sqlite:///{Path(tempfile.mkdtemp(prefix='procure-mig-')) / 'm.db'}"


def test_fresh_database_is_built_by_migrations_and_matches_the_models():
    url = _url()
    assert migrate.upgrade(url) == "upgraded"
    eng = create_engine(url)
    tables = set(inspect(eng).get_table_names())
    assert {"projects", "vendors", "approved_suppliers", "alembic_version"} <= tables
    assert set(Base.metadata.tables) <= tables
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True, "render_as_batch": True}), Base.metadata)
    assert diff == [], f"models changed without a migration; run: python -m app.migrate new \"describe the change\"\n{diff}"


def test_running_twice_is_a_no_op():
    url = _url()
    migrate.upgrade(url)
    assert migrate.upgrade(url) == "upgraded"


def test_database_created_before_migrations_is_stamped_not_rebuilt():
    url = _url()
    eng = create_engine(url)
    Base.metadata.create_all(eng)
    with eng.begin() as conn:  # an older database: a column added later is missing, and it has data we must keep
        conn.execute(Base.metadata.tables["projects"].insert().values(name="Old"))  # python-side defaults fill the rest
        conn.execute(text("ALTER TABLE projects DROP COLUMN package"))
    assert migrate.upgrade(url) == "stamped"
    insp = inspect(create_engine(url))
    assert insp.has_table("alembic_version")
    assert "package" in {c["name"] for c in insp.get_columns("projects")}  # the old-style column fix ran first
    with create_engine(url).connect() as conn:
        assert conn.execute(text("SELECT name FROM projects")).scalar() == "Old"


def test_adding_missing_columns_inside_a_given_connection_is_idempotent():
    """The schema set-up that serverless cold starts share: it runs inside one transaction and tolerates a column that is already there."""
    from sqlalchemy import create_engine, inspect, text
    from app import db
    url = _url()
    eng = create_engine(url)
    Base.metadata.create_all(eng)
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE projects DROP COLUMN rfq_deadline"))
    old, db.engine = db.engine, eng
    try:
        with eng.begin() as conn:
            db._add_missing_columns(conn)
            db._add_missing_columns(conn)   # a second instance arriving after the first: nothing to do, nothing fails
        db._add_missing_columns()           # and the stand-alone form
    finally:
        db.engine = old
    assert "rfq_deadline" in {c["name"] for c in inspect(create_engine(url)).get_columns("projects")}
    assert db.SCHEMA_LOCK_KEY > 0
