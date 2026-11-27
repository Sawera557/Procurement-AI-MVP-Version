<!-- Fetched by scripts/fetch_business_skills.py on 2026-11-27. Do not hand-edit; edit skills/MANIFEST.json and re-run. -->

> **Skill:** Scheduled Tasks & Theme Configuration  
> **Scope:** All Businesses (`all`)  
> **Source:** Internal Hermes documentation  
> **Why this business:** Every Hermes deployment needs to understand the scheduler behavior, theme customization, and visual design system for effective operation and troubleshooting.

---

---

> **Skill:** Scheduled Tasks & Theme Configuration  
> **Scope:** All Businesses (`all`)  
> **Source:** Internal Hermes documentation  
> **Why this business:** Every Hermes deployment needs to understand the scheduler behavior, theme customization, and visual design system for effective operation and troubleshooting.

---

---

name: hermes-theme-scheduler
description: "Documentation and reference for Hermes's visual theme system and scheduled task scheduler — covers color variables, frequency math, autonomy guardrails, and in-process polling behavior."
allowed-tools: [Read]

---

# Hermes Scheduled Tasks & Theme Configuration

## Visual Theme (Color System)

The Hermes web UI uses a CSS custom-property-based theming system with two active variants: **pro** (default) and **holo**. The root variable `--ax` (accent color) switches between them.

| Variable | Pro Mode | Holo Mode | Description |
|---|---|---|---|
| `--ax` | `rgb(127, 220, 255)` | `rgb(245, 166, 35)` | Primary accent cyan vs amber |
| `--ax-amber` | `255, 182, 77` | `255, 182, 77` | Secondary amber accent |
| `--ax-ink` | `#eafaff` | `#f3f4f7` | Light on-accent text color |
| `--ax-dim` | `rgba(160, 190, 208, .92)` | `rgba(170, 178, 192, .92)` | Subtle overlay dimming |
| `--ax-card` | `rgba(4, 9, 14, .72)` | `rgba(18, 21, 28, .8)` | Card background tint |
| `--fx-r` | `4px` | `12px` | Border radius for cards |

### Color Usage in UI

- **Text on accent**: `color: rgba(var(--ax), .8)` (header eyebrow labels)
- **Hover border**: `border-color: rgba(var(--ax), .5)` on cards, stats, guards
- **Hover shadow**: `box-shadow: 0 10px 30px -14px rgba(0, 0, 0, .6), 0 0 26px rgba(var(--ax), .12)`
- **Grid backdrop**: `linear-gradient(rgba(var(--ax), .055) 1px, transparent 1px)` — subtle cyan/amber grid animation
- **Gradient globes**: `rgb(var(--ax))` and `rgb(var(--ax-amber))` — large blurred background circles animated via `tf-drift1/2`
- **Eyebrow badges**: `radial-gradient(circle 3px at 3px 50%, #5be49b 2.5px, transparent 3.5px)` — green accent inside cyan
- **LED indicators**: `background: rgb(var(--ax))` with `tf-blink` animation on module labels
- **Primary action sweep**: `linear-gradient(100deg, transparent 30%, rgba(255, 255, 255, .28) 50%, transparent 70%)` animates across buttons
- **Ripple effect**: `background: rgba(var(--ax), .4)` — click ripple uses accent color

### Holo Mode Activation

Add `.holo` to `<html>` or `<body>` to switch to the amber/orange variant. This changes `--ax` from cyan to amber, adjusts card radii from 4px to 12px, and swaps accent colors throughout the UI.

### Motion / Animation Keyframes

All animations respect `prefers-reduced-motion` (they vanish under that media query). Core animations:

- `tf-in` / `tf-in-msg` — entrance fade/slide-up (.5s, .9s)
- `tf-sheen` — gradient sweep across cards on hover
- `tf-sweep` — light sweep across primary buttons (3.6s loop, 1.2s start delay)
- `tf-grid` — grid backdrop drift (22s linear infinite)
- `tf-drift1` / `tf-drift2` — background globe drift (18s ease-in-out alternate)
- `tf-blink` — LED blink (1.8s ease-in-out infinite)
- `tf-fade` / `tf-word` / `tf-line` — text entrance animations
- `tf-ripple` — click ripple expansion (6s forward)

