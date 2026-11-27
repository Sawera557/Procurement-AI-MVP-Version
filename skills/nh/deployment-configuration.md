<!-- Fetched by scripts/fetch_business_skills.py on 2026-11-27. Do not hand-edit; edit skills/MANIFEST.json and re-run. -->

> **Skill:** Deployment Configuration  
> **Scope:** All Businesses (`all`)  
> **Source:** Internal Hermes documentation  
> **Why this business:** Operators and DevOps need to understand the environment variables, defaults, and validation logic that configure a Hermes deployment — from the database connection to API keys, scheduler behavior, and theming.

---

---

name: hermes-deploy-config
description: "Reference for all HERMES_* environment variables, their defaults, validation, and relationship to the scheduler and theme system."
allowed-tools: [Read]
---

# Hermes Deployment Configuration

Every Hermes deployment is configured via environment variables (loaded from `.env` by `python-dotenv` with `override=True`). This skill catalogs every configurable variable, grouped by function, with defaults and validation rules.

## Database & Storage

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | *(unset)* | Required if using Claude models |
| `OPENAI_API_KEY` | *(unset)* | Required if using OpenAI models |
| `MATON_API_KEY` | *(unset)* | Required for all app integrations (Gmail, Drive, Calendar, etc.) |
| `MATON_BASE_URL` | `https://api.maton.ai` | Maton API base host |
| `HERMES_DISABLE_DB` | `` (off) | When `"1"`/`"true"`/`"yes"`/`"on"`: DB operations are no-ops (useful for static deployments) |
| `PORT` | `5002` | TCP port for the uvicorn server |
| `SERPAPI_API_KEY` | *(unset)* | Required for Google Reviews scraper (the first job) |
| `SERPAPI_BASE_URL` | `https://serpapi.com/search` | SerpAPI search endpoint base |
| `PINECONE_API_KEY` | *(unset)* | Required for Pinecone federated retrieval (read-only; ingestion-service writes) |
| `PINECONE_INDEX` | `hermes` | Pinecone index name |
| `PINECONE_CLOUD` | `aws` | Pinecone cloud provider |
| `PINECONE_REGION` | `us-east-1` | Pinecone region |
| `REGISTER_SHEET_ID` | `1YKoQNPEe-EPNmZ8-eDa2aKESiDbuq7N4IcV8n8-AePo` | Google Sheet ID for the bills register |
| `REGISTER_SHEET_BUSINESS` | `afk` | Business slug whose Maton Gmail opens the register sheet |

## Model & Effort

| Variable | Default | Description |
|---|---|---|
| `HERMES_MODEL` | `claude-sonnet-5` | Active agent model platform-wide |
| `HERMES_EFFORT` | `low` | Effort level (`low`, `medium`, `high`) — affects token budgets |
| `HERMES_MAX_TOKENS` | `8000` | Hard cap on generated tokens per turn |
| `HERMES_MAX_TOKENS_CEILING` | `8000 × 4 = 32000` | Maximum budget a single turn may grow to (4× base) |
| `HERMES_MAX_TOOL_ITERATIONS` | `12` | Max tool call attempts per turn |
| `HERMES_GUIDANCE_MODEL` | `google/diffusiongemma-26b-a4b-it` | Model for live meeting copilot per-utterance guidance |
| `HERMES_PROVIDER_EFFORT` | `false` | Whether light provider calls carry reasoning_effort values |
| `HERMES_ROUTER_MODE` | `off` | Router mode: `off`/`shadow`/`on` |
| `HERMES_ROUTER_CHAT_MAX_TOKENS` | `1024` | Max tokens for CHAT-tier calls in router |
| `HERMES_ROUTER_LITE_HISTORY` | `2` | How many trailing CHAT exchanges to replay in lite mode |
| `HERMES_ROUTER_LITE_HISTORY_CHARS` | `600` | Char budget for replayed CHAT history |
| `HERMES_ROUTER_EXTRA_TERMS` | `""` | Comma-separated proper nouns that force FULL mode |
| `HERMES_ROUTER_SHADOW_SAMPLE` | `0.0` | Share of would-be-CHAT turns that also run CHAT in shadow mode |
| `HERMES_ROUTER_LIGHT` | `off` | LIGHT tier mode: `off`/`shadow`/`strict` |
| `HERMES_ROUTER_LIGHT_MODELS` | `""` | Comma-separated model IDs that passed the need_context smoke test |

