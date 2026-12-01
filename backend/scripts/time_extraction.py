"""Time how long reading a specification takes, step by step, with the real AI keys.

    python scripts/time_extraction.py "path/to/spec.pdf"

Uses a throwaway database and local storage, so nothing touches real data. Prints seconds per AI call and the total."""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
tmp = tempfile.mkdtemp(prefix="procure-time-")
os.environ.update({"PROCURE_DATABASE_URL": f"sqlite:///{tmp}/t.db", "CHECKPOINT_SQLITE_PATH": f"{tmp}/c.sqlite", "UPLOAD_DIR": f"{tmp}/up",
                   "STORAGE_BACKEND": "local", "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "", "SUPABASE_DB_HOST": "", "ENABLE_SCHEDULER": "false"})

from app import llm  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Project  # noqa: E402
from app.services import documents, requirements  # noqa: E402

path = Path(sys.argv[1])
init_db()
with session_scope() as db:
    p = Project(name="timing run")
    db.add(p)
    db.flush()
    documents.store_document(db, p, path.name, path.read_bytes(), kind="technical")
    pid = p.id
def _timed(mod, name):
    fn = getattr(mod, name)

    def wrapper(*a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            print(f"  [{time.perf_counter() - t0:6.1f}s elapsed] {name} took {time.perf_counter() - t:.1f}s", flush=True)
    setattr(mod, name, wrapper)


from app.services import req_verify  # noqa: E402

t0 = time.perf_counter()
for m, n in ((requirements, "llm_extract"), (requirements, "nuextract"), (req_verify, "llm_review"), (req_verify, "ground"), (req_verify, "uncovered_lines")):
    _timed(m, n)
with session_scope() as db:
    reqs = requirements.extract_requirements(db, db.get(Project, pid))
    print(f"\n{len(reqs)} requirements in {time.perf_counter() - t0:.1f}s")
    import re
    from collections import Counter
    print("  by category:", dict(Counter(r.category for r in reqs)))
    toks = [set(re.findall(r"[a-z0-9]+", r.text.lower())) for r in reqs]
    near = sum(1 for i in range(len(toks)) for j in range(i) if toks[i] and toks[j] and len(toks[i] & toks[j]) / len(toks[i] | toks[j]) > 0.8)
    print(f"  near-duplicate pairs (>80% same words): {near}")
    for r in reqs[:0]:
        print(r.text)
for provider, s in sorted(llm.usage_summary()["providers"].items()):
    print(f"  {provider:55s} calls={s['calls']} failed={s['failed']} avg={s['avg_seconds']}s")