### Font System

- **Body / inputs**: `IBM Plex Sans` (fallback: system-ui, Segoe UI)
- **Headers / labels**: `Chakra Petch` for page titles, `IBM Plex Mono` for code/labels
- **Strip tabs / small text**: Reduced-size `IBM Plex Sans` (10px, 12.5px, 13px)

### Theme Customization

To invent a new accent color, edit the `:root` CSS custom properties in `hermes-theme-fx.css`. The entire system cascades from `--ax` — changing it propagates to grids, borders, ribbons, ribbons, hover states, and the holo switch. To add a third variant beyond pro/holo, extend the `html.pro:not(.holo)` and `html.holo` rule blocks and add a corresponding class (e.g., `<html class="pro holo custom">`).

---

## Scheduled Tasks System

### Frequency Overview

Tasks can fire at four structured frequencies. Each task stores its `schedule` as a JSON dict with these keys:

| Key | Type | Description |
|---|---|---|
| `frequency` | `"hourly" | "daily" | "weekdays" | "weekly"` | Required. Drives the scheduling algorithm. |
| `times` | `[{"HH:MM", ...}]` | Fired at these clock times per day. Falls back to `09:00` if empty/invalid. |
| `days_of_week` | `[0..6]` | Mon=0 ... Sun=6. Used by `weekly` and `weekdays` frequencies. |
| `timezone` | IANA name | Default: `America/Chicago`. Overridable per task. |
| `window_start` / `window_end` | `YYYY-MM-DD` or `None` | Optional date window for backfill/scoped runs. |
| `window_pace` | `"catchup" | "scheduled"` | How fast to advance through the window. |
| `window_step` | `int ≥ 1` | Days per run when using a window. |
| `enabled` | `bool` | Disabled tasks are invisible to `run-due`. |

### Frequency Behavior

| Frequency | Fires When | Key Logic |
|---|---|---|
| `hourly` | Every hour at a fixed minute | `candidate = now_local.replace(minute=m, second=0, microsecond=0)` + 1h if already past |
| `daily` | Once per day at specified times | Finds the next day+time after `now_local`. Wraps weekly if needed. |
| `weekdays` | Mon–Fri at specified times | `allowed = {0,1,2,3,4}`. Scans forward up to 14 days for a matching weekday. |
| `weekly` | Specific days of week at specified times | Scans forward up to 14 days for a matching `days_of_week` entry. |

### Windowed Tasks (Date Ranges)

Tasks can be scoped to process a bounded date range one day per run:

| Parameter | Purpose |
|---|---|
| `window_start` | First day the task may process |
| `window_end` | Last day (inclusive) the task may process |
| `window_pace` | `"catchup"` → drain as fast as poller ticks; `"scheduled"` → one day per normal fire |
| `window_step` | Days to advance the cursor per run (default 1) |
| `window_cursor` | The current cursor day (set by the claim mechanism) |

**Pace: `catchup`** — After each run, `next_run_at` is reset to `now_utc`, so the poller immediately fires again and the backfill drains quickly (minutes to hours depending on volume).

**Pace: `scheduled`** — After each run, `next_run_at` advances to the same slot on the next valid day. The cursor moves forward by `window_step` days. This is the "one day per run" mode.

### Autonomy Guardrails (Safety for Unattended Runs)

Every scheduled run prepends an autonomy instruction to the agent prompt. The three levels:

| Level | Restriction |
|---|---|
| `readonly` | May ONLY read, search, analyze, report. May use `create_file` to save documents. **NO** sends, calendar edits, Drive/QuickBooks/WhatsApp writes. |
| `draft` | May read, search, analyze, report, and create **Gmail DRAFTS** only. Nothing is actually sent. All email/messages must be reviewed and sent by the user. |
| `full` | User explicitly authorized this task to act on their behalf. May perform the writes the task requires (e.g., sending the described email). Stays strictly within the task's instructions. |

These are enforced both in the prompt text AND in the tool dispatch gate — `readonly`/`draft` tasks have every send/write tool withheld automatically.

### In-Process Poller

