"""Continue project P9 over real email from the 'Before I can email suppliers' stage to the report. Prints every step."""
import sys; sys.path.insert(0, ".")
import base64, re, textwrap, time, httpx
from email.message import EmailMessage
from app.config import get_settings
from app.integrations import agentmail
s = get_settings(); API = "http://localhost:8000/api"
H = {"Authorization": f"Bearer {s.api_token}"} if s.api_token else {}
PID = int(sys.argv[1]); T0 = time.time()
def log(*a): print(f"[{int(time.time()-T0):>4}s]", *a, flush=True)
def send(subject, body):
    m = EmailMessage(); m["From"] = "Sawera Khadium <sawerakhadium557@gmail.com>"; m["To"] = "procure-ai@agentmail.to"; m["Subject"] = subject; m.set_content(body)
    r = httpx.post(f"{s.maton_gateway_url.rstrip('/')}/google-mail/gmail/v1/users/me/messages/send",
                   headers={"Authorization": f"Bearer {s.maton_api_key}", "Maton-Connection": "0ba68eb7-d9d0-4fc3-949e-875a10530b76"},
                   json={"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}, timeout=60)
    log("SENT", r.status_code, "|", subject, "|", body.replace("\n", " / ")[:140])
for _ in range(40):
    try:
        if httpx.get("http://localhost:8000/", timeout=3).status_code == 200: break
    except Exception: time.sleep(3)
known = {m["message_id"] for m in agentmail.list_messages(100)}
def ai_emails():
    out = []
    for m in sorted(agentmail.list_messages(100), key=lambda x: x["timestamp"]):
        if m["message_id"] not in known and "sent" in m["labels"]:
            known.add(m["message_id"]); full = agentmail.get_message(m["message_id"])
            out.append((m, (full.get("text") or "").split("\n\n--\nSent via")[0], [a.get("filename") for a in (full.get("attachments") or [])]))
    return out
flags = set()
if len(sys.argv) > 2 and sys.argv[2] == "nudge":  # blockers already answered: just tell the AI to carry on
    flags.add("blk"); send(f"Re: [GMT-P{PID}] Before I can email suppliers", "next")
while time.time() - T0 < 1500:
    for m, txt, atts in ai_emails():
        log("AI EMAIL |", m["subject"], "| attachments:", atts); print(textwrap.indent(txt[:2200], "   "), flush=True)
        if "Before I can email suppliers" in m["subject"] and "blk" not in flags:
            flags.add("blk")
            send(f"Re: {m['subject']}", "budget confirmed\ncompeting quotes no")
            # the two blockers that cannot be answered by email: the Gmail connection (here SIMULATED, no key, so nothing can reach a supplier)
            # and the legal Procurement Act sign-off (recorded by legal with the legal token)
            r = httpx.post(f"{API}/projects/{PID}/outreach/connect-gmail", headers=H, json={"address": "sawerakhadium557@gmail.com"}, timeout=60); log("connect-gmail (simulated, no key):", r.status_code)
            r = httpx.put(f"{API}/projects/{PID}/legal-act", headers={**H, "X-Legal-Token": s.legal_token}, json={"status": "not_applicable", "by": "Test (GMT legal)", "notes": "end-to-end test only"}, timeout=60); log("legal-act (test):", r.status_code)
        if "email(s) ready" in txt and "out" not in flags:
            flags.add("out")
            send("question", f"What is the status of GMT-P{PID}?")
            send("report please", f"Please send me the excel report for GMT-P{PID}")
        if any((x or "").endswith(".xlsx") for x in atts):
            flags.add("xlsx")
    if "xlsx" in flags:
        time.sleep(40)
        for m, txt, atts in ai_emails():
            log("AI EMAIL |", m["subject"], "| attachments:", atts); print(textwrap.indent(txt[:1800], "   "), flush=True)
        break
    time.sleep(15)
log("finished; flags:", sorted(flags))