## Voice Layer

| Variable | Default | Description |
|---|---|---|
| `VOICE_PROVIDER` | `openai` | `openai` or `groq` |
| `VOICE_LANGUAGE` | `en` | ISO-639-1 language code |
| `VOICE_VOCAB` | `""` | Extra words/brand names for STT |
| `OPENAI_API_KEY` | *(unset)* | Used when VOICE_PROVIDER=openai |
| `OPENAI_STT_MODEL` | `gpt-4o-transcribe` | Speech-to-text model |
| `OPENAI_TTS_MODEL` | `gpt-4o-mini-tts` | Text-to-speech model |
| `OPENAI_TTS_VOICE` | `alloy` | TTS voice (when provider=openai) |
| `GROQ_API_KEY` | *(unset)* | Used when VOICE_PROVIDER=groq |
| `GROQ_STT_MODEL` | `whisper-large-v3-turbo` | Groq STT model |
| `GROQ_TTS_MODEL` | `canopylabs/orpheus-v1-english` | Groq TTS model |
| `GROQ_TTS_VOICE` | `autumn` | Groq TTS voice |
| `GEMINI_API_KEY` | *(unset)* | Required for Gemini Live voice |
| `GEMINI_LIVE_MODEL` | `gemini-3.8-live` | Gemini Live model |
| `GEMINI_LIVE_VOICE` | `Sulafat` | Gemini Live voice |

## Guardrails

| Variable | Default | Description |
|---|---|---|
| `HERMES_GUARDRAIL_CONFIRM_WRITES` | `true` | Require user confirmation before external sends/writes |
| `HERMES_GUARDRAIL_BUSINESS_ISOLATION` | `true` | Verify retrieved knowledge belongs to the business scope |
| `HERMES_GUARDRAIL_SECRET_EGRESS` | `true` | Block secrets (API keys, CC numbers) in outbound actions |
| `HERMES_GUARDRAIL_SEND_LIMIT` | `true` | Cap sends/deletes per turn (max 10) |
| `HERMES_GUARDRAIL_MAX_SENDS_PER_TURN` | `10` | Maximum number of send actions per turn |

## Voice / Web / RAG

| Variable | Default | Description |
|---|---|---|
| `HERMES_WEB_SEARCH` | `true` | Whether web_search tools run locally through Tavily |
| `TAVILY_API_KEY` | *(unset)* | Required if HERMES_WEB_SEARCH is enabled |
| `HERMES_RAG_TOP_K` | `6` | Number of RAG chunks injected per turn |
| `HERMES_RAG_SCORE_THRESHOLD` | `0.30` | Minimum cosine similarity for chunk inclusion |
| `HERMES_RAG_MAX_SENSITIVITY` | `confidential` | Hard cap — `restricted` never surfaces regardless of this value |
| `HERMES_RAG_CONTEXT_MAX_CHARS` | `6000` | Char cap on the always-on retrieved context block |
| `HERMES_RAG_PINECONE` | `false` | Whether to also query Pinecone (requires PINECONE_API_KEY) |
| `HERMES_RAG_CONTEXT_INJECTION` | `false` | Whether the always-on context block is built/injected each turn |

## Conversation Memory (Phase 2)

| Variable | Default | Description |
|---|---|---|
| `HERMES_CONVO_MEMORY` | `false` | Inject earlier conversations recall block each turn |
| `HERMES_CONVO_MEMORY_WRITE` | `false` | Record each finished turn into conversation_memory |
| `HERMES_CONVO_MEMORY_TOP_K` | `6` | how many earlier conversations to inject |
| `HERMES_CONVO_MEMORY_SCORE_THRESHOLD` | `0.35` | Score threshold for conversation recall (higher = more precise) |
| `HERMES_CONVO_MEMORY_MAX_CHARS` | `4000` | Max characters of earlier conversation context |
| `HERMES_CONVO_MEMORY_TTL_DAYS` | `45` | Verbose turn rows older than this are pruned (summaries kept) |

