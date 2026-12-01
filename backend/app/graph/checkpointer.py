"""LangGraph persistence: PostgreSQL in production, SQLite for local development/tests."""
import sqlite3
from pathlib import Path

from ..config import get_settings

_saver = None


def get_checkpointer():
    global _saver
    if _saver is not None:
        return _saver
    s = get_settings()
    if s.is_sqlite:
        from langgraph.checkpoint.sqlite import SqliteSaver

        Path(s.checkpoint_sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        _saver = SqliteSaver(sqlite3.connect(s.checkpoint_sqlite_path, check_same_thread=False))
    else:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        url = s.database_url.replace("postgresql+psycopg://", "postgresql://")
        pool = ConnectionPool(url, min_size=1, max_size=3, kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
                              open=True)
        _saver = PostgresSaver(pool)
        _saver.setup()
    return _saver
