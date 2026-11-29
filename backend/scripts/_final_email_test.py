"""Final end-to-end test over REAL email (AgentMail + Maton Gmail). Prints every step as it happens."""
import sys; sys.path.insert(0, ".")
import base64, re, textwrap, time, httpx
from email.message import EmailMessage
from pathlib import Path
from app.config import get_settings
from app.integrations import agentmail
s = get_settings()
API = "http://localhost:8000/api"
H = {"Authorization": f"Bearer {s.api_token}"} if s.api_token else {}
T0 = time.time()
def log(*a): print(f"[{int(time.time()-T0):>4}s]", *a, flush=True)
def send(subject, body, attach=None):
    m = EmailMessage(); m["From"] = "Sawera Khadium <sawerakhadium557@gmail.com>"; m["To"] = "procure-ai@agentmail.to"; m["Subject"] = subject; m.set_content(body)
    if attach: m.add_attachment(Path(attach).read_bytes(), maintype="text", subtype="plain", filename="TRD_Custody_Transfer_Gas_Metering_Skid.txt")
    r = httpx.post(f"{s.maton_gateway_url.rstrip('/')}/google-mail/gmail/v1/users/me/messages/send",
                   headers={"Authorization": f"Bearer {s.maton_api_key}", "Maton-Connection": "0ba68eb7-d9d0-4fc3-949e-875a10530b76"},
                   json={"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}, timeout=60)
    log("SENT", r.status_code, "|", subject, "|", body.replace("\n", " / ")[:150])
for _ in range(40):
    try:
        if httpx.get("http://localhost:8000/", timeout=3).status_code == 200: break
    except Exception: time.sleep(3)
for p in httpx.get(f"{API}/projects", headers=H, timeout=30).json():
    if p["name"].startswith("Custody transfer"): log("cleanup: deleting old test project", p["id"], httpx.delete(f"{API}/projects/{p['id']}", headers=H, timeout=60).status_code)
known = {m["message_id"] for m in agentmail.list_messages(100)}
send("New project: Custody transfer gas metering skid",
     "Hi,\n\nPlease start a new purchase from the attached technical requirements (custody transfer gas metering and analysis skid).\n"
     "Delivery is needed by 30 June 2027. The budget is not confirmed yet.\n\nRegards,\nSawera Khadium\nGMT.energy", "../Test-Documents/team-requests/02_Gas_Metering_Skid.md")
pid = None; flags = set(); outreach_ap = None
def ai_emails():
    out = []
    for m in sorted(agentmail.list_messages(100), key=lambda x: x["timestamp"]):
        if m["message_id"] not in known and "sent" in m["labels"]:
            known.add(m["message_id"]); full = agentmail.get_message(m["message_id"])
            out.append((m, (full.get("text") or "").split("\n\n--\nSent via")[0], [a.get("filename") for a in (full.get("attachments") or [])]))
    return out
while time.time() - T0 < 3000:
    for m, txt, atts in ai_emails():
        subj = m["subject"]; log("AI EMAIL |", subj, "| attachments:", atts); print("   " + txt[:1800].replace("\n", "\n   "), flush=True)
        mm = re.search(r"GMT-P(\d+)", txt + subj)
        if mm and not pid: pid = int(mm.group(1)); log("project id from the AI:", f"GMT-P{pid}")
        if "Confirm non-negotiables" in subj and "reqs_replied" not in flags:
            flags.add("reqs_replied"); ap = re.search(r"`approve (\d+)`", txt).group(1)
            send(f"Re: {subj}" if not subj.lower().startswith("re:") else subj, f"approve {ap}\nnda no\nshare specs, timeline")
        if "How should I find vendors" in txt and "src" not in flags:
            flags.add("src"); send(f"Re: {subj}" if not subj.lower().startswith("re:") else subj, "discover vendors")
        if "Before I can email suppliers" in subj and "blk" not in flags:
            flags.add("blk")
            send(f"Re: {subj}", "budget confirmed\ncompeting quotes no")
            r = httpx.post(f"{API}/projects/{pid}/outreach/connect-gmail", headers=H, json={"address": "sawerakhadium557@gmail.com"}, timeout=60); log("connect-gmail (simulated, no key):", r.status_code)
            r = httpx.put(f"{API}/projects/{pid}/legal-act", headers={**H, "X-Legal-Token": s.legal_token}, json={"status": "not_applicable", "by": "Test (GMT legal)", "notes": "end-to-end test only"}, timeout=60); log("legal-act (test):", r.status_code)
        if "email(s) ready" in txt and "outreach" not in flags:
            flags.add("outreach"); outreach_ap = re.search(r"`approve (\d+)`", txt).group(1)
            send("question", f"What is the status of GMT-P{pid}?")           # project ID mentioned in the TEXT only
            send("report please", f"Please send me the excel report for GMT-P{pid}")  # ID in the text, no subject tag
        if "outreach" in flags and any((x or "").endswith(".xlsx") for x in atts):
            flags.add("reports_got")
    if "reports_got" in flags and time.time() - T0 > 60:
        time.sleep(30)  # let the status answer arrive too
        for m, txt, atts in ai_emails():
            log("AI EMAIL |", m["subject"], "| attachments:", atts)
            print(textwrap.indent(txt[:1500], "   "), flush=True)
        break
    time.sleep(15)
log("finished; flags:", sorted(flags), "| project:", pid, "| outreach approval:", outreach_ap)
