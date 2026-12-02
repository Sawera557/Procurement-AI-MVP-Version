"""Maton gateway client (Gmail, Google Drive, Google Sheets).

Maton proxies native Google APIs: {gateway}/{app}/{native path}. Two keys with strictly separate jobs:
  * the client's own key, held PER PROJECT (see services/maton_keys.py), is used for Gmail only: outreach, replies, negotiation.
  * MATON_API_KEY (platform account) is used for Drive and Sheets only: file storage and the activity log.
The key is chosen from the app being called, so Gmail can never go out on the platform key, and the client key never
touches Drive/Sheets. With no client key the Gmail side runs in *simulated* mode: nothing leaves the machine.
"""
import base64
import json
import logging
import uuid
from email.message import EmailMessage as MimeMessage

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)


class MatonError(Exception):
    pass


def live() -> bool:
    """Platform key present (Drive / Sheets)."""
    return bool(get_settings().maton_api_key)


def gmail_live(creds: dict | None) -> bool:
    """This project has its own client key (Gmail only). Deliberately no fallback to the platform key or another project."""
    return bool(creds and creds.get("key"))


def _headers(app: str = "", creds: dict | None = None) -> dict:
    s = get_settings()
    if app == "google-mail":
        if not gmail_live(creds):
            raise MatonError("No Maton key is saved for this project's Gmail.")
        if creds.get("provider") == "google":
            from . import google_oauth
            return {"Authorization": f"Bearer {google_oauth.access_token(creds['key'])}"}
        key, conn = creds["key"], creds.get("conn", "")
    else:
        key, conn = s.maton_api_key, s.maton_connection_id
    h = {"Authorization": f"Bearer {key}"}
    if conn:
        h["Maton-Connection"] = conn
    return h


def _url(app: str, path: str, creds: dict | None = None) -> str:
    if app == "google-mail" and creds and creds.get("provider") == "google":
        from . import google_oauth
        return f"{google_oauth.GMAIL_BASE}/{path.lstrip('/')}"
    return f"{get_settings().maton_gateway_url.rstrip('/')}/{app}/{path.lstrip('/')}"


