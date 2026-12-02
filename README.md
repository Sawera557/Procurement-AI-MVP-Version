# GMT Procurement AI

## Watch the full walkthrough (4.5 min, with voiceover)

<video src="https://github.com/Sawera557/Procurement-AI-MVP-Version/raw/main/docs/demo/procurement-ai-how-to-use.mp4" poster="docs/demo/poster.jpg" controls muted width="100%"></video>

[![Watch the full-screen how-to video](docs/demo/poster.jpg)](https://github.com/Sawera557/Procurement-AI-MVP-Version/raw/main/docs/demo/procurement-ai-how-to-use.mp4)

The video follows one purchase from specification to a legal-approved contract (sign in, drop in the spec, questions, one-click Gmail, budget and legal, review and approve the cold email, the supplier's quote read from the reply, comparison, choosing a supplier, the AI contract check, legal's approval), then tours every part of the product: Purchases, Suppliers, Settings, Help, and inside a purchase the summary, documents, requirements, suppliers, replies, comparison and audit trail. Test data only; supplier emails were redirected to a test inbox.

---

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
9. **Buy a big package as lots.** One long specification (for example a whole biomethane centre) is split into lots; each lot is its own purchase with its own suppliers and quotes, and the home page shows the package total.
10. **Check suppliers before contacting them.** Every supplier gets an explainable due-diligence screen (country risk, watch list, company registry, baseline certifications, GMT approved-supplier list); a blocked supplier can never be emailed.
11. **Make suppliers confirm every non-negotiable.** The RFQ lists each one as a numbered question; answers in the email, in a PDF/Excel/Word matrix or in a photo are read and decide pass or fail.
12. **Compare on real cost.** Running costs give a lifetime cost; the manager can check or correct any figure the AI read, and every figure shows the sentence it came from.
13. **Keep it moving.** A daily worklist shows what needs you; suppliers that go quiet get a drafted reminder (approval still required); deadlines are tracked per purchase.
14. **Hand the board a pack.** A printable decision pack (save as PDF) has the recommendation, comparison, requirements, decisions and activity trail.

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
but never answered is penalised). Each score shows its reason and what is still missing. These weights are the default ("Balanced"); the manager can pick another mix per purchase (section 7).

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
8. No email to a supplier that failed due diligence (blocked country, watch list, struck-off company).
9. Uploads must be what their name says: a program renamed `.pdf`, a fake PDF or binary "text" is refused (HTTP 400); 25 MB maximum.
10. The compliance questionnaire only uses wording already cleared for suppliers (never the budget, nothing internal or uncertain) and only if the manager allowed technical details to be shared.
11. An email that raises a requirement a supplier says it cannot meet is never sent automatically, even when negotiation auto-send is on.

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

## 7. Day-to-day features

### Starting and structuring a purchase
- **Drop a spec to start.** On the home page, drop a PDF, Word or Excel file: the purchase is created from the file name and the spec is read. A long document is split at its headings and read in parallel, with time limits (`READ_BUDGET_SECONDS`, default 90, then the rule-based reader covers a section; `REVIEW_BUDGET_SECONDS`, default 45, then the second-opinion review is skipped). A 15,000-character technical requirements document takes about 1 to 2 minutes instead of 4.
- **Requirements screen.** Grouped by category, one line each, duplicates removed. Values the document leaves open (`[TBC]`) are flagged "GMT to confirm".
- **Non-negotiable defaults.** Not every "must" is a gate. A requirement is pre-ticked only if it is a required standard or certificate, a hard delivery/warranty/budget limit, or a measurable performance limit (`services/req_defaults.py`). Site and feed conditions, values still to be confirmed and anything unmeasurable are left unticked, and each row says why. On the real GMT TRD: 24 of 55 ticked instead of 42.
- **Lots and packages.** "Suggest lots" proposes how a specification divides (validated: every requirement lands in exactly one lot); on confirmation each lot becomes its own purchase in a package with copied, unconfirmed requirements. The home page groups lots, shows the master specification apart, and a package total (selected or cheapest quote per lot).

