# PARE — Personal Autonomous Research Engine

PARE turns a plain-language research request into a reviewed, human-approved plan. It then
runs the plan (search → read → extract → verify) and delivers results where every value
links to its source. Product spec: `docs/PRD.md`. Current progress: `DEVELOPMENT_STATUS.md`.

**Where things stand:** foundation, AI providers, research planner, and plan review +
approval are done (`DEVELOPMENT_STATUS.md` phases 1–4). Runs execute in an ARQ worker
(`task_runs`, migration 0007) and gather sources: SearXNG search, then safe page reading
(`app/search`, `app/fetch`) into `captured_sources` with citation ids (migration 0008).
They then extract field values (verbatim-quote checked) and write a report that passes the
Citation Guard (migration 0009). The Execution API (`app/api/v1/routes/runs.py`) starts
runs, reads status, sources, claims and the report, and streams live status over SSE.
Recurring schedules are queued by the worker's `sweep` (`app/services/schedule_service.py`,
migration 0010). The web app starts runs, sets schedules and shows a live run view
(`apps/web/features/runs`): SSE step progress, sources, claims and the guarded report with
clickable `[Sn]` citations, rendered by a small safe Markdown renderer (no raw HTML).
Runs can be cancelled (`POST /runs/{id}/cancel`): the worker polls for it and interrupts the
step in progress, and every worker write refuses a cancelled run (`RunCancelledError`). The
Browser Manager page reads `GET /browser/status` (worker health from ARQ's Redis key, fetch
settings, the user's own domain cooldowns and recent source outcomes; migration 0011). Reports use one layout (`report-v2`): the
model writes the executive summary and key findings, and `app/domain/report_layout.py` adds
the comparison table, gaps and Sources. `GET /runs/{id}/report/export` returns PDF
(reportlab), Word (python-docx), CSV, Markdown or JSON (`app/export/`,
`report_export_service.py`). The web app's New Research page is one prompt, the task page
shows a Plan Summary Card with Approve & Run Now, and schedules use presets
(`features/runs/schedule-presets.ts`). The theme is monochrome; motion uses GSAP through
`lib/motion.ts` (skipped with reduced motion and in tests). Sprint B: reports are `report-v3` ("Key takeaways"
state patterns across entities, not table rows). Completed reports take follow-up
questions (`GET /runs/{id}/messages`, `POST /runs/{id}/ask`, `app/services/followup_service.py`,
migration 0012 `report_messages`, append-only with a trigger backstop). The answers use only
that run's sources and pass the Citation Guard. `PUT /tasks/{id}/project` files a task in
a project in any status. The web sidebar (`components/layout/sidebar.tsx`) shows New
Research, Projects and Recent Research. Sprint C: the sidebar renames and deletes tasks
(`PUT /tasks/{id}/title`, any status) and projects (deleting a project moves its tasks to
Recent Research). Schedules pause and resume (`POST /tasks/{id}/schedule/pause|resume`,
migration 0013 `schedule_paused_at`; resume restarts the interval from now). The run view has a
run-history switcher and a "Changes since previous run" card (`GET /runs/{id}/changes`):
`app/domain/run_diff.py` computes the diff between two completed runs, and an optional AI
summary (`changes-v1`) cites `[Sn]` (latest run) and `[Pn]` (previous run) and passes
`check_change_summary`; migration 0014 `run_changes` re-checks it in a trigger. Production
HTTPS deploy: `docker-compose.prod.yml` + `Caddyfile` (`docs/DEPLOY.md`).

## Stack (as built)

| Area | Choice |
|---|---|
| Backend | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2 (sync), Alembic, psycopg 3 — `apps/api` |
| Database | PostgreSQL 16 (compose). Real JSONB, enums, triggers and locks are used: never SQLite |
| Frontend | Next.js 16 (App Router), React 19, TypeScript strict, Tailwind 4, TanStack Query, Vitest — `apps/web` |
| Auth | Local accounts, bcrypt, JWT in an HttpOnly cookie, CSRF header, password reset over SMTP |
| AI gateway | LiteLLM Python SDK (as a library, not the proxy), behind PARE's `ModelRouter` (`app/ai/`) |
| Containers | `docker-compose.yml` (postgres, api, web; ports bound to 127.0.0.1), plus `docker-compose.dev.yml` for hot reload |

Next.js 16 differs from older versions: read `apps/web/AGENTS.md` and the docs in
`node_modules/next/dist/docs/` before changing web code.

### Backend layout (`apps/api/app`)
`api/v1/routes` (thin HTTP) → `services` (transactions, use cases) → `domain` (pure rules:
plan validation, lifecycle, diff) and `repositories`/`models` (ORM). `core` holds config,
crypto, errors, logging, rate limits and email. `ai` holds `ModelRouter`, the LiteLLM
adapters and usage recording. Errors are `AppError` subclasses with a stable `code`, and
the web app reads those codes.

## Architecture decisions for the next phases

These supersede the PRD where they differ (the PRD specifies Temporal and has no Redis).

1. **Background jobs: Redis + ARQ.** Long work (search, fetching, extraction, reports)
   runs in ARQ workers, never in API request handlers. Redis is the queue. PostgreSQL stays
   the source of truth for job and execution state, so a lost Redis queue must be
   recoverable from the database (`run_service.recover_runs` / `runs_needing_enqueue`,
   called by the worker's `sweep` cron). Retries and attempts live in `task_runs`, not in ARQ
   (`max_tries = 1`). Job functions are in `app/jobs/`, and the worker entry point is
   `arq app.worker.WorkerSettings`.
2. **Search and reading.** Web search uses a self-hosted **SearXNG** container (JSON API;
   a separate, unmodified service because of its AGPL licence). Deep reading uses headless
   **Playwright** (Chromium) to render pages, then **trafilatura** to extract the main
   text. Fetching must respect robots.txt, per-domain rate limits and an SSRF guard (block
   private and loopback addresses, including redirects and subresources). Never bypass
   CAPTCHAs, paywalls or login walls.
   Built in `app/search/searxng.py` and `app/fetch/` (`url_safety`, `robots`, `rate_limit`
   in PostgreSQL, `browser`, `extract`, `fetcher`). Blocked pages are recorded as `blocked`
   and never retried. Known gap: Chromium resolves DNS again after the guard's check (DNS
   rebinding); closing it needs an egress proxy.
3. **User AI keys (BYOK).** Keys are stored encrypted with the existing **AES-256-GCM
   envelope encryption** (`app/core/crypto.py`). Each secret has its own data key, wrapped
   by `SECRETS_MASTER_KEY` and bound to its row and owner. Keys are never logged, returned
   by the API or sent to the browser. Every model call goes through `ModelRouter`/LiteLLM
   with the user's key. The LLM is used for **research planning and report formatting**.
   **Extraction (decided 2026-12-09): AI + verbatim quote.** The `extractor` role proposes
   each field value together with a quote from the page. Code keeps the value only if the
   quote appears word for word in that captured source's `extracted_text` and the value
   appears in the quote; otherwise the value is stored as unsupported. A value is never
   kept on the model's word alone. Built in `app/domain/quote_check.py` (NFKC and
   whitespace normalised; the quote must match case-sensitively, the value
   case-insensitively). Claims are stored in `extracted_claims`. Keep the `researcher` and
   `verifier` roles until near-duplicate tie-breaking is decided.