- **Interval**: 60 seconds (configurable via `SCHEDULER_POLL_SECONDS` env var)
- **Behavior**: Calls `run_due(limit=25)` which fetches due tasks from the DB and executes each via `execute_and_record`
- **Idempotent**: `start_background_poller()` is a no-op if already running (guarded by `_poller_started` threading.Event)
- **Vercel disabled**: On Vercel, the in-process thread wouldn't survive between invocations, so `scheduler_inprocess()` returns `false` and the external cron at `vercel.json` hits `/api/scheduled-tasks/run-due` instead
- **Auto-start**: Enabled everywhere except Vercel. Can be forced with `SCHEDULER_INPROCESS=true`

### Cron-Triggered Run (`/api/scheduled-tasks/run-due`)

- **Auth**: Optional bearer token via `SCHEDULER_SECRET` env var. If set, the request must include `Authorization: Bearer <secret>` or `?token=<secret>`.
- **Idempotent**: Safe to hit multiple times per cron interval — already-claimed tasks are skipped.
- **Atomic claim**: Before running each task, `next_run_at` is advanced atomically (via `claim_due` / `claim_due_window`), preventing the same task from being fired by multiple concurrent pollers.
- **Return**: `{ ran: N, skipped: M, reaped: X, results: [...] }`

### Run Lifecycle (One Task Fire)

1. **Due query**: `repo.due(limit=limit)` finds tasks where `next_run_at <= now`
2. **Claim**: `repo.claim_due(task_id, next_run)` atomically marks the task as "running" and computes the next `next_run_at`
3. **Execute**: `execute_and_record(task, trigger="schedule")` runs the agent turn
4. **Finish**: `repo.finish_run(run_id, task_id, status, reply, tool_calls, set_next)` persists the outcome and (for scheduled) rolls `next_run_at` forward
5. **Notify**: `notify.deliver_run_result(task, run_id, result)` sends results to any "notify to" addresses + the owner (daily attention report)

**Never raises**: All exceptions are caught and recorded as `status="error"` runs, so one poison task never stalls the entire scheduler.

### Manual "Run Now"

Via `POST /api/scheduled-tasks/{id}/run` — does **not** advance the scheduled `next_run_at` or the date window cursor. Useful for testing or kicking off a one-off run without disturbing the regular schedule.

### Skip Reasons

A task may be skipped (not executed) with these recorded reasons:

- `already claimed or not due` — another poller grabbed it first
- `already claimed or window done` — window backfill is complete
- `Apps access is off` — the global apps switch is off; tasks were written for their tools
- `error` — agent threw an exception; recorded as status="error" but schedule keeps advancing

---

## Integration & Troubleshooting

### Adding a New Task Type

1. **Define the schedule** in the DB (frequency, times, days_of_week, timezone)
2. **Set autonomy level** (readonly recommended for unattended runs)
3. **Optional**: Add date window if you need backfill behavior
4. **Optional**: Add `allowed_apps` to restrict which tools the task may use
5. **Test**: Use `POST /api/scheduled-tasks/{id}/run` for a manual fire, then check the run history

### Common Issues

| Symptom | Likely Cause | Fix |
|---|---|---|
| Task never fires | `enabled: false` in DB | Set enabled=true via UI or API |
| Task fires at wrong time | Wrong timezone config | Check `timezone` field; defaults to `America/Chicago` |
| Same task fires twice | Clock skew between pollers | Ensure only one poller runs (Vercel uses external cron) |
| Task skipped every run | `SCHEDULER_SECRET` mismatch | If using secret, include it in the cron call; or leave blank for dev |
| Agent refuses writes | `autonomy: readonly` but task needs writes | Change to `draft` (Gmail drafts) or `full` (explicit authorization) |
| Backfill seems too slow | `window_pace: scheduled` instead of `catchup` | Set `window_pace: catchup` and `window_step: 1` for fastest drain |
| Colored borders not matching design | Wrong `--ax` value | Inspect computed CSS; ensure `:root` variables are set correctly |

### Reading the Current Config

- **Theme variables**: Inspect `getComputedStyle(document.documentElement)` in the browser dev tools — look for `--ax`, `--ax-ink`, `--ax-card`
- **Scheduler state**: `GET /api/scheduled-tasks` lists all tasks with their current `next_run_at`, `enabled`, frequency, and window status
- **Poller status**: Check server logs for `"In-process scheduler started (every Ns)."` at startup

---