### Choosing suppliers
- **Priorities.** Balanced, lowest price, fastest delivery or lowest risk (`/api/projects/{id}/priorities`, custom weights through the API); suppliers re-rank immediately and the Excel export uses the same weights.
- **Due diligence** (`services/diligence.py`). Approved-supplier list, country risk, watch list, Companies House status and baseline certifications, each with its reason; unknown is never a pass. A blocked supplier is capped at 40 and cannot be emailed. Configure with `BLOCKED_COUNTRIES`, `REVIEW_COUNTRIES`, `WATCHLIST_NAMES`, `BASELINE_CERTIFICATIONS`. This is a first screen, not a formal sanctions check.
- **GMT approved suppliers.** Import a CSV (name, website, email, notes) or add names on the home page; a match counts as a known relationship.

### Compliance questionnaire
- The RFQ lists every non-negotiable as `Q<id>: <requirement>` and asks for Yes, No or a value. **Ask suppliers to confirm requirements** (Compare) drafts a follow-up, for approval, asking only for what is still open; if a follow-up is already waiting, the questions are added to it.
- Answers are read from `Q41: Yes` lines, table rows (`Q41 | wording | Yes | note`), Excel rows, PDF tables, Word text and photos or scans (a vision model, Tesseract as fallback). A quoted line, an echo of our own question or an ordinary sentence starting "Q3" is never an answer. A prose reply goes to the AI only if it quotes the reply verbatim as evidence.
- An answer decides the gate: yes passes, no fails, a value is checked against a numeric limit. The manager can confirm, reject or clear any line (Compare, Checklist); the manager's answer wins.
- **Score effect.** A missing certificate is never "fails", only "not confirmed". Mandatory certificates cap the score: none confirmed 60, rising 40 points as certificates are confirmed (half = 80), no cap when all are; a requirement naming several standards earns credit for the share the quote lists.

### Quotes and cost
- **Check figures.** Any supplier's price, delivery, warranty and running cost can be checked or corrected; the figure is saved as verified and the AI's original reading stays on file. Each figure shows the line (and attachment) it came from.
- **Lifetime cost.** With a running cost per year the comparison shows lifetime cost over N years (default 10); when every quoted supplier has a running cost the cost score uses it.
- **Attachments.** PDF, Excel, Word, text, CSV and photos (png, jpg, webp) sent by suppliers are stored and read like the email itself.

### Negotiation
Drafts say what is wrong: the supplier's number, GMT's requirement and the ask ("you quoted 75 days and our requirement is 60 days or less. Can you meet 60 days?"). Requirements the supplier says it cannot meet are raised as their own point. Price names only the supplier's own quote and the improvement bound the manager approved, never the internal ceiling or another supplier's offer. Follow-ups carry reply headers so the supplier sees one conversation.

### Keeping things moving
- **Today.** The home page lists what needs the manager, most urgent first: waiting for approval, overdue, due within 3 days, suppliers gone quiet (`GET /api/pipeline`). Each purchase can have a quote deadline.
- **Chasers.** A supplier contacted but silent for `CHASE_AFTER_DAYS` (default 5) gets a drafted reminder in the RFQ's thread, at most two, never duplicated; drafts only, the batch needs approval. Runs every 6 hours; `POST /api/projects/{id}/chase` does it on demand.

### Decision and record
- **Decision pack.** `GET /api/projects/{id}/decision-pack`: printable HTML (browser: Print, Save as PDF) with the recommendation, supplier comparison (price, running and lifetime cost, delivery, warranty, certificates, requirements confirmed, due diligence, risks), requirements, decisions and the activity trail.
- **Excel ranking** (`/export.xlsx`) and the full audit log remain.

### Operations
- **Migrations.** Alembic runs from code: `python -m app.migrate` upgrades the database; `python -m app.migrate new "message"` writes a migration from model changes. `RUN_MIGRATIONS=true` applies them at start-up (set in `render.yaml`). A database created before migrations existed is stamped, not rebuilt. A test fails if a model changes without a migration.
- **AI usage.** `GET /api/ai/usage` shows per-provider calls, failures, speed and tokens (never prompt text).
- **Scripts.** `scripts/time_extraction.py` (time spec reading step by step), `scripts/check_compare_risks.py` (what Compare shows for a set of gates), `scripts/vendor_mailbox.py` (play the supplier in a live test).
- **Live test.** `LIVE_TEST.md` walks through a real-email test that cannot reach real suppliers.

