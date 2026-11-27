"""Apply hermes/db/migrations/0026_project_categories.sql to the live DB.

scripts/init_db.py cannot be used here because it aborts on an older pending
migration (0020_generated_files.sql), so we run this one file by hand.
"""
import io
import os
import sys

from hermes.db.connection import connect

# Windows console is cp1252 — print emoji as code points instead of crashing.
sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

SQL_PATH = os.path.join("hermes", "db", "migrations", "0026_project_categories.sql")

with io.open(SQL_PATH, "r", encoding="utf-8") as fh:
    sql = fh.read()

conn = connect()
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute(sql)
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'projects' ORDER BY ordinal_position;"
    )
    print("projects columns:", [r[0] for r in cur.fetchall()])
    cur.execute(
        "SELECT slug, name, emoji, position FROM project_categories ORDER BY position;"
    )
    for r in cur.fetchall():
        print("  category:", r)
    cur.execute(
        "SELECT p.name, c.slug FROM projects p "
        "LEFT JOIN project_categories c ON p.category_id = c.category_id ORDER BY p.name;"
    )
    for r in cur.fetchall():
        print("  project:", r)
conn.close()
print("migration 0026 applied")
