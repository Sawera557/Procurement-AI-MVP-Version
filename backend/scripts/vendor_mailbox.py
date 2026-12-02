"""Play the SUPPLIER in a live test: read the RFQ our app sent and reply from the supplier's own Gmail (through Maton).

    VENDOR_MATON_KEY=...  python scripts/vendor_mailbox.py find  "<from-address>" "<subject text>"
    VENDOR_MATON_KEY=...  python scripts/vendor_mailbox.py show  <message-id>
    VENDOR_MATON_KEY=...  python scripts/vendor_mailbox.py reply <thread-id> <to-address> "<subject>" <body-file> [attachment ...]

The key comes from the environment only (never written to a file or the repo). The mailbox is a real one, so this tool never lists or reads
general mail: `find` only searches for messages from ONE address with ONE subject phrase, and `show`/`reply` act on the message ids you give it.
"""
import base64
import json
import mimetypes
import os
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.integrations import maton  # noqa: E402

KEY = os.environ.get("VENDOR_MATON_KEY", "")
if not KEY:
    sys.exit("Set VENDOR_MATON_KEY in the environment (it is deliberately not accepted on the command line).")
CREDS = {"key": KEY, "conn": ""}


def api(method, path, **kw):
    return maton._req(method, "google-mail", f"gmail/v1/users/me/{path}", creds=CREDS, **kw)


def header(msg, name):
    return next((h["value"] for h in msg.get("payload", {}).get("headers", []) if h["name"].lower() == name), "")


def text_of(payload):
    out = []

    def walk(p):
        if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data"):
            d = p["body"]["data"]
            out.append(base64.urlsafe_b64decode(d + "=" * (-len(d) % 4)).decode("utf-8", "replace"))
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    return "\n".join(out)


def find(sender, phrase):
    res = api("GET", "messages", params={"q": f'from:{sender} subject:"{phrase}"', "maxResults": 5})
    for m in res.get("messages", []):
        full = api("GET", f"messages/{m['id']}", params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]})
        print(json.dumps({"id": m["id"], "threadId": m["threadId"], "subject": header(full, "subject"), "date": header(full, "date")}))
    if not res.get("messages"):
        print("no matching message yet")


def show(mid):
    m = api("GET", f"messages/{mid}", params={"format": "full"})
    print("From:", header(m, "from"), "\nSubject:", header(m, "subject"), "\nMessage-ID:", header(m, "message-id"), "\n")
    print(text_of(m["payload"]))


def reply(thread, to, subject, body_file, attachments):
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    if os.environ.get("IN_REPLY_TO"):  # the original message's Message-ID header: makes Gmail thread the reply under the RFQ on the sender's side too
        msg["In-Reply-To"] = msg["References"] = os.environ["IN_REPLY_TO"]
    msg.set_content(Path(body_file).read_text(encoding="utf-8"))
    for a in attachments:
        ctype = mimetypes.guess_type(a)[0] or "application/octet-stream"
        main, sub = ctype.split("/", 1)
        msg.add_attachment(Path(a).read_bytes(), maintype=main, subtype=sub, filename=Path(a).name)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    res = api("POST", "messages/send", json={"raw": raw, "threadId": thread})
    print("sent", res.get("id"), "thread", res.get("threadId"))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "find":
        find(sys.argv[2], sys.argv[3])
    elif cmd == "show":
        show(sys.argv[2])
    elif cmd == "reply":
        reply(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6:])
    else:
        sys.exit(__doc__)