4. **Sources and citations.** Every fetched source is saved in PostgreSQL in a
   `captured_sources` table (URL, final URL, fetch time, method, content hash, extracted
   text). Within a research run it gets a stable citation ID: `[S1]`, `[S2]`, … Reports cite
   only these IDs. A **Citation Guard** runs before any report is saved: every `[Sn]` must
   resolve to a captured source of that run, and every link in the report must match a
   captured source URL. Otherwise the report is rejected, never silently fixed or saved.
   Built in `app/domain/citation_guard.py` (also rejects malformed ids, links to anything
   not captured, and non-http links). The report writer (`summarizer` role) gets one retry
   with the violations; then the run fails with `REPORT_REJECTED`. PARE writes the Sources
   section itself. A `reports` insert trigger re-checks ids and URLs as a backstop, so any
   change to the guard must keep the trigger (migration 0009) consistent.
5. **Every backend change ships with an Alembic migration and PostgreSQL pytest tests.**
   Migrations go in `apps/api/alembic/versions/` (`YYYYMMDD_NNNN_name.py`, next is `0015`),
   with a working `downgrade`. Tests run against a real PostgreSQL database, never SQLite
   and never the user's Supabase or production database.

## Commands

```bash
# API (from apps/api, venv in .venv)
alembic upgrade head
uvicorn app.main:app --reload --port 8000
TEST_DATABASE_URL=postgresql+psycopg://pare@127.0.0.1:54329/pare_test pytest -q   # local test cluster
ruff check . && ruff format --check .

# Web (from apps/web)
npm run dev
npm run typecheck && npm run lint && npm test && npm run build

# Stub LLM for manual testing without keys (planner route builds a plan from the task)
python tools/stub-llm/stub_llm.py
```

## Rules for working in this repo

- **Don't push without explicit permission.** Commit in small, logical commits.
- Never write real credentials (API keys, SMTP passwords, `.env` values) into files, and
  don't commit `.env` or anything in `.tmp/`.
- Approved plan versions are immutable (DB triggers). New behaviour creates new versions;
  it never edits old ones.
- Text from users, web pages or models is untrusted data. Prompts wrap it in random
  `<<<UNTRUSTED_…>>>` markers (see `app/services/planner_prompt.py`). Bump the prompt
  version whenever prompt wording changes.
- When behaviour changes, update the matching doc (`docs/*.md`, `DEVELOPMENT_STATUS.md`)
  and add a row to the PRD change log.
