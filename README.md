# GMT Procurement AI (MVP)

One FastAPI modular monolith. LangGraph orchestrates the workflow, two scheduled LangGraph workers monitor vendor responses,
PostgreSQL stores everything, and the HTML dashboard is served by FastAPI itself (no Node needed).

## Run

```powershell
# optional: docker compose up -d db   (PostgreSQL; default is zero-setup SQLite in backend/data/)
cd backend
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
copy .env.example .env                       # fill in keys you have; everything degrades gracefully without them
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000 (dashboard) or http://localhost:8000/docs (API).
Without Docker: `set PROCURE_DATABASE_URL=sqlite:///./data/dev.db` (workflow checkpoints then use SQLite).
Tests: `.venv\Scripts\python -m pytest` (full workflow end to end, on SQLite).

## Behaviour without keys
| Missing key | Result |
|---|---|
| LLM keys (`ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `NVIDIA_API_KEY`) | First configured provider is used, others are fallbacks; none = heuristics |
| `MATON_API_KEY` | Gmail, Drive, Sheets **simulated**: emails recorded, never sent |
| `AGENTMAIL_API_KEY` | Outbound AgentMail replies go to `/api/dev/outbox` |
| Google / Apollo | Discovery returns nothing (vendors are never fabricated) — upload a list |
| `NUEXTRACT_API_KEY` | NuExtract cloud (creates 2 projects in your account on first use); without it: LLM, then regex |

## Layout
- `app/models.py` – schema; `app/guardrails.py` – the MVP guardrails, enforced in code
- `app/graph/orchestrator.py` – LangGraph project workflow with durable human-approval interrupts (checkpointed; resumed after restart)
- `app/workers/graphs.py` – Agent 1 (response collection) and Agent 2 (evaluation & negotiation), APScheduler in `scheduler.py`
- `app/services/*` – documents/OCR/retrieval, requirements, vendors, evaluation, outreach, responses, negotiation, selection, contracts, chat, AgentMail inbox
- `app/api.py` – REST API; `static/` – HTML dashboard
- AgentMail: point the webhook (`message.received`) at `POST /api/agentmail/webhook`; a poll job is also included. Only registered manager emails are served.

## Production storage without local disk
Set `STORAGE_BACKEND=google` plus `DRIVE_FOLDER_ID` (one Drive folder) and `ACTIVITY_SHEET_ID` (one Google Sheet), with `MATON_API_KEY` set.
- Uploaded/received files go into that single Drive folder (nothing is written to disk); outreach reads them back from Drive.
- Every audit/activity event is also appended (batched, in the background) to the sheet's `Activity` tab, created on first use.
- If Maton or either id is missing, or a Drive upload fails, it falls back to local disk. The database (`audit_logs` table) stays the source of truth; the sheet is a mirror. Use PostgreSQL in production for the database itself.

## Caveats
- Maton, AgentMail, Apollo, Google Places and NuExtract client calls are written from public API shapes and have **not** been run against live accounts — verify each with a test key before real use.
- Tables are created at startup (`create_all`); add Alembic before production schema changes.
- Set `API_TOKEN` and `LEGAL_TOKEN` before exposing this beyond localhost. The legal gate (Procurement Act 2023) is a banner by default; `REQUIRE_LEGAL_ACT_CONFIRMATION=true` makes it block outreach.
- `frontend/` is the earlier Next.js version and is no longer used.

## Communication channels

| Who | Channel | Code |
|---|---|---|
| Vendors (RFQs, follow-ups, meeting requests) | The manager's **Gmail via Maton** | `outreach.send_one` -> `maton.gmail_send` |
| Manager / owner (approvals, progress, final details) and GMT legal | **AgentMail** `procure-ai@agentmail.to` | `services/owner.py`, `services/inbox.py` |

`agentmail.send` refuses any recipient that is not a registered manager or GMT legal, so vendors can never be emailed from the AI mailbox.
The manager can run a whole project by email: `New project: <name>` with the spec attached starts it; every approval is emailed with the
exact reply to send (`approve 7`, `select vendor 3`, `nda no`, ...); attachments on replies (vendor list, contract) are ingested.
Set `MANAGER_EMAILS` (and `LEGAL_EMAIL`) in `.env` to turn the email channel on.

## Vendor discovery sources

Google Search / Maps and Apollo when keyed. Always available without keys: DuckDuckGo web search, OpenStreetMap places, public contact emails
**UK only:** every source is restricted to United Kingdom suppliers (UK search region, OSM/Google Maps GB, foreign country domains dropped). **Reevol Source** (public, no key) adds UK suppliers matched to the requirement (`REEVOL_ENABLED`).

on vendor sites, and **UK Find a Tender** (OCDS release packages, public, no key). From Find a Tender we read published *award* notices and turn the
winning suppliers into vendor candidates, with the notice as evidence (`FIND_TENDER_ENABLED`, `FIND_TENDER_DAYS`). The API has no keyword search, so
keywords are matched locally with no LLM calls. Websites for these suppliers are found by web search and flagged as unverified.