def _req(method: str, app: str, path: str, **kw):
    creds = kw.pop("creds", None)
    r = httpx.request(method, _url(app, path, creds), headers={**_headers(app, creds), **kw.pop("headers", {})}, timeout=60, **kw)
    if r.status_code >= 400:
        raise MatonError(f"Maton {app} {method} {path} -> {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


# ---------------------------------------------------------------- Gmail
def gmail_profile(creds: dict | None) -> dict:
    if not gmail_live(creds):
        return {"emailAddress": "", "simulated": True}
    return _req("GET", "google-mail", "gmail/v1/users/me/profile", creds=creds)


def build_mime(sender: str, to: str, subject: str, body: str, in_reply_to: str = "") -> str:
    m = MimeMessage()
    m["To"] = to
    if sender:
        m["From"] = sender
    m["Subject"] = subject
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = in_reply_to
    m.set_content(body)
    return base64.urlsafe_b64encode(m.as_bytes()).decode()


def _last_message_id(creds: dict | None, thread_id: str) -> str:
    """The Message-ID header of the newest message in our thread. Without In-Reply-To/References the recipient's mail program shows our follow-up
    as a separate conversation, even though it is in the same Gmail thread on our side. Best effort: no header is better than a failed send."""
    try:
        res = _req("GET", "google-mail", f"gmail/v1/users/me/threads/{thread_id}", params={"format": "metadata", "metadataHeaders": ["Message-ID"]}, creds=creds)
        for m in reversed(res.get("messages", [])):
            for h in m.get("payload", {}).get("headers", []):
                if h.get("name", "").lower() == "message-id" and h.get("value"):
                    return h["value"]
    except Exception as exc:
        log.warning("could not read the thread's Message-ID, sending without reply headers: %s", str(exc)[:120])
    return ""


def gmail_send(creds: dict | None, sender: str, to: str, subject: str, body: str, thread_id: str = "") -> dict:
    """Returns {"id", "threadId", "simulated"}."""
    if not gmail_live(creds):
        return {"id": f"sim-msg-{uuid.uuid4().hex[:12]}", "threadId": thread_id or f"sim-thread-{uuid.uuid4().hex[:12]}",
                "simulated": True}
    reply_to = _last_message_id(creds, thread_id) if thread_id else ""
    payload = {"raw": build_mime(sender, to, subject, body, in_reply_to=reply_to)}
    if thread_id:
        payload["threadId"] = thread_id
    res = _req("POST", "google-mail", "gmail/v1/users/me/messages/send", json=payload, creds=creds)
    return {"id": res.get("id", ""), "threadId": res.get("threadId", ""), "simulated": False}


def gmail_get_thread(creds: dict | None, thread_id: str) -> list[dict]:
    """Fetch ONE approved thread by id (never searches the mailbox). Returns normalized messages."""
    if not gmail_live(creds) or thread_id.startswith("sim-"):
        return []
    res = _req("GET", "google-mail", f"gmail/v1/users/me/threads/{thread_id}", params={"format": "full"}, creds=creds)
    return [_normalize_gmail(m) for m in res.get("messages", [])]


def _normalize_gmail(m: dict) -> dict:
    headers = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
    body_parts: list[str] = []
    attachments: list[dict] = []

    def walk(part):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if part.get("filename") and part.get("body", {}).get("attachmentId"):
            attachments.append({"filename": part["filename"], "attachment_id": part["body"]["attachmentId"],
                                "mime": mime})
        elif data and mime == "text/plain":
            body_parts.append(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace"))
        for p in part.get("parts", []) or []:
            walk(p)

    walk(m.get("payload", {}))
    return {"id": m["id"], "thread_id": m.get("threadId", ""), "from": headers.get("from", ""),
            "to": headers.get("to", ""), "subject": headers.get("subject", ""),
            "body": "\n".join(body_parts) or m.get("snippet", ""), "attachments": attachments,
            "label_ids": m.get("labelIds", [])}


def gmail_get_attachment(creds: dict | None, message_id: str, attachment_id: str) -> bytes:
    res = _req("GET", "google-mail", f"gmail/v1/users/me/messages/{message_id}/attachments/{attachment_id}", creds=creds)
    data = res.get("data", "")
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


# ---------------------------------------------------------------- Drive
def drive_upload(filename: str, content: bytes, mime: str, folder_id: str = "") -> dict:
    if not live():
        fid = f"sim-file-{uuid.uuid4().hex[:10]}"
        return {"id": fid, "webViewLink": f"https://drive.google.com/file/d/{fid}/view", "simulated": True}
    boundary = uuid.uuid4().hex
    meta = json.dumps({"name": filename, **({"parents": [folder_id]} if folder_id else {})}).encode()
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode() + meta +
            f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n".encode() + content + f"\r\n--{boundary}--".encode())
    res = _req("POST", "google-drive", "upload/drive/v3/files",
               params={"uploadType": "multipart", "fields": "id,webViewLink"},
               headers={"Content-Type": f"multipart/related; boundary={boundary}"}, content=body)
    return {**res, "simulated": False}


def drive_download(file_id: str) -> bytes:
    r = httpx.get(_url("google-drive", f"drive/v3/files/{file_id}"), params={"alt": "media"}, headers=_headers("google-drive"), timeout=120)
    if r.status_code >= 400:
        raise MatonError(f"Maton google-drive download {file_id} -> {r.status_code}: {r.text[:200]}")
    return r.content


def drive_share_restricted(file_id: str, email: str) -> None:
    """Grant reader access to one named address only (no 'anyone with link')."""
    if not live() or file_id.startswith("sim-"):
        return
    _req("POST", "google-drive", f"drive/v3/files/{file_id}/permissions",
         params={"sendNotificationEmail": "false"},
         json={"type": "user", "role": "reader", "emailAddress": email})


# ---------------------------------------------------------------- Sheets
def sheets_get_rows(spreadsheet_id: str) -> list[list[str]]:
    if not live():
        raise MatonError("Google Sheets import needs MATON_API_KEY (Maton connection to Google).")
    meta = _req("GET", "google-sheets", f"v4/spreadsheets/{spreadsheet_id}", params={"fields": "sheets.properties.title"})
    rows: list[list[str]] = []
    for sh in meta.get("sheets", []):
        title = sh["properties"]["title"]
        vals = _req("GET", "google-sheets", f"v4/spreadsheets/{spreadsheet_id}/values/{title}")
        rows.append([f"## Sheet: {title}"])
        rows.extend(vals.get("values", []))
    return rows


def sheets_append(spreadsheet_id: str, rows: list[list], tab: str = "Activity") -> None:
    """Append rows to a tab; creates the tab (with a header row) on first use."""
    if not live() or not rows:
        return
    path = f"v4/spreadsheets/{spreadsheet_id}/values/{tab}!A1:append"
    params = {"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}
    try:
        _req("POST", "google-sheets", path, params=params, json={"values": rows})
    except MatonError as exc:
        if "400" not in str(exc):  # 400 = tab does not exist yet
            raise
        _req("POST", "google-sheets", f"v4/spreadsheets/{spreadsheet_id}:batchUpdate",
             json={"requests": [{"addSheet": {"properties": {"title": tab}}}]})
        _req("POST", "google-sheets", path, params=params, json={"values": [ACTIVITY_HEADER] + rows})


ACTIVITY_HEADER = ["time (UTC)", "project_id", "actor", "action", "entity", "entity_id", "detail"]