---

## 8. Project layout

```
backend/
  app/
    main.py, config.py, db.py, models.py           FastAPI app, settings, schema
    api/          common, core, projects, documents, requirements, vendors, outreach, approvals,
                  monitoring, selection, chat, approved, pipeline, gates, webhook, dev   REST API by area
    guardrails.py, security.py, audit.py           safety rules, security checks, audit log
    filetypes.py, vision.py, llm.py                upload checks, photo/scan reading, LLM pool (racing, tiers, usage log)
    migrate.py, migrations/                        Alembic migrations (run from code)
    graph/        orchestrator.py, checkpointer.py LangGraph project workflow + persistence
    workers/      graphs.py, scheduler.py          Agent 1 and Agent 2 + APScheduler
    services/     requirements, req_defaults, lots, vendors, vendor_quality, diligence, evaluation, outreach,
                  responses, gates, negotiation, chasers, selection, decision_pack, contracts, compliance,
                  documents, chat, inbox, owner, manager_identity, maton_keys, approvals, blockers, guide, storage
    integrations/ maton, agentmail, discovery, find_tender, companies_house, reevol
  static/         HTML dashboard served by FastAPI
  tests/          135 tests (full workflow on SQLite, questionnaire, negotiation, migrations, extraction verification)
  scripts/        manager_acceptance.py, smoke_http.py, time_extraction.py, check_compare_risks.py, vendor_mailbox.py
Test-Documents/   sample specifications (pump, biomethane centre, team requests)
DEPLOY.md, LIVE_TEST.md, render.yaml, backend/Dockerfile
```
The old Next.js `frontend/` was removed; the dashboard is `backend/static`, served by the API.

---

## 9. Behaviour without keys

| Missing | Result |
|---|---|
| LLM keys | Rules-based reading and scoring; everything still works, less polished |
| Client Maton key (project) | Vendor emails are recorded as simulated and never sent |
| `MATON_API_KEY` (platform) | Files stay on local disk; no Google Sheet mirror |
| `AGENTMAIL_API_KEY` | Manager messages go to `/api/dev/outbox` (dev mode) |
| Google / Apollo keys | Discovery uses DuckDuckGo, OpenStreetMap, Find a Tender; vendors are never fabricated |

## 10. Testing and known limits

```powershell
cd backend
.venv\Scripts\python -m pytest -q                       # 135 tests (about 1.5 minutes)
.venv\Scripts\python scripts\manager_acceptance.py      # real spec PDF, 6 vendors, messy replies
```

Known limits: a real Gmail conversation (RFQ, quote, negotiation, PDF matrix, meeting request) was run once between two test accounts and
passed after the fixes listed in the commit history; repeat `LIVE_TEST.md` with your own accounts before using it with suppliers. AgentMail
confirmation codes have not run against a live mailbox. Exchange rates are fixed indicative values. Due diligence is a first screen (your own
lists and Companies House), not a formal sanctions check. There are no per-user accounts or roles yet (one API token, one legal token). Supplier
discovery depends on public search results. Reading a long specification takes 1 to 2 minutes when the AI providers answer, up to about 2.5
minutes when one hangs.

### Extraction safety nets (`app/services/req_verify.py`)
Every extraction, whichever reader produced it, goes through three checks: an **exact scan** (any source line with a number+unit or a
standard/certificate code that is missing from the result is added by rules), a **grounding check** (each value and quoted wording must
exist in the source text), and an **LLM review** (a second model call marks each requirement correct/incorrect with a verbatim quote;
a correction or an added requirement is only accepted when its quote is found in the document). Results are stored per requirement in
`normalized.verification` and in the audit log. `scripts/biomethane_system_check.py` rates every subsystem hermetically;
`scripts/live_extract_check.py` runs the same spec with your real LLM keys.
