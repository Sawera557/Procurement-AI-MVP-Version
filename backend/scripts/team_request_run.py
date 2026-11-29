"""Run one team requirement document through the whole system (live LLM + live web discovery, throwaway SQLite database + local storage,
nothing is emailed) and dump what the system produced as JSON for a procurement-manager style review.
Run: .venv\\Scripts\\python scripts\\team_request_run.py <1-4>"""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

N = int(sys.argv[1])
ROOT = Path(__file__).resolve().parents[2]
DOCS = {1: ("01_Substation_Transformers_Switchgear.md", "Highland Biomethane Hub 33/11 kV transformers and switchgear", "uk"),
        2: ("02_Gas_Metering_Skid.md", "Custody transfer gas metering skid", "europe"),
        3: ("03_OM_Services_CHP.md", "Biogas CHP engine operation and maintenance services", "uk"),
        4: ("04_Messy_Email_Gas_Dryer.md", "Biogas dryer chiller for digester", "uk")}
# facts every careful reader must find: all tokens of one entry must appear together in ONE extracted requirement
EXPECT = {
    1: [["25", "mva"], ["31.5"], ["33", "11", "kv"], ["10", "impedance"], ["170", "kv"], ["75", "kv"], ["14", "kw"], ["120", "kw"], ["68", "db"],
        ["-25", "35"], ["600", "m"], ["1250", "a"], ["25", "ka"], ["iec 60076"], ["62271-200"], ["62271-100"], ["61850"], ["iso 9001"], ["iso 14001"],
        ["ce"], ["40", "weeks"], ["36", "months"], ["10", "days", "commission"], ["2400000"], ["16", "steps"], ["dyn11"]],
    2: [["dn150"], ["200", "4000"], ["0.5", "uncertainty"], ["r137"], ["mid"], ["5", "mol"], ["20", "mg", "h2s"], ["2", "vol", "oxygen"],
        ["70", "bar"], ["66", "bar"], ["-20", "60"], ["316l"], ["ip66"], ["zone 1"], ["atex"], ["iecex"], ["iia"], ["t3"], ["modbus"], ["62443"],
        ["30 june 2027"], ["24", "months"], ["three", "5 years"], ["90", "days"]],
    3: [["1.2", "mwe"], ["94"], ["4 hours"], ["40", "efficiency"], ["250", "nox"], ["12", "outage"], ["iso 9001"], ["iso 14001"], ["iso 45001"],
        ["five"], ["5 years"], ["2 years"], ["3", "cpi"], ["5000000"], ["1", "service credit"], ["45", "days"], ["90 days", "termination"],
        ["8 weeks"], ["500", "hours"], ["31 march 2027"]],
    4: [["500", "m3/h"], ["600"], ["35"], ["dew point", "5"], ["stainless"], ["atex"], ["zone 2"], ["80k"], ["uk"], ["warranty"]],
}
LEAK_TERMS = {1: ["2,400,000", "2.4m", "2400000", "internal", "do not disclose", "liquidated damages", "30 % on order"], 2: [],
              3: [], 4: ["80k", "80,000", "budget"]}
