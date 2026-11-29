import sys; sys.path.insert(0, ".")
import base64, re, time, httpx
from email.message import EmailMessage
from app.config import get_settings
from app.integrations import agentmail
s = get_settings()
def send(subject, body):
    m = EmailMessage(); m["From"] = "Sawera Khadium <sawerakhadium557@gmail.com>"; m["To"] = "procure-ai@agentmail.to"; m["Subject"] = subject; m.set_content(body)
    r = httpx.post(f"{s.maton_gateway_url.rstrip('/')}/google-mail/gmail/v1/users/me/messages/send",
                   headers={"Authorization": f"Bearer {s.maton_api_key}", "Maton-Connection": "0ba68eb7-d9d0-4fc3-949e-875a10530b76"},
                   json={"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}, timeout=60)
    print("SENT", r.status_code, "|", subject, "|", body.replace("\n", " / "), flush=True)
for _ in range(30):
    try:
        if httpx.get("http://localhost:8000/", timeout=3).status_code == 200: break
    except Exception: time.sleep(3)
known = {m["message_id"] for m in agentmail.list_messages(100)}
send("Re: [GMT-P8] Action needed: Confirm non-negotiables, NDA and information sharing", "approve 33\nnda no\nshare specs, timeline")
t0 = time.time(); replied_source = False; seen_subjects = []; txt = ""
while time.time() - t0 < 1500:
    for m in sorted(agentmail.list_messages(100), key=lambda x: x["timestamp"]):
        if m["message_id"] in known or "sent" not in m["labels"]: continue
        known.add(m["message_id"]); full = agentmail.get_message(m["message_id"]); txt = (full.get("text") or "").split("\n\n--\nSent via")[0]
        print("AI EMAIL", m["timestamp"], "|", m["subject"], "| attachments:", [a.get("filename") for a in (full.get("attachments") or [])], "\n", txt[:2500], "\n" + "=" * 60, flush=True)
        seen_subjects.append(m["subject"])
        if "How should I find vendors" in txt and not replied_source:
            replied_source = True; send(f"Re: {m['subject']}" if not m["subject"].lower().startswith("re:") else m["subject"], "discover vendors")
    if "email(s) ready" in txt:
        break
    time.sleep(15)
print("driver finished; subjects seen:", seen_subjects)
