# Running and deploying GMT Procurement AI

## 1. Run it on your computer

```powershell
cd "D:\Procurement-AI\backend"
.venv\Scripts\pip install -r requirements.txt     # first time only
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000 (dashboard) or http://localhost:8000/docs (API).
Settings are read from `D:\Procurement-AI\.env` (copy `backend\.env.example` to start).
The dashboard asks for your `API_TOKEN` (the "tokens" button, top right).

Handy checks:

```powershell
.venv\Scripts\python -m pytest -q                       # 36 tests
.venv\Scripts\python scripts\manager_acceptance.py      # full pump scenario, email simulated, no LLM
$env:WITH_LLM="1"; .venv\Scripts\python scripts\manager_acceptance.py   # same, using the real LLM keys
```

## 2. Where to deploy: NOT Vercel

**Vercel is the wrong place for this app.** Vercel runs short-lived serverless functions. This service needs:

| Needs | Why Vercel can't |
|---|---|
| A process that stays running | The scheduler polls AgentMail and collects vendor replies every few minutes |
| Background threads after a request returns | The workflow advances in the background after approvals |
| Persistent storage | Documents, the database, workflow checkpoints, the key file |
| Requests longer than ~10-60 s | LLM extraction can take minutes |

Use a host that runs a Docker container 24/7 with managed PostgreSQL. Any of these work:

| Host | Notes |
|---|---|
| **Render** (easiest, `render.yaml` included) | Web service + managed Postgres, deploy from GitHub |
| Railway | Same idea, Dockerfile is detected automatically |
| Fly.io | `fly launch` in `backend/`, attach Postgres |
| Any VPS (Hetzner, DigitalOcean) | `docker build` + `docker run`, put Caddy/nginx in front for HTTPS |

**Run exactly one instance.** The scheduler lives inside the process; two copies would double-send follow-ups.
(The old Next.js `frontend/` folder is unused. The dashboard is served by the backend itself, so you deploy one service.)

## 3. Deploy on Render (step by step)

1. Put the project on GitHub. **Never commit `.env` or `.env.bak`** (they hold live keys; `.gitignore` already excludes them).
2. Render dashboard > **New > Blueprint** > pick the repo. It reads `render.yaml`, creates the web service and the Postgres database.
3. Fill the secret variables Render asks for (table below).
4. Wait for the deploy; open the service URL. Check `https://<your-app>/api/health`.
5. Point AgentMail's webhook (event `message.received`) at `https://<your-app>/api/agentmail/webhook`.
6. Open the dashboard, enter the `API_TOKEN` when asked, and run one real RFQ to yourself before any real vendor.

### Environment variables

| Variable | Required | Notes |
|---|---|---|
| `PROCURE_DATABASE_URL` | yes | Set automatically by the blueprint. Render's `postgres://` URL is converted automatically |
| `API_TOKEN` | yes | 32+ random chars: `python -c "import secrets;print(secrets.token_urlsafe(32))"`. Without it every API call returns 503 |
| `LEGAL_TOKEN` | yes | Long random value, shared only with GMT legal |
| `SECRETS_KEY` | yes | Encrypts each project's Maton key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`. **Keep a copy; losing it means re-entering client keys.** Set it so no key file is needed on a host without a disk |
| `CORS_ORIGINS` | yes | Your app URL, e.g. `https://gmt-procurement-ai.onrender.com` |
| `DEV_MODE` | yes | `false` in production |
| `AGENTMAIL_API_KEY` | for email with the manager | |
| `MANAGER_EMAILS`, `LEGAL_EMAIL` | optional | Managers can confirm any address from the dashboard; this is a pre-trusted list. `LEGAL_EMAIL` receives contract reviews |
| `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `ANTHROPIC_API_KEY` | optional | At least one for good extraction; none = rules only |
| `NVIDIA_FAST_MODELS`, `NVIDIA_STRONG_MODELS` | optional | NVIDIA's catalogue changes; override if a model disappears |
| `MATON_API_KEY` (platform) | for Drive/Sheets | Files and activity log. Never used for Gmail |
| `STORAGE_BACKEND=google`, `DRIVE_FOLDER_ID`, `ACTIVITY_SHEET_ID` | recommended on hosts without a disk | Uploads go to one Drive folder, audit trail to one Sheet |
| `GOOGLE_API_KEY`, `GOOGLE_CSE_ID`, `APOLLO_API_KEY`, `COMPANY_INFO_API` | optional | Supplier discovery and Companies House |

The **client's Maton key is not an environment variable**: the manager pastes it per project (Outreach > Connect Gmail).

## 4. Docker (any host)

```powershell
cd D:\Procurement-AI\backend
docker build -t gmt-procurement-ai .
docker run -p 8000:8000 --env-file ..\.env gmt-procurement-ai
```

For a quick local PostgreSQL: `docker compose up -d db` in `D:\Procurement-AI`, then set
`PROCURE_DATABASE_URL=postgresql+psycopg://procure:procure@localhost:5432/procure`.

## 5. Before real use

- [ ] Rotate every key that has ever been in `.env.bak` or shared in a chat or screenshot.
- [ ] Run one real RFQ to your own email: Gmail via the client's Maton key and the AgentMail confirmation code have not yet run against live services.
- [ ] Use PostgreSQL (not SQLite) and enable the host's database backups.
- [ ] Serve over HTTPS only (Render/Railway/Fly do this for you).
- [ ] Keep `DEV_MODE=false`; check `GET /api/security` shows no critical findings.
- [ ] Tables are created at startup; add Alembic migrations before changing the schema on a live database.
- [ ] OCR for scanned PDFs needs Tesseract, which this image does not include (text PDFs work).
