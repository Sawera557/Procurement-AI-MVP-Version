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
