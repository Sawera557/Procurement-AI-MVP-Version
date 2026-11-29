"""P10: simulate two vendor replies (Gmail is simulated, so no real supplier answered), run the workers and watch the 'choose a vendor' email."""
import sys; sys.path.insert(0, ".")
import textwrap, time, uuid, httpx
from sqlalchemy import select
from app.config import get_settings
from app.db import SessionLocal
from app.integrations import agentmail
from app.models import EmailMessage, OutreachEmail, Project, Vendor
from app.services import vendor_quality
s = get_settings(); API = "http://localhost:8000/api"; H = {"Authorization": f"Bearer {s.api_token}"} if s.api_token else {}
PID = int(sys.argv[1]); T0 = time.time()
def log(*a): print(f"[{int(time.time()-T0):>4}s]", *a, flush=True)
known = {m["message_id"] for m in agentmail.list_messages(100)}
with SessionLocal() as db:
    p = db.get(Project, PID); log("stage:", p.stage, "|", p.status)
    vendor_quality.qualify_all(db, p, force=True); db.commit()
    for v in db.scalars(select(Vendor).where(Vendor.project_id == PID, Vendor.status != "candidate")): log("vendor", v.name, v.status, (v.qualification or {}).get("status"))
    sent = list(db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == PID, OutreachEmail.status == "sent")))
    log("outreach emails marked sent (simulated):", [(db.get(Vendor, e.vendor_id).name, e.simulated) for e in sent])
    quotes = [("Total price EUR 412,000 for the complete skid. Delivery 22 weeks from order. Warranty 24 months. ISO 9001, ATEX, IECEx, MID, OIML R137 class 0.5. Prices firm for 90 days.", ),
              ("Our offer: GBP 365,000 total. Lead time 30 weeks. Warranty 12 months. ISO 9001 only.", )]
    for e, (body,) in zip(sent, quotes):
        db.add(EmailMessage(project_id=PID, vendor_id=e.vendor_id, thread_id=e.thread_id, message_id=f"sim-in-{uuid.uuid4().hex[:10]}", direction="in",
                            sender=e.to_email, subject="Re: Request for Quotation (SIMULATED TEST REPLY)", body=body))
        log("simulated reply from", db.get(Vendor, e.vendor_id).name)
    db.commit()
for path in ("workers/response_collection/run", "workers/evaluation_negotiation/run", "prepare-selection"):
    r = httpx.post(f"{API}/projects/{PID}/{path}", headers=H, timeout=600); log(path, r.status_code, r.text[:120])
while time.time() - T0 < 900:
    for m in sorted(agentmail.list_messages(100), key=lambda x: x["timestamp"]):
        if m["message_id"] not in known and "sent" in m["labels"]:
            known.add(m["message_id"]); full = agentmail.get_message(m["message_id"])
            atts = [a.get("filename") for a in (full.get("attachments") or [])]
            log("AI EMAIL |", m["subject"], "| attachments:", atts); print(textwrap.indent((full.get("text") or "").split("\n\n--\nSent via")[0][:2200], "   "), flush=True)
            if any((x or "").endswith(".xlsx") for x in atts) and "Choose" in m["subject"]: raise SystemExit
    time.sleep(15)
log("finished without a selection email")