## Split Toggle & Standing Rules (TURN_COST_PLAN)

| Variable | Default | Description |
|---|---|---|
| `HERMES_SPLIT_TOGGLES` | `false` | Whether Context OFF + Apps ON keeps tools (new state) |
| `HERMES_STANDING_RULES_CORE` | `false` | Whether Context ON + empty pack still carries standing-rules core |

## Router & Light Tier

| Variable | Default | Description |
|---|---|---|
| `HERMES_ROUTER_MODE` | `off` | `off`/`shadow`/`on` — bypasses router → FULL turn |
| `HERMES_ROUTER_LIGHT` | `off` | `off`/`shadow`/`strict` — LIGHT tier selection |
| `HERMES_ROUTER_LIGHT_MODELS` | `""` | Models that passed the need_context smoke test (step 3.2) |
| `HERMES_PROVIDER_EFFORT` | `false` | Whether light calls carry reasoning_effort values |

## Scheduled Tasks

| Variable | Default | Description |
|---|---|---|
| `SCHEDULER_SECRET` | `""` | Optional bearer token for `/api/scheduled-tasks/run-due` auth |
| `SCHEDULER_DEFAULT_TZ` | `America/Chicago` | Default timezone for new tasks |
| `SCHEDULER_POLL_SECONDS` | `60` | In-process poller interval (seconds). Set `0` to disable |
| `SCHEDULER_INPROCESS` | auto | `true` everywhere except Vercel (where thread can't survive). Force with `true`/`false`. |

## Apps / Business Context

| Variable | Default | Description |
|---|---|---|
| `HERMES_APPS` | full app list | Comma-separated list of enabled app slugs |
| `HERMES_SPLIT_TOGGLES` | `false` | See above — TURN_COST_PLAN step 0.3 |
| `HERMES_STANDING_RULES_CORE` | `false` | See above — TURN_COST_PLAN step 0.3 |

## NuExtract (Bill/Invoice OCR)

| Variable | Default | Description |
|---|---|---|
| `NUEXTRACT_API_KEY` | *(unset)* | NuExtract API key |
| `NUEXTRACT_BASE_URL` | `` (blank → SDK default) | Optional host override for self-hosted/proxy |
| `NUEXTRACT_PROJECT_ID` | `` (blank) | Structured extraction project ID |
| `NUEXTRACT_TIMEOUT` | `45` | Client-side wall-clock bound (seconds) on a NuExtract call |

## Annotations

- **Fail-open design**: Most switches (guardrails, context, memory, web search) read the env var on every call (not once at import), so a test or a runtime Settings change can flip them without a restart.
- **Vercel serverless**: On Vercel, `SCHEDULER_INPROCESS` auto-detects the platform and disables the background thread; the `vercel.json` cron hits `/api/scheduled-tasks/run-due` and `/api/jobs/run-due` instead.
- **CORS**: `CORS_ORIGINS` defaults to `"*"`. Set to a comma-separated list in production.
- **Validation**: `Config.validate()` checks `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`/`OPENAI_API_KEY`, `MATON_API_KEY`, and `NUEXTRACT_API_KEY`. Missing keys are reported as problems.

## Reading the Current Config at Runtime

- **All vars**: `GET /api/health` returns `problems` (missing required keys) and `signals` from the health snapshot.
- **Scheduler state**: `GET /api/scheduled-tasks` lists every task with `next_run_at`, `enabled`, frequency, and window status.
- **Theme**: Inspect `getComputedStyle(document.documentElement)` in the browser — look for `--ax`, `--ax-ink`, `--ax-card`.
- **Poller**: Check server logs for `"In-process scheduler started (every Ns)."` at startup.

---