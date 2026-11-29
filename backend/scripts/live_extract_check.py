"""Live check: runs the biomethane spec through extraction WITH your real LLM keys from .env (the spec text is sent to those providers).
Run: .venv\Scripts\python scripts\live_extract_check.py"""
import os, sys, tempfile, json
t = tempfile.mkdtemp()
os.environ.update({"PROCURE_DATABASE_URL": f"sqlite:///{t}/a.db", "CHECKPOINT_SQLITE_PATH": f"{t}/c.sqlite", "UPLOAD_DIR": f"{t}/up",
                   "STORAGE_BACKEND": "local", "ENABLE_SCHEDULER": "false", "DEV_MODE": "true", "AGENTMAIL_API": "", "AGENTMAIL_API_KEY": "",
                   "MATON_API_KEY": "", "COMPANY_INFO_API": "", "TAVILY_API_KEY": "", "API_TOKEN": "", "NUEXTRACT_API_KEY": ""})
sys.path.insert(0, ".")
from fastapi.testclient import TestClient
from app.main import app
from app.services import workflow
from app import llm
workflow.SYNC = True
print("providers:", llm.providers("strong"))
spec = open("../Test-Documents/GMT_Biomethane_Center_TRD.md", "rb").read()
with TestClient(app) as c:
    pid = c.post("/api/projects", json={"name": "Bio live", "manager_email": "boss@gmt.test"}).json()["id"]
    c.post(f"/api/projects/{pid}/documents", files={"file": ("trd.txt", spec)}, data={"kind": "technical"})
    reqs = c.get(f"/api/projects/{pid}/requirements").json()
    print(len(reqs), "requirements")
    from collections import Counter
    print(Counter((r["normalized"] or {}).get("verification", {}).get("status", "none") for r in reqs))
    for r in reqs:
        v = (r["normalized"] or {}).get("verification", {})
        print(f"{r['label'][:28]:<28}|{str(r['value'])[:10]:<10}|{r['unit']:<8}|{r['operator']:<3}|{r['priority']:<9}|{v.get('status','-'):<9}| {'; '.join(r['issues'])[:70]}")
    aud = [a for a in c.get(f"/api/projects/{pid}/audit").json() if a["action"] == "requirements_extracted"]
    print(json.dumps(aud[-1], default=str)[:600])
