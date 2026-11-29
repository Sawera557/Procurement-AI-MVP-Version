"""Finish project P10 over real email: redraft the supplier emails, approve them (Gmail is SIMULATED, nothing reaches a supplier), simulate quotes,
then see the 'choose a vendor' email with the Excel attached. Prints every step."""
import sys; sys.path.insert(0, ".")
import base64, re, textwrap, time, httpx
from email.message import EmailMessage
from app.config import get_settings
from app.integrations import agentmail
s = get_settings(); API = "http://localhost:8000/api"
H = {"Authorization": f"Bearer {s.api_token}"} if s.api_token else {}
PID = int(sys.argv[1]); OLD_AP = sys.argv[2]; T0 = time.time()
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
send(f"Re: [GMT-P{PID}] Action needed: Approve outreach to 5 shortlisted vendors", f"reject {OLD_AP}")
flags = set()
while time.time() - T0 < 1400:
    for m, txt, atts in ai_emails():
        log("AI EMAIL |", m["subject"], "| attachments:", atts); print(textwrap.indent(txt[:2600], "   "), flush=True)
        mm = re.search(r"Reply `approve (\d+)` to send", txt)
        if mm and "approved" not in flags and mm.group(1) != OLD_AP:
            flags.add("approved"); send(f"Re: {m['subject']}", f"approve {mm.group(1)}")
        if any((x or "").endswith(".xlsx") for x in atts) and "Choose" in m["subject"]:
            flags.add("selection_xlsx")
    if "selection_xlsx" in flags: break
    time.sleep(15)
log("finished; flags:", sorted(flags))
