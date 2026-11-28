"""Maton gateway client (Gmail, Google Drive, Google Sheets on the manager's connected Google account).

Maton proxies native Google APIs: {gateway}/{app}/{native path}. When MATON_API_KEY is not set the client runs
in *simulated* mode: nothing leaves the machine, sends are recorded and flagged `simulated`.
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
    return bool(get_settings().maton_api_key)


def _headers() -> dict:
    s = get_settings()
    h = {"Authorization": f"Bearer {s.maton_api_key}"}
    if s.maton_connection_id:
        h["Maton-Connection"] = s.maton_connection_id
    return h


def _url(app: str, path: str) -> str:
    return f"{get_settings().maton_gateway_url.rstrip('/')}/{app}/{path.lstrip('/')}"


def _req(method: str, app: str, path: str, **kw):
    r = httpx.request(method, _url(app, path), headers={**_headers(), **kw.pop("headers", {})}, timeout=60, **kw)
    if r.status_code >= 400:
        raise MatonError(f"Maton {app} {method} {path} -> {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


# ---------------------------------------------------------------- Gmail
def gmail_profile() -> dict:
    if not live():
        return {"emailAddress": "", "simulated": True}
    return _req("GET", "google-mail", "gmail/v1/users/me/profile")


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


def gmail_send(sender: str, to: str, subject: str, body: str, thread_id: str = "") -> dict:
    """Returns {"id", "threadId", "simulated"}."""
    if not live():
        return {"id": f"sim-msg-{uuid.uuid4().hex[:12]}", "threadId": thread_id or f"sim-thread-{uuid.uuid4().hex[:12]}",
                "simulated": True}
    payload = {"raw": build_mime(sender, to, subject, body)}
    if thread_id:
        payload["threadId"] = thread_id
    res = _req("POST", "google-mail", "gmail/v1/users/me/messages/send", json=payload)
    return {"id": res.get("id", ""), "threadId": res.get("threadId", ""), "simulated": False}


def gmail_get_thread(thread_id: str) -> list[dict]:
    """Fetch ONE approved thread by id (never searches the mailbox). Returns normalized messages."""
    if not live() or thread_id.startswith("sim-"):
        return []
    res = _req("GET", "google-mail", f"gmail/v1/users/me/threads/{thread_id}", params={"format": "full"})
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


def gmail_get_attachment(message_id: str, attachment_id: str) -> bytes:
    res = _req("GET", "google-mail", f"gmail/v1/users/me/messages/{message_id}/attachments/{attachment_id}")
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
    r = httpx.get(_url("google-drive", f"drive/v3/files/{file_id}"), params={"alt": "media"}, headers=_headers(), timeout=120)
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
