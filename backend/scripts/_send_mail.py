import sys; sys.path.insert(0, ".")
import base64, sys, httpx
from email.message import EmailMessage
from pathlib import Path
from app.config import get_settings
s = get_settings()
subject, body = sys.argv[1], sys.argv[2].replace("\n", "\n")
attach = sys.argv[3] if len(sys.argv) > 3 else None
m = EmailMessage()
m["From"] = "Sawera Khadium <sawerakhadium557@gmail.com>"; m["To"] = "procure-ai@agentmail.to"; m["Subject"] = subject
m.set_content(body)
if attach:
    m.add_attachment(Path(attach).read_bytes(), maintype="text", subtype="plain", filename="TRD_Custody_Transfer_Gas_Metering_Skid.txt")
r = httpx.post(f"{s.maton_gateway_url.rstrip('/')}/google-mail/gmail/v1/users/me/messages/send",
               headers={"Authorization": f"Bearer {s.maton_api_key}", "Maton-Connection": "0ba68eb7-d9d0-4fc3-949e-875a10530b76"},
               json={"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()}, timeout=60)
print("sent:", r.status_code, subject)
