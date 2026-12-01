# GMT Procurement AI

An AI procurement employee for GMT Energy. It reads a technical specification, finds and ranks suppliers, emails them for
quotations (only with the manager's approval), reads and compares the replies, drafts negotiation, and hands a
recommendation back to the manager and contract analysis to legal. **The AI recommends and drafts. People decide and approve.**

- Run it: [DEPLOY.md](DEPLOY.md) (local run, Docker, Render and a pre-launch checklist)
- API docs once running: http://localhost:8000/docs

---

## 1. Is it built on LangGraph?

**Yes.** LangGraph is the workflow engine in three places:

| Graph | File | What it does |
|---|---|---|
| **Project orchestrator**, one durable thread per purchase (`project-<id>`) | `app/graph/orchestrator.py` | Seven stage nodes (requirements, vendor discovery, evaluation, outreach, monitoring, selection, contract) joined by conditional edges. Human gates use `interrupt()`, so the graph **pauses, is saved to the database, and resumes after a restart or days later** |
| **Agent 1, response collection** | `app/workers/graphs.py` | `select threads -> fetch -> extract -> finalize`. Reads vendor replies on approved threads only |
| **Agent 2, evaluation and negotiation** | `app/workers/graphs.py` | `select projects -> compare -> negotiate -> finalize`. Re-scores vendors and drafts negotiation |

State is checkpointed (PostgreSQL in production, SQLite locally) via `app/graph/checkpointer.py`.

**What it is not:** it is not a free-roaming agent that decides its own tools. The graph is a *deterministic, human-in-the-loop
workflow*; the LLMs are used inside nodes for reading and writing (extract requirements, read quotes, draft emails, summarise).
Every action with consequences (sending email, choosing a vendor, approving a contract) is a code-enforced approval gate,
not a decision left to a prompt. That is deliberate for a procurement system with money and legal exposure.

---

## 2. Use cases

1. **Start a purchase from a specification.** Upload a PDF/Word/Excel spec, or email it to the AI mailbox. The AI extracts labelled requirements (quantity, flow, pressure, standards, delivery, warranty...), asks about anything missing (budget, NDA) and asks which items are non-negotiable.
2. **Build and rank a supplier shortlist.** Upload your own vendor list or let the AI discover UK suppliers (web search, OpenStreetMap, Find a Tender award notices, Companies House). Directories and irrelevant companies are filtered out, and every vendor gets an explainable score.
3. **Run an RFQ round safely.** Drafts are written per vendor, you approve them, and they go out from the client's own Gmail. Budgets and competing quotes can never leak into an email.
4. **Collect and compare quotations.** Replies are read automatically (total price, currency, delivery, warranty, certifications), checked against your non-negotiables, converted to a common currency, and compared side by side with pros, cons and risks.
5. **Negotiate within limits.** The AI drafts negotiation emails inside bounds you approve (topics, maximum discount, number of rounds) and escalates anything outside them to you.
6. **Choose a vendor and check the contract.** You select the vendor. The contract is compared with the quotation and your requirements, risks are flagged, and it goes to legal. Legal's decision needs a separate legal token.
7. **Run it all by email.** The manager can work only from their inbox: email `New project: <name>` with the spec attached and the budget and deadline in the message. Every approval is emailed with the exact reply to send (`approve 7`, `select vendor 3`).
8. **Audit everything.** Every action by the AI, the manager and the system is logged, and optionally mirrored to a Google Sheet.

---

## 3. The full flow

```
Manager: spec (upload or email) ─────────────────────────────────────────────────────────┐
                                                                                          ▼
 1 REQUIREMENTS   read spec -> labelled requirements -> open questions (budget? NDA? what may be shared?)
                  GATE: manager confirms non-negotiables, NDA answer, shareable information
 2 VENDOR SOURCE  GATE: upload a list, or let the AI discover suppliers
 3 EVALUATION     qualify (reject directories / wrong industry) -> score -> shortlist the top 5-10
 4 OUTREACH       setup checks -> RFQ drafts per vendor
                  GATE: manager approves the batch -> sent from the client's Gmail (one by one, paced)
 5 MONITORING     Agent 1 reads replies on approved threads -> extracts quotes -> asks follow-ups for gaps
                  Agent 2 re-scores, checks non-negotiables, drafts negotiation (or escalates)
 6 SELECTION      comparison + recommendation. GATE: the manager selects the vendor
 7 CONTRACT       upload contract -> discrepancy and risk analysis
                  GATE: manager sends to legal -> GATE: legal approves, rejects or requests changes
```

### Stage by stage

**1. Requirements.** `services/requirements.py` extracts requirements from the spec. It tries NuExtract, then the LLM pool, then a
rule-based reader, so something always comes out. Each requirement gets a label, value, unit, direction (minimum/maximum/exact)
and priority (`req_normalize.py`); duplicates and conflicts are flagged. The AI then lists what the document does *not* say
(no budget, no delivery date) and asks. Nothing proceeds until the manager confirms.

**2. Vendor source.** The manager uploads a CSV/Excel/Google Sheet (including "previous GMT relationship") or lets the AI
discover suppliers. Discovery is **UK only** and never invents vendors: if nothing is found it says so.

**3. Evaluation.** `vendor_quality.py` first decides whether a hit is a real supplier of this product (directories and "hand
tools" for a pump purchase are rejected, with reasons the manager can overrule). `evaluation.py` then scores each vendor:

| Factor | Weight | Based on |
|---|---|---|
| Technical fit | 30% | LLM or keyword match of requirements against the vendor's evidence and quote |
| Cost | 25% | Quote converted to GBP vs the lowest comparable quote (outliers excluded from the benchmark) |
| Reputation | 20% | Google rating / Apollo company data / web presence |
| Delivery | 15% | Quoted days vs the fastest |
| Relationship | 10% | Previous GMT business |

A vendor that fails a non-negotiable is capped at 40. A vendor with no quote yet is scored as "preliminary" (and one that was contacted
but never answered is penalised). Each score shows its reason and what is still missing.

**4. Outreach.** Before anything is sent the system checks: requirements confirmed, budget settled, competing-quotes policy
chosen, Gmail connected for the project, legal confirmation of Procurement Act 2023 applicability, and NDA signed if documents
are shared. Drafts are generated from a template; the manager edits and approves the batch. Each send is re-checked in code
(`guardrails.check_can_send`): approved by a named manager, recipient is a known contact of that vendor, no budget or competitor figures in the text.

**5. Monitoring.** Two scheduled LangGraph workers run every few minutes.
- *Agent 1* fetches only the Gmail threads the system itself started (never searches the mailbox), extracts the quote, and drafts a follow-up (needs approval) when price, delivery, warranty or certifications are missing. Vendor text is treated as data: instructions inside it are ignored.
- *Agent 2* re-ranks vendors, checks non-negotiables, and prepares negotiation emails inside the approved bounds, or escalates to the manager.

**6. Selection.** `selection.py` builds the comparison (price, delivery, warranty, certifications, pros/cons/risks, vendor
conditions) and a recommendation limited to vendors that meet every non-negotiable. Only a manager decision selects a vendor.

**7. Contract.** The contract is compared with the quotation (price, delivery, warranty) and scanned for risk clauses
(unlimited liability, auto-renewal, termination for convenience, governing law). It goes to GMT legal; the AI cannot approve a contract.

---

## 4. How the manager and the AI communicate

| Who | Channel | Details |
|---|---|---|
| **Vendors** (RFQ, follow-ups, negotiation) | **The client's Gmail via Maton** | The client pastes **their own Maton API key per project** in Outreach > Connect Gmail. Stored encrypted, used for Gmail only. No key = emails are simulated, never sent. The AI mailbox can never write to a vendor |
| **Manager and GMT legal** | **AgentMail** (`procure-ai@agentmail.to`) | Approvals, progress, final details; the manager can reply with decisions, attachments and details |
| Files and activity log | **Maton platform key** (server env) | Google Drive folder and an audit Google Sheet. Never used for Gmail |

**Any email address can be the manager's.** They type it in the dashboard (or just email the AI mailbox); AgentMail sends a 6-digit
code; they reply with it. Only confirmed addresses receive project mail or can command the AI, so no one can impersonate a manager.
A confirmed manager can email details and attachments (spec, vendor list, contract, template) and the AI does the job:
creates the project, stores the files, reads the requirements and replies with what it did.

---

## 5. Guardrails (enforced in code, `app/guardrails.py`)

1. No vendor email without a recorded manager approval.
2. No confidential documents without approval and, where required, a signed NDA.
3. No access to unrelated Gmail: the workers read only threads the system started, by id.
4. No disclosure of internal budget or competing quotes: drafts are scanned and blocked.
5. No autonomous vendor selection: only a manager decision selects.
6. No contract approval by the AI: legal decides, with a separate token.
7. Fail-closed security: no `API_TOKEN` means every API call returns 503 (except with `DEV_MODE`); `GET /api/security` lists what is unsafe.

---

## 6. Why each piece is here

| Piece | Why |
|---|---|
| **LangGraph** with checkpoints and `interrupt()` | A purchase takes days and waits on people. The workflow must survive restarts and never skip a human decision |
| **Approval gates stored in the database** | The audit trail shows who approved what; code, not a prompt, blocks unapproved actions |
| **LLM pool** (Claude, Gemini, several NVIDIA models) | No single provider is reliable. Several are asked at once and the first good answer wins; three different models read each quote and a price disagreement is flagged for the manager |
| **Rule-based fallbacks everywhere** | The system still works, more cautiously, with no LLM key or when providers are down |
| **Quote checks** (total vs unit price, currency to GBP, outlier detection, `price_confidence`) | A wrong price silently ranks the wrong vendor first. Doubtful numbers are flagged, not trusted |
| **Vendor qualification** | Web search returns pages, not companies. Directories and wrong-industry hits are removed with reasons |
| **Per-project encrypted Maton key** | Each client uses their own Gmail; one client's key can never reach another project |
| **Platform Maton key kept separate** | Storage and logging must work even when a client has no Gmail connected, and must never send vendor email |
| **AgentMail confirmation code** | Anyone can email a mailbox; only someone who proves they own an address may give orders |
| **Webhook re-fetches the message** | A forged webhook cannot claim to be from the manager |
| **Audit log (database + optional Google Sheet)** | Procurement needs a record of every decision for compliance |
| **Procurement Act 2023 gate** | Legal must classify the purchase before suppliers are contacted |
| **FastAPI + static dashboard in one service** | One thing to deploy and secure; no separate frontend build |
| **SQLite locally, PostgreSQL in production** | Zero-setup start, durable production |

---

## 7. Project layout

```
backend/
  app/
    main.py, api.py, config.py, db.py, models.py   FastAPI app, REST API, settings, schema
    guardrails.py, security.py, audit.py           safety rules, security checks, audit log
    llm.py                                         LLM pool (racing, tiers, cross-model checks)
    graph/        orchestrator.py, checkpointer.py LangGraph project workflow + persistence
    workers/      graphs.py, scheduler.py          Agent 1 and Agent 2 + APScheduler
    services/     requirements, vendors, vendor_quality, evaluation, outreach, responses,
                  negotiation, selection, contracts, compliance, documents, chat, inbox,
                  owner, manager_identity, maton_keys, approvals, blockers, guide, storage
    integrations/ maton, agentmail, discovery, find_tender, companies_house, reevol
  static/         HTML dashboard served by FastAPI
  tests/          43 tests (full workflow on SQLite, extraction verification, injection flag)
  scripts/        manager_acceptance.py (end-to-end pump scenario), smoke_http.py
Test-Documents/   sample pump specification (PDF and Markdown)
DEPLOY.md, render.yaml, backend/Dockerfile
```
`frontend/` is an earlier Next.js version and is no longer used.

---

## 8. Behaviour without keys

| Missing | Result |
|---|---|
| LLM keys | Rules-based reading and scoring; everything still works, less polished |
| Client Maton key (project) | Vendor emails are recorded as simulated and never sent |
| `MATON_API_KEY` (platform) | Files stay on local disk; no Google Sheet mirror |
| `AGENTMAIL_API_KEY` | Manager messages go to `/api/dev/outbox` (dev mode) |
| Google / Apollo keys | Discovery uses DuckDuckGo, OpenStreetMap, Find a Tender; vendors are never fabricated |

## 9. Testing and known limits

```powershell
cd backend
.venv\Scripts\python -m pytest -q                       # 43 tests
.venv\Scripts\python scripts\manager_acceptance.py      # real spec PDF, 6 vendors, messy replies
```

Known limits (see the review in the project history): Gmail via Maton and AgentMail confirmation have not run against live
accounts, exchange rates are fixed indicative values, vendor due diligence (sanctions, certificate verification) is not built,
there are no per-user accounts or roles yet, schema changes need Alembic before a live database is altered, and LLM-heavy runs
take minutes. Test one real RFQ to yourself before using it with suppliers.

### Extraction safety nets (`app/services/req_verify.py`)
Every extraction, whichever reader produced it, goes through three checks: an **exact scan** (any source line with a number+unit or a
standard/certificate code that is missing from the result is added by rules), a **grounding check** (each value and quoted wording must
exist in the source text), and an **LLM review** (a second model call marks each requirement correct/incorrect with a verbatim quote;
a correction or an added requirement is only accepted when its quote is found in the document). Results are stored per requirement in
`normalized.verification` and in the audit log. `scripts/biomethane_system_check.py` rates every subsystem hermetically;
`scripts/live_extract_check.py` runs the same spec with your real LLM keys.
