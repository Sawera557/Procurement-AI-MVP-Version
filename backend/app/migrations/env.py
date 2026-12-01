"""Alembic environment. The URL (or an open connection) is passed in by app.migrate, so this works for the real database and for tests."""
from alembic import context
from sqlalchemy import create_engine, pool

from app import models  # noqa: F401  (registers every table on Base.metadata)
from app.db import Base

config = context.config
target_metadata = Base.metadata


def _opts(url: str) -> dict:
    return {"target_metadata": target_metadata, "render_as_batch": url.startswith("sqlite"), "compare_type": True}


def run_migrations_online() -> None:
    conn = config.attributes.get("connection")
    if conn is not None:
        context.configure(connection=conn, **_opts(str(conn.engine.url)))
        with context.begin_transaction():
            context.run_migrations()
        return
    url = config.get_main_option("sqlalchemy.url")
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, **_opts(url))
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