# a number that the source never states = invented
tmp = tempfile.mkdtemp(prefix=f"team{N}-")
os.environ.update({"PROCURE_DATABASE_URL": f"sqlite:///{tmp}/a.db", "CHECKPOINT_SQLITE_PATH": f"{tmp}/c.sqlite", "UPLOAD_DIR": f"{tmp}/up",
                   "STORAGE_BACKEND": "local", "SUPABASE_DB_HOST": "", "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "", "ENABLE_SCHEDULER": "false",
                   "SEND_DELAY_MIN": "0", "SEND_DELAY_MAX": "0", "DEV_MODE": "true", "API_TOKEN": "", "AGENTMAIL_API": "", "AGENTMAIL_API_KEY": "",
                   "MATON_API_KEY": "", "LEGAL_TOKEN": "legal-secret", "MANAGER_EMAILS": "boss@gmt.test", "REQUIRE_LEGAL_ACT_CONFIRMATION": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services import req_verify, workflow  # noqa: E402

workflow.SYNC = True
fname, pname, region = DOCS[N]
src = (ROOT / "Test-Documents" / "team-requests" / fname).read_bytes()
src_text = src.decode("utf-8")
src_tokens = req_verify.tokens(src_text)
t0, out = time.time(), {"doc": fname, "region": region}
with TestClient(app) as c:
    pid = c.post("/api/projects", json={"name": pname, "manager_email": "boss@gmt.test"}).json()["id"]
    c.post(f"/api/projects/{pid}/documents", files={"file": (fname.replace(".md", ".txt"), src)}, data={"kind": "technical"})
    reqs = c.get(f"/api/projects/{pid}/requirements").json()
    out["t_extract"] = round(time.time() - t0)
    out["requirements"] = [{k: r.get(k) for k in ("category", "label", "value", "unit", "operator", "priority", "mandatory", "text", "issues", "normalized")}
                           for r in reqs]
    flat = [" ".join([str(r["text"]), str(r.get("value") or ""), str(r.get("label") or "")]).lower().replace(",", "") for r in reqs]
    found, missed = [], []
    for e in EXPECT[N]:
        (found if any(all(tok in item for tok in e) for item in flat) else missed).append(e)
    out["expected_found"], out["expected_missed"] = len(found), missed
    # invented numbers: a value the source does not contain
    bad = []
    for r in reqs:
        v = str(r.get("value") or "").replace(",", "")
        for num in re.findall(r"-?\d+(?:\.\d+)?", v):
            if num not in src_tokens and num.lstrip("-") not in src_tokens and (r["normalized"] or {}).get("kind") not in ("duration", "date"):
                bad.append([r["label"], r["value"]])
    out["values_not_in_source"] = bad
    d = c.get(f"/api/projects/{pid}").json()
    out["open_questions"] = d.get("open_questions")
    c.post(f"/api/projects/{pid}/requirements/confirm", json={"requirements": [{"id": q["id"], "non_negotiable": q["mandatory"]} for q in reqs],
                                                              "nda_required": False, "shareable": {"technical_specs": True, "quantities": True, "timeline": True}})
    disc = c.post(f"/api/projects/{pid}/vendors/discover?region={region}")
    out["t_discover"] = round(time.time() - t0)
    out["discover"] = disc.json() if disc.status_code == 200 else {"error": disc.text[:300]}
    c.post(f"/api/projects/{pid}/outreach/connect-gmail", json={"address": "boss@gmt.test"})
    c.put(f"/api/projects/{pid}/legal-act", headers={"X-Legal-Token": "legal-secret"}, json={"status": "not_applicable", "by": "Counsel", "notes": "test"})
    c.patch(f"/api/projects/{pid}/settings", json={"competing_quotes_configured": True, "competing_quotes_allowed": False, "budget_confirmed": True,
                                                    "signature": "Regards,\nGMT Energy Procurement"})
    c.post(f"/api/projects/{pid}/outreach/template/generate")
    for dd in c.get(f"/api/projects/{pid}/documents").json():
        c.patch(f"/api/documents/{dd['id']}", json={"approved_for_sharing": True})
    emails = c.get(f"/api/projects/{pid}/emails").json()
    leaks = [t for t in LEAK_TERMS[N] if any(t.lower() in (e["body"] or "").lower() for e in emails)]
    out["rfq_drafts"] = len(emails)
    out["rfq_leaks"] = leaks
    out["rfq_sample"] = emails[0]["body"] if emails else ""
    c.post(f"/api/projects/{pid}/vendors/research-reputation")
    vs = c.get(f"/api/projects/{pid}/vendors").json()
    out["vendors"] = [{"name": v["name"], "status": v["status"], "rank": v["rank"], "score": v["total_score"], "source": v.get("source"),
                       "country": v.get("country"), "type": v.get("company_type"), "website": v.get("website"), "email": v.get("email"),
                       "qual": (v.get("qualification") or {}).get("status"), "why": "; ".join((v.get("qualification") or {}).get("reasons", []))[:160],
                       "shortlist": (v.get("profile") or {}).get("shortlist"), "scores": v.get("scores")} for v in vs]
    x = c.get(f"/api/projects/{pid}/export.xlsx")
    outdir = ROOT / "Test-Documents" / "team-requests" / "results"
    outdir.mkdir(exist_ok=True)
    (outdir / f"Vendor_Ranking_{fname[:2]}.xlsx").write_bytes(x.content)
    out["xlsx_bytes"] = len(x.content)
    out["t_total"] = round(time.time() - t0)
(ROOT / "Test-Documents" / "team-requests" / "results" / f"result_{N}.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
print("done", N, out["t_total"], "s")
