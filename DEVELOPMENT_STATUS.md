# PARE — Development Status

_Last updated: 2026-12-10_

| Phase (PRD §26) | Status |
|---|---|
| 1. Foundation (base application) | **Done** — committed as the recovery point `39e8cb3` |
| 2. AI provider management | **Done** (Development Prompt 02 applied 2026-11-26), with open verification items below |
| 3. Research planning (AI Research Planner) | **Done** (Development Prompt 03), with open verification items below |
| 4. Plan review & human approval | **Done** (Development Prompt 04) |
| 5. Search provider integration & source discovery | **In progress**: search, safe reading, captured sources, extraction, guarded reports, the Execution API and recurring schedules are built (below); the web UI for runs, schedules and reports, run cancellation, the Browser Manager status page, the standard report layout and report exports are built, and follow-up questions on reports (Sprint B) |
| 6–7 | Not started |

---

## Sprint B — clean report view, follow-up Q&A, sidebar (migration 0012, 2026-12-10)

### What was built
- **report-v3** (`report_prompt.py`, `report_layout.py`, `jobs/runs.py`): the model returns
  `key_takeaways` (the old `key_findings` name still parses). The prompt is told the entity
  count and whether the comparison table is shown. If it is, the takeaways must state
  patterns across entities, not repeat single rows. The heading is now "Key takeaways". An
  uncited takeaway still costs the one retry. Saved v1 and v2 reports are unchanged.
- **Follow-up Q&A**: `GET /runs/{id}/messages` and `POST /runs/{id}/ask`
  (`followup_service.py`, `followup_prompt.py`, prompt `followup-v1`).
  - Only the owner can use them, and only on a completed report; otherwise 404, or 409
    `REPORT_NOT_READY`.
  - The answer uses the `summarizer` role and runs in the request. It is built only from
    this run's report, verified values (at most 300) and keyword-selected source excerpts
    (at most 8 × 3,000 characters, 24,000 in total), plus the last 6 messages, all inside
    one untrusted block.
  - Every answer goes through the Citation Guard before it is saved. It gets one retry
    with the violations; if that fails too, the API returns 422 `ANSWER_REJECTED` and
    saves nothing. An answer the sources can't support may have no citations; the UI marks
    it "Not found in this run's sources".
  - A thread holds at most 100 messages (409 `THREAD_FULL`), and asking is rate-limited
    by `FOLLOWUP_RATE_LIMIT_PER_MINUTE` (default 10).
- **Migration `0012`** adds the `report_messages` table. Its insert trigger re-checks the
  owner, the cited numbers, the `[Sn]` ids and the links against the run's captured
  sources. The table is append-only: UPDATE is refused. The next migration is `0013`.
- **`PUT /tasks/{id}/project`** files a task in a project, or in none, in any status. It
  checks that the project belongs to the user and writes the audit event `task.moved`.
- **Web**:
  - `components/layout/sidebar.tsx` replaces the page list. From the top: New Research;
    collapsible Projects with up to 8 tasks each and a "View all" link; Recent Research,
    the 20 newest tasks that are not in a project; then the app's pages. Collapse state
    is kept in localStorage.
  - Move to project works from a sidebar row's menu and from the task page's ⋯ menu.
  - A completed run shows one "Completed in … · N sources · N verified values" pill that
    expands to the steps, so the report comes first. Other statuses keep the two-column
    view.
  - The follow-up thread sits under the report. Enter sends and Shift+Enter adds a new
    line; the question shows straight away while the answer loads. Errors appear in the
    thread, with a link to AI Providers when no model is set. `[Sn]` in an answer opens
    the source.

### Verification
- pytest on PostgreSQL: the full suite; new `test_report_followup.py` (20 tests),
  `test_task_move.py` (4) and the 0012 migration round trip.
- ruff: clean.
- Web: typecheck, lint and build pass; Vitest 155/155, including new sidebar and
  report-thread tests.
- Browser (stub LLM, local test database):
  - the sidebar shows projects and recent research;
  - moving a task puts it under its project (PUT → 200);
  - a finished run shows the pill, and the v3 report shows "Key takeaways";
  - a follow-up returned a cited answer (`/ask` → 200), and its `[S1]` opened and
    highlighted the source;
  - light and dark themes checked; no console errors.

---

## Sprint A — simpler research flow, standard reports, exports (2026-12-10)

No database change (no migration).

### What was built
- **Standard report layout (`report-v2`).** The `summarizer` model now returns only
  structured parts (`title`, `executive_summary`, 1–20 `key_findings`, each ending in its
  `[Sn]`). PARE assembles the body in a fixed order (`app/domain/report_layout.py`):
  Executive summary, Key findings, a Comparison table (built by PARE from verified values,
  only for two or more entities), Gaps and unsupported claims (fields nobody had, fields
  missing per entity, how many values failed the quote check), then Sources. Every model
  and provider gives the same shape. Text going into the table and gaps is neutralised
  (schemes and `www.` stripped, brackets removed, Markdown escaped) so it can't form links
  or fake citations. A finding without an `[Sn]` is a new `UNCITED_FINDING` violation and
  gets the one retry. The Citation Guard checks the whole assembled body. Old `report-v1`
  reports are unchanged.
- **Exports: `GET /api/v1/runs/{id}/report/export?format=pdf|docx|csv|md|json`.**
  - Owner only (404); `404 REPORT_NOT_READY` without a report; 422 for another format.
  - Filename `pare-report-<title slug>-<date>.<ext>`, plain ASCII plus an RFC 5987
    `filename*`; `Cache-Control: no-store` and `nosniff`. CORS exposes
    `Content-Disposition` so the web app can read the name.
  - PDF with reportlab (all text HTML-escaped; http(s) links only; tables repeat their
    header row; footer "PARE report · date · page N"). Font: `PDF_FONT_PATH`, then DejaVu
    Sans (installed in the API image), then Arial, then reportlab's built-in font.
  - Word with python-docx (headings, lists, real tables, clickable source links).
  - CSV of verified values with a BOM, and cells starting with `= + - @`, tab or CR
    prefixed with `'` (formula injection).
  - Markdown as stored; JSON (`format: "pare-report"`, version 1) with the report, cited
    sources and verified values.
- **Web — Apple/Gemini-style monochrome theme.** Pure greys in light and dark (only
  destructive keeps a restrained red), hairline borders, frosted glass on the header,
  menus and dialogs, soft halo rings on the focused prompt and primary buttons. GSAP
  (`lib/motion.ts`) adds short stagger-ins and entrances inside `gsap.context()` with
  cleanup; it does nothing with reduced motion, during server rendering or in tests.
- **Web — New Research** is one prompt ("What do you want to research?") with a Run once /
  On a schedule toggle and the title, project, notes and planning hints under a collapsed
  Advanced options. Submitting opens the task and generates the plan automatically.
- **Web — Plan Summary Card** on the task page: goal, entities, fields, estimated time and
  cost, and **Approve & Run Now**. After a confirmation that lists the plan's limits it
  starts the review if needed, approves the exact version, saves the schedule (if
  repeating), starts the run and opens the live run view. If a later step fails, it says
  the plan is approved. The full plan sits under "View full technical plan".
- **Web — schedule presets:** Every hour, Every 6 hours, Daily, Weekly or Custom
  (minutes/hours/days), and 10 runs, 30 runs, Keep running or Custom. The API still takes
  `interval_minutes` / `max_runs`.
- **Web — Export menu** in the Report tab (PDF, Word, CSV, Markdown, JSON).

### Verification performed
- API: `ruff check` and `ruff format --check` clean; full suite alone on `pare_test`:
  734 passed, 18 skipped (live provider checks). New: `tests/test_report_layout.py` (10)
  and `tests/test_report_export.py` (24: every format, escaping, formula neutralising,
  filenames, owner-only, not ready, bad format, signed out); `test_run_reports.py` moved to
  the v2 draft.
- Web: `npm run typecheck`, `lint`, `test` and `build` pass, 142 tests (new: schedule
  presets, New Research, Plan Summary Card, Export menu, auto plan generation).
- Browser pane (web :3010, API :8010 on the local `pare_dev` database, generated test
  account, stub LLM for planner, extractor and summarizer): a request typed on New
  Research with "Every 6 hours / 10 runs" produced a plan automatically; Approve & Run
  landed in the live run view and the task showed "Every 6 hours · next run …"; the run
  (executed inline, fake search) completed with a v2 report. All five exports downloaded
  with the right type and filename, and their contents had the five sections, the Word
  table, 12 CSV/JSON values and an embedded font. Checked in light and dark mode.
- Two bugs found in the browser and fixed: Approve & Run failed with "Start the review of
  this version before approving it" (it now starts the review first; the test fake
  enforces the rule), and frosted glass had no blur because the CSS optimiser kept only
  `-webkit-backdrop-filter` (the standard property now comes last).

### Not yet verified
- Reduced motion in a real browser (the pane can't emulate it). The motion helpers return
  early when `prefers-reduced-motion: reduce` matches.
- Exports of reports in scripts DejaVu and Arial don't cover (CJK shows as boxes in PDF).
- Under Git Bash on this machine, `npm run <script>` sometimes exits 1 with no output even
  when the tool itself succeeds; the same scripts pass from PowerShell.

---

## Run cancellation and the Browser Manager (migration 0011, 2026-12-10)

### What was built
- **`POST /api/v1/runs/{id}/cancel`** (`run_service.cancel_run`): owner only (404
  otherwise). A queued or running run becomes `cancelled` (lease cleared, `finished_at` set)
  and its task moves to `cancelled`, with the audit event `run.cancelled`. Cancelling twice
  is a no-op; a completed or failed run gives `409 RUN_NOT_CANCELLABLE`. Redis is not
  touched: a queued job message later finds the run cancelled and returns `skipped`.
- **The worker stops promptly.** `_keep_lease` reads the run's status every
  `RUN_CANCEL_CHECK_SECONDS` (default 2 s; heartbeats keep their lease/3 interval). On a
  cancel it cancels the asyncio task running the steps, so a page load or AI wait is
  interrupted (the browser context closes in its `finally`). Every worker write goes
  through `lock_owned_run`, which now raises `RunCancelledError` (a `LeaseLostError`) for a
  cancelled run, so nothing is saved after a cancel. `execute_run` returns `"cancelled"`.
- **Task lifecycle:** `cancelled → queued` is now allowed and `cancelled` is re-runnable,
  so Run now / Run again work after a cancel. A cancelled scheduled run counts toward
  `max_runs`, and cancelling a run never stops the task's schedule.
- **`GET /api/v1/browser/status?window_hours=1..168`** (`browser_status_service`):
  - worker health from ARQ's Redis health-check key (`WorkerSettings.health_check_interval`
    = `WORKER_HEALTH_CHECK_SECONDS`, default 30 s; 2 s timeout, no retries; `online`,
    `offline` or `unknown`, never an error);
  - the user's queued and running runs;
  - read-only fetch and worker settings;
  - domain cooldowns, **only for domains the user's own runs fetched** in the window
    (`domain_rate_limits` is shared by all accounts);
  - recent source outcomes by registrable domain (the rate limiter's `domain_key`),
    newest 5,000 rows, with `truncated`. Domains and counts only: no URLs or page text.
- **Migration `0011`:** index `ix_captured_sources_owner_fetched_at` for the window query.
  No `domain` column: captured sources are immutable, so old rows couldn't be backfilled.
- **Web:** a **Cancel run** button (with confirmation) in the run view while a run is
  queued or running; the step it stopped in is marked, with "Cancelled by you". The
  **Browser Manager** page replaces the placeholder: worker card, site cooldowns with a
  live countdown, recent sources by site (24 h / 7 days, blocked and robots.txt counts
  highlighted) and the fetch settings in plain words.

### Verification performed
- API: `ruff check` and `ruff format --check` clean; full suite alone on `pare_test`:
  699 passed, 18 skipped (live provider checks), 1 failed: the real-HTTP SSE test's
  absolute "first event within 1.5 s" check (1.75 s) on a heavily loaded machine. It
  passed 3 of 3 alone; it now asserts the first event arrives at least 1 s before the
  stream closes (still proves no buffering) and passes. (An earlier attempt hit 700
  connection timeouts because the local PostgreSQL cluster had stopped during a Windows
  sign-out; it was restarted with `pg_ctl`.)
  New: `tests/test_run_cancel.py` (9: queued and running cancels, every worker write
  refused, a worker interrupted mid-fetch within the check interval with nothing saved
  after, idempotency, 409, owner-only and CSRF, scheduled-run counting, the SSE stream's
  final snapshot), `tests/test_browser_status.py` (9: own-domain-only cooldowns and stats,
  eTLD+1 grouping, window and cap, no URLs or text, worker online/offline/unknown) and the
  0011 migration round trip.
- Web: `npm run typecheck && npm run lint && npm test && npm run build` pass, 116 tests
  (15 new: cancel flow, cancelled step state, Browser Manager cards, countdown, window
  switch, empty and error states).
- Browser pane (web :3010, API :8010 on the local `pare_dev` database, generated test
  account): a run executed by an inline worker with a slow fake fetcher was cancelled from
  the UI while reading pages. The worker logged "run cancelled; stopped" 1.7 s later, the
  last source was saved before the cancel, the task became `cancelled`, and the view showed
  the stopped step. Browser Manager showed worker "Unknown" (no Redis here), 11 captured
  pages grouped under `example.com`, and the settings.

### Not yet verified
- Worker "online" against a real ARQ worker and Redis, and live cooldowns from real fetches
  (the test fetcher bypasses the rate limiter). Both are covered by the pytest fakes.

## Web UI for runs, schedules and reports (2026-12-10)

### What was built
- **Task page — Runs card** (`features/runs/run-controls.tsx`), shown above the plan:
  **Run now** (disabled with a reason while a run is queued or running, or before a plan is
  approved; `TASK_NOT_ELIGIBLE` reasons and `RUN_ALREADY_ACTIVE` with a link to the active run
  are shown inline), the latest five runs with links, and the **Schedule** form (every N
  minutes, at least 15; optional "stop after N runs"), which shows the next run and
  `runs_completed of max_runs` once set, with Change and Stop (confirmed).
- **Live run view** `/research/[id]/runs/[runId]` (`features/runs/run-view.tsx`): two columns.
  - Left: the six steps (done / current / failed / pending), status, connection state,
    attempt, times, stop reason, plain-language error, and source and claim counts.
  - Right, in tabs: **Report** (with a Citation Guard note), **Sources** (citation id, title,
    host link, status and reason; Load more), **Claims** (Verified / Unsupported / All, the
    quote, its `[Sn]` and the unsupported reason). Clicking any `[Sn]` opens Sources, scrolls
    to that source and highlights it. **Run again** once the run has finished.
- **Live status** (`useRunEvents` in `features/runs/hooks.ts`): `EventSource` with
  credentials on `GET /runs/{id}/events`. Each `run` event is written to the query cache;
  sources, claims and the report are refetched as the run moves. It reconnects after the
  server's time limit, falls back to polling every 5 s after three stream errors, and closes
  on a finished run and on unmount (freeing the server's stream slot).
- **Safe report renderer** (`features/runs/report-markdown.tsx`): headings, paragraphs,
  lists, emphasis, inline code, fenced code, rules, **tables** (alignment, ragged rows padded
  or trimmed, `\|` escapes) and **blockquotes** (nested up to three levels), all as React
  elements — no `dangerouslySetInnerHTML`. Links only for `http(s)`, opened with
  `rel="noopener noreferrer nofollow"`. `[Sn]` is a button only when the report cites it.

### Verification performed
- `npm run typecheck && npm run lint && npm test && npm run build`: all pass, 101 tests
  (36 new for runs: renderer incl. tables, blockquotes and injection; SSE with a fake
  `EventSource`; run controls and schedule; the run view). The existing plan-review test that
  types a whole title got a 20 s timeout: it passed alone but hit the 5 s default under the
  full parallel suite.
- In the browser pane (web on :3010, API on :8010 against the local `pare_dev` database, a
  generated test account): Run now queued a run; the live view connected ("Live") while it
  was queued; the run was then executed inline with the test fakes (no Redis, SearXNG or
  worker here) and the page moved to Completed over SSE without a reload; the report
  rendered; `[S1]` jumped to and highlighted its source; the claims filter worked; a schedule
  was set (30 min, 2 runs) and stopped through the confirmation dialog (PUT and DELETE 200).
  No console errors besides the 401 before signing in.

### Not yet verified
- Watching intermediate steps advance live against a real worker, SearXNG and Redis (the
  inline run here finished between two polls). The step-by-step updates are covered by the
  `EventSource` tests.

## Execution API and recurring schedules (migration 0010, 2026-12-10)

**What was built**
- Migration `0010`:
  - `research_tasks.max_runs` (≥ 1, optional).
  - `research_tasks.runs_completed`: counts scheduled runs that ended, completed or failed.
    Manual runs and retries don't count.
  - A partial index on `next_run_at`.
- **Execution API** (`app/api/v1/routes/runs.py`), all owner-scoped (another user's run is
  404):
  - `POST /tasks/{id}/runs` returns 202. It queues the run and sends the job. If Redis is down
    it still returns 202, and the sweeper sends the job later; the send fails fast (no arq
    retries). It is rate limited per user, and returns 409 `RUN_ALREADY_ACTIVE` or
    `TASK_NOT_ELIGIBLE`.
  - Reads: `GET /tasks/{id}/runs`, `GET /runs/{id}`, `GET /runs/{id}/sources` (no page text),
    `GET /runs/{id}/claims?status=`, `GET /runs/{id}/report` (404 `REPORT_NOT_READY` until a
    guarded report exists).
  - The raw checkpoint, lease and worker ids are never returned.
- **Live status:** `GET /runs/{id}/events` (SSE).
  - It polls the run row about once a second on short sessions of its own; the request's DB
    connection is given back before streaming.
  - It sends a `run` event whenever status, step, attempt or checkpoint changes, plus a ping
    every 15 s.
  - It ends on a terminal state, a client disconnect, or after 30 min with a `timeout` event.
  - At most 5 streams per user (429 `TOO_MANY_STREAMS`). The slot is released in `finally`
    blocks, both in the generator and in the response, so a disconnect, timeout,
    cancellation, error, or a body that never started can't leak a slot.
- **Schedules:**
  - `PUT /tasks/{id}/schedule` takes `{interval_minutes ≥ 15, max_runs?, start_at?}` and needs
    a runnable approved plan. `DELETE` clears the schedule. `TaskOut` shows the schedule
    fields.
  - The worker's `sweep` order is: recover lost runs → queue due schedules → send job messages.
    Each due task is handled in its own transaction under `FOR UPDATE SKIP LOCKED`.
  - Runs never stack: a slot with an active run is skipped. After downtime only one run is
    queued, and `next_run_at` jumps to the next slot on the grid.
  - The schedule stops at `max_runs`, or when the task can't run (for example, a revoked
    approval). Each stop is recorded as an `audit_events` row (`task.schedule_stopped`).
- New settings: `RUN_START_RATE_LIMIT_PER_MINUTE`, `RUN_EVENTS_POLL_SECONDS`,
  `RUN_EVENTS_HEARTBEAT_SECONDS`, `RUN_EVENTS_MAX_SECONDS`, `RUN_EVENTS_MAX_STREAMS_PER_USER`,
  `SCHEDULE_BATCH_SIZE`.

**Verification performed:** `ruff check` and `ruff format --check` are clean. The full API suite ran alone on the local `pare_test` cluster with `PARE_BROWSER_TESTS=1`: 682 passed, 18 skipped (live provider checks). This includes the 0010 upgrade → downgrade → upgrade round trip; the schedule sweeper, including four concurrent sweeps queueing exactly one run; the stream-slot release on timeout, disconnect, early close, cancellation, error and a body that never started; and an SSE test over real HTTP (uvicorn), where the first event arrived while the stream was still open. Web `npm run typecheck` passes with the new optional task fields.

**Not yet verified:** a full live run started from the API needs Redis and SearXNG (no Docker
on this machine). The tests use a fake job sender and run the worker function directly.

**Known limitations:**
- There is no API to cancel or pause a run.
- Schedules are interval-only (no cron expressions or time zones).
- The SSE stream limit is per API process, not global.

---

## Extraction, reports and the Citation Guard (migration 0009, 2026-12-10)

**What was built**
- Migration `0009`:
  - `source_extractions`: one row per captured source the extractor processed. This makes
    the step idempotent: no source is sent to the AI twice.
  - `extracted_claims`: every proposed value with its quote, `supported` / `unsupported`
    and a reason.
  - `reports`: only reports that passed the guard; one per run.
  - All three are immutable. A `reports` insert trigger re-checks `[Sn]` ids and http(s)
    URLs against the run's captured sources.
- `app/domain/quote_check.py`: a value is supported only if its quote is verbatim in the
  captured text (NFKC and whitespace normalised, case-sensitive) and the value is in the
  quote (case-insensitive). Reasons: `QUOTE_NOT_IN_SOURCE`, `VALUE_NOT_IN_QUOTE`,
  `UNKNOWN_FIELD` (only the plan's `data_fields`), `EMPTY_VALUE`, `EMPTY_QUOTE`.
- `app/domain/citation_guard.py`: rejects unresolved or malformed citation ids, links to
  anything not captured, `javascript:` / `data:` / relative links, and a report with
  findings but no citations. It never fixes anything.
- Prompts `extractor-v1` and `report-v1`. Page text and findings are wrapped in random
  `<<<UNTRUSTED_…>>>` markers (`app/ai/untrusted.py`). The report writer may cite only
  `[Sn]` and writes no links; PARE adds the Sources section, with page titles stripped of
  links and brackets.
- `app/jobs/runs.py`: steps `search → fetch → extract → format → verify → finish`.
  - Extract stops at the plan's AI budget or time limit. An unusable reply marks only that
    source `failed`.
  - A rejected report draft gets one retry with the violations; if it fails again the run
    fails with `REPORT_REJECTED` (not retried). Rejected drafts are never stored.
  - When nothing was verified, PARE writes a "no findings" report itself, without an AI
    call.
  - With no AI configured the run fails with `AI_NOT_CONFIGURED` (not retried).
- stub-llm: `/extractor/v1` and `/report/v1` routes for manual end-to-end checks.
- New settings: `EXTRACT_MAX_SOURCE_CHARS`, `EXTRACT_MAX_OUTPUT_TOKENS`,
  `REPORT_MAX_OUTPUT_TOKENS`, `REPORT_MAX_FORMAT_ATTEMPTS`, `AI_STEP_TIMEOUT_SECONDS`.

**Verification performed:** `ruff check` and `ruff format --check` are clean. The full API suite ran alone on the local `pare_test` cluster with `PARE_BROWSER_TESTS=1`: 643 passed, 18 skipped (live provider checks). This includes the 0009 upgrade → downgrade → upgrade round trip, the DB trigger cases shared with the Python guard, and the stub-llm extractor reply passing the real quote check.

**Not yet verified:** a manual run with the stub-llm routes needs SearXNG, and Docker isn't
available on this machine, so no end-to-end run against a live search was done. A real
model's extraction quality is untested.

**Known limitations:**
- `entity_name` is the model's label and isn't checked against the page.
- Values from the plan's `suggested_fields` aren't extracted.
- No near-duplicate merging or cross-source verification yet.
- No API endpoint or UI for reports.

---

## Search, safe reading and captured sources (migration 0008, 2026-12-09)

**Decision recorded:** field extraction will use the AI `extractor` role, and a value is
kept only if its quote appears word for word in the captured source's text (CLAUDE.md
item 3). Extraction itself is not built yet.

**What was built**
- `app/search/searxng.py`: SearXNG JSON client. Result URLs are normalised (host case,
  default port, fragment, tracking parameters), kept only if http(s), and de-duplicated.
  A timeout, non-200 reply or bad JSON fails the step, so the run retries.
- `app/fetch/`:
  - `url_safety`: SSRF guard. Only http(s), no credentials, ports 80/443 by default, and
    every resolved address must be public: no loopback, private, link-local/metadata,
    CGNAT, multicast or reserved addresses, including IPv6 wrappings of them.
  - `robots`: robots.txt via protego, cached per origin. 4xx allows all; 5xx, unreachable
    or an unsafe redirect disallows all. `Crawl-delay` is honoured.
  - `rate_limit`: per registrable domain (eTLD+1, tldextract's bundled list), shared by
    all workers through the `domain_rate_limits` table. Default 2 s per domain.
  - `browser`: Playwright Chromium. Fresh context per page; downloads, service workers,
    WebSockets, images, media and fonts are blocked. Every request is checked, and redirect
    targets are checked before the browser follows them. Size and time limits apply.
  - `extract`: trafilatura main text and title, SHA-256 hash. Login walls, CAPTCHAs and
    401/403/407/429 pages are recorded as `blocked`, never bypassed.
- Migration `0008`:
  - `captured_sources`: one row per URL a run tried, with status and reason. Captured pages
    get a citation number (`[S1]`, `[S2]`, … in capture order).
  - Database checks: unique per run (URL, citation number); a citation number, text and
    hash exist only for captured pages. A trigger makes rows immutable.
  - `domain_rate_limits` table.
- `app/jobs/runs.py`: steps `search → fetch → finish`.
  - Queries come from the approved plan, with its hash re-checked. Per-entity templates
    like `{company_name} …` wait for a later phase.
  - The source budget is `min(RUN_MAX_SOURCES, entities × pages per entity)`.
  - A checkpoint is saved after every query and every URL, so a crash never repeats a fetch
    or renumbers a citation.
  - One bad page never fails the run. The plan's time budget stops fetching early.
- Worker image: a `worker` stage in `api.Dockerfile` installs Chromium (the API image stays
  without a browser). The compose worker uses it, with `mem_limit: 1g` and `shm_size: 512m`.
- New settings: `SEARXNG_TIMEOUT_SECONDS`, `SEARCH_RESULTS_PER_QUERY`, `RUN_MAX_SOURCES`,
  `FETCH_TIMEOUT_SECONDS`, `FETCH_MAX_BYTES`, `FETCH_MAX_TEXT_CHARS`,
  `FETCH_DOMAIN_INTERVAL_SECONDS`, `FETCH_ALLOWED_PORTS`, `ROBOTS_CACHE_SECONDS`,
  `FETCH_USER_AGENT`, `ROBOTS_PRODUCT_NAME`.

**Verification performed:** the full backend suite on PostgreSQL 15 gave 574 passed and 18
skipped (the live AI-provider checks that need real keys). The pinned packages were installed
in `.venv` and `pip check` reported no conflicts. The new tests cover:
- the SSRF guard (private, metadata, CGNAT and IPv6-wrapped addresses, ports, schemes,
  credentials);
- the SearXNG client (MockTransport);
- robots.txt rules, caching and failure modes;
- block detection and trafilatura extraction;
- browser route decisions, including redirects, iframes and size limits;
- the per-domain rate limit (concurrent workers serialised);
- full runs: stable citation ids across a crash, a one-page failure, SearXNG down, the time
  budget;
- DB immutability and constraints, and the 0008 migration round trip.

`tests/test_browser_live.py` drove **real headless Chromium** (Playwright 1.65.3) against a
local server: script-rendered text was read, refused scripts, images and an iframe were never
requested, an unsafe redirect wasn't followed, and oversized and PDF responses weren't read as
pages. Compose YAML was parsed and every published port checked to be on 127.0.0.1.

**Not yet verified:** Docker isn't available on this machine, so the worker image (Chromium
install), a live SearXNG search and reading real internet pages are untested.

**Known limitations:**
- DNS rebinding: Chromium resolves the host again after the guard's check. Every request is
  re-checked, but the connection isn't pinned to the checked address; that needs an egress
  proxy.
- PDFs and other non-HTML content are recorded as `skipped`.
- Per-entity query templates aren't searched yet.

---

## Execution skeleton — Redis, SearXNG, ARQ worker, task runs (2026-12-08)

**What was built**
- Compose: `redis` (8.8.5-alpine, no persistence), `searxng` (unmodified image
  `2026.12.6-410179429`, config `infrastructure/searxng/settings.yml` with the `json` format
  enabled) and `worker` (same image as the API, `arq app.worker.WorkerSettings`).
  `docker-compose.dev.yml` publishes Redis (6379) and SearXNG (8888) on 127.0.0.1 only, and
  the worker reloads on code changes. `SEARXNG_SECRET` is generated by `scripts/setup-env`.
- Migration `0007`: `task_runs` (status, attempts, worker lease, heartbeat, checkpoint, enqueue
  bookkeeping, outcome). One active run per task (partial unique index). A trigger only
  accepts a run that names an active approval of the exact plan version and hash. Schedule
  fields on `research_tasks` (`schedule_interval_minutes`, `next_run_at`), stored but not
  used yet. The downgrade returns tasks in execution states to `approved`.
- `app/services/run_service.py`: PostgreSQL is the source of truth. It covers create
  (eligibility checked), claim (idempotent, `SKIP LOCKED`), heartbeat, checkpoint, complete,
  fail with backoff retries, and the sweeper (requeues runs of lost workers; re-sends job
  messages Redis lost). Task status follows the run through the state machine and the audit
  log. New transition: `running → queued` (retry and recovery).
- `app/jobs/runs.py`: `execute_run` (placeholder steps `prepare → finish`, checkpoint after
  each, resumes after a crash, lease kept alive in the background) and `sweep` (cron every
  30 s and at startup).
- CLI: `python -m app.cli run-task <task-id> [--inline]`.

**Verification performed:** full backend suite on PostgreSQL 15. New tests cover run
creation and eligibility, one active run per task, completion, retries and final failure,
crash recovery resuming from the checkpoint, workers that keep dying, a stale worker locked
out, lost Redis jobs re-sent, concurrent claims, DB trigger and constraints, the CLI, and the
0007 upgrade/downgrade. Compose YAML was parsed and every published port checked to be on
127.0.0.1.

**Not yet verified:** the stack was not started with Docker (Docker isn't available on the
machine used), so the real Redis/ARQ round trip, the SearXNG container and its JSON
endpoint, and the worker's reload are untested. Run
`docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`, then
`curl "http://127.0.0.1:8888/search?q=test&format=json"`.

**Not in this change:** an API endpoint or UI to start runs, real search/fetch/extraction
steps, the recurring scheduler, pause/cancel.

## Bug fix — research plan about the wrong topic (2026-12-07)

**Symptom:** the task "AI Coding Assistants – Market Research and Feature Comparison 2026"
received plans titled "Bengaluru AI startups with public funding" — v1, and again v2 after
regeneration with feedback.

**Root cause:** the request pipeline was correct (right task id, title, objective and
feedback in the stored `input_snapshot`). Both plans were produced by the **local stub
provider** (`/planner/v1`), which returned one fixed sample plan for every request, and PARE
had no check that a plan is about its task, so the unrelated plan was saved. Regeneration
also showed the unrelated previous plan to the planner, which would anchor a real model.

**Fix:**
- Plan-task consistency check (`consistency_problems`, `TaskContext` in
  `app/domain/research_plan.py`), run inside the repair loop before saving; a persistent
  mismatch returns 422 `PLAN_TASK_MISMATCH` and saves nothing. Approval runs the same check
  against the current task.
- Regeneration sends the current task and feedback; the previous version is sent only if it
  matches the task. Prompt `planner-v2` states that `research_request` decides the topic.
- The stub builds its plan from the task in the request (`tools/stub-llm/planner_stub.py`);
  the canned `sample_plan.json` is removed. The Bengaluru plan remains only as a test fixture.
- UI: the generation error for `PLAN_TASK_MISMATCH` links to AI Providers.

**Existing data:** the two affected plan versions stay (versions are immutable) but can't be
approved. Restart the stub and regenerate, or use a real planner model.

## Authentication UX — password visibility and password reset (2026-12-07)

- **Show/hide password** (eye / eye-off button) on Sign in, Create account and both Reset
  password fields: a real button with `aria-label`, `aria-pressed`, `aria-controls`; keyboard
  operable; never submits the form. Sign-in logic unchanged.
- **Forgot password**: link under the sign-in password → email form (validated) → **Send
  Reset Link** → the same answer for every email.
- **Reset password**: link `…/reset-password#token=…` (token in the fragment, removed from
  the address bar on load) → link checked → New + Confirm password → signed out everywhere →
  Sign in.
- **Backend** (migration `0006`, `password_reset_tokens`): 256-bit tokens, only SHA-256 hashes
  stored, 30-minute expiry (15–30 configurable), single use, older links invalidated on a new
  request, all links invalidated on reset, `token_version` bumped (all sessions signed out),
  password rules shared with registration, audit events, rate limits (5 requests per 15 min
  per IP and per email; 20 link uses per 15 min per IP). The account lookup and email run in a
  background task so neither the answer nor its timing reveals whether an account exists.
- **Email**: SMTP via the standard library (`SMTP_*` settings; STARTTLS/SSL/none). Without
  SMTP, development prints the reset link in the API log; other environments log nothing.
- **Found and fixed while testing**: Alembic's `fileConfig()` disabled every logger that
  existed before in-process migrations (tests), which could make log-based test assertions
  pass without seeing logs; now `disable_existing_loggers=False`. The new tests assert that
  expected log lines are present before asserting secrets are absent.
- **Verified**: 15 backend tests (fake SMTP; no email sent), 12 frontend tests, and an
  end-to-end API run on the local test stack (same answer for known/unknown email, link in
  the dev log, weak password rejected, reset works once, old password refused, new accepted).
- **Not verified**: a real SMTP server (no credentials here), and a visual check in the
  browser (the user's own dev server occupied the web dev slot; not stopped).

---

## Phase 4 — Plan Review & Human Approval (2026-11-30)

Checkpoint before this phase: tag `checkpoint/pre-phase4` → `af4ffbc` (local tag). Baseline
before changes: Phases 1–3 backend suite green (one run was disturbed only by adding the
new migration file mid-run).

### What was built

- **Lifecycle** (`app/domain/plan_lifecycle.py`): seven plan statuses with one transition
  table and the allowed actions per version; new versions supersede older ones and never
  inherit approval.
- **Editing** (`finalise_edit`): structured edits saved as new immutable versions with strict
  validation (requested fields and target kept, no unsafe limits, no duplicates or broken
  dependencies, no prohibited techniques); estimates recomputed.
- **Comparison** (`app/domain/plan_diff.py`): added/removed/changed fields, questions,
  subtasks, source categories; before/after for limits, verification, scope, risks.
- **Approval & revocation** (`app/services/plan_review_service.py`): exact version + hash,
  explicit `confirm: true`, task row lock, re-hash and re-validation, one active approval
  per task (partial unique index), DB triggers for approval integrity, revocation keeps the
  record; review events in `audit_events`.
- **Execution eligibility** (`app/services/execution_eligibility.py`): reusable check with
  reason codes; read-only endpoint; no execution.
- **Database** (migration `0005`): plan statuses, `status_changed_at`, `plan_approvals`,
  triggers, backfill of superseded versions.
- **UI**: review page with status, metadata, eligibility, actions, collapsible sections,
  structured editor, version comparison, approval/revocation dialogs, approval and review
  history; task page links to it.

### Verification performed (2026-11-30)

| Check | Result |
|---|---|
| Backend tests (`pytest --cov=app`) | **402 passed**, 18 skipped (opt-in live checks), coverage 94 % |
| Phase 4 API tests | 30 (review, decisions, edits incl. 9 invalid-edit cases, diff, approval, hash/version checks, concurrency, transaction failure, DB triggers, tampering, revocation, supersession, ownership, end-to-end) |
| Mutation check | Removing the approval hash check makes 2 tests fail (restored) |
| Migration `0005` up/down with an approval present; backfill; drift check | pass |
| `ruff check` / `ruff format --check` | clean |
| Frontend `typecheck`, `lint`, `vitest` (52 tests), `next build` | all pass |
| Browser (local stack + stub planner) | start review → edit (v3) → compare v2/v3 (exactly the two edits) → approve with summary dialog → eligible → revoke with reason → history shows everything → not eligible; no overflow at 375 px on the review page and in the editor |

### Not yet verified (Phase 4)

- [ ] Docker build with migration `0005` (CI `compose` job).
- [ ] Plans from a live provider reviewed end to end (only scripted/stub plans so far).

### Known limitations (Phase 4)

- Single-user ownership (no separate reviewer role or multi-person approval).
- Structured editor only (no raw-JSON mode); cancelling discards edits.
- Review history shows the latest 500 events per task.
- Eligibility is a check only; future execution modules must call it.

### Recommended next milestone

**Development Prompt 05 — Search Provider Integration & Source Discovery.** Do not start
until instructed.

---

## Phase 3 — AI Research Planner (2026-11-29)

Checkpoint before this phase: tag `checkpoint/pre-phase3` → `b3a08c0` (local tag).

### What was built

- **Planner service** (`app/services/planner_service.py`): claims the task (row lock,
  `draft`/`awaiting_approval` → `planning`; 409 on a concurrent request; stale-claim
  recovery), calls `AIService.complete_structured(role=planner)` through ModelRouter,
  finalises and saves an immutable version, releases the task on failure, maps AI errors
  to clear API errors.
- **Plan schema** (`app/schemas/plan.py`): `PlanDraft` (model output, sections B–J,
  bounded, no extra keys) and `ResearchPlanContent` (stored, with final limits, limit
  sources and code-computed estimates).
- **Validation** (`app/domain/research_plan.py`, pure): repairable structural checks
  (ids, references, dependency cycles, queries, URLs, prohibited techniques) run inside
  ModelRouter's repair loop (2 repairs); deterministic fixes reported as warnings
  (requested fields kept, duplicate queries removed, user hard limits never raised,
  defaults marked as assumptions); estimates; SHA-256 content hash.
- **Prompt** (`app/services/planner_prompt.py`, `planner-v1`): untrusted task text in
  random-marker delimiters; rules for requirements, sources, verification, limits, and
  forbidden techniques.
- **Database** (migration `0004`): `research_plans` (versioned, `UNIQUE(task_id, version)`,
  immutability trigger) and `research_tasks.hints`.
- **API**: generate, list, latest, get (task-scoped and `/research-plans/{id}`), regenerate.
- **UI**: planning hints on the task form and detail page; Research plan panel with
  generate, loading state, errors (with a link to AI Providers), every plan section,
  version history and regeneration with feedback. No approval button.
- **Task lifecycle**: editing a task awaiting approval returns it to draft (PRD §8.1);
  every status change is audited.
- **Stub**: `tools/stub-llm` `/planner/v1` (sample plan) and `/badplan/v1` (invalid plan).

### Verification performed (2026-11-29)

| Check | Result |
|---|---|
| Backend tests (`pytest --cov=app`) | **370 passed**, 18 skipped (opt-in live checks), coverage 94 % |
| Planner tests | 33 domain/prompt tests, 28 API tests (PostgreSQL + real ModelRouter + scripted model), 2 migration tests |
| Migration `0004` upgrade → downgrade (with plan data) → upgrade; drift check | pass |
| `ruff check` / `ruff format --check` | clean |
| Frontend `typecheck`, `lint`, `vitest` (40 tests), `next build` | all pass |
| Browser, local test stack + stub planner | generated v1 (warnings shown for the re-added `ceo_name` field, a removed duplicate query, and the 60-minute user limit kept), regenerated v2 with feedback, version history; no horizontal overflow at 375 px; exactly one model call per generation |

Bugs found and fixed during the browser check: the task page's main column grew to the
width of the plan tables (pushing the status card off-screen) and the version picker
overflowed at phone width.

### Not yet verified (Phase 3)

- [ ] **A plan generated by a live provider model.** Only a scripted model and the stub
      returned plans. Plan quality, and how often real models need repairs, are unknown.
- [ ] Docker build with migration `0004` (CI `compose` job).

### Known limitations (Phase 3)

- Plans are read-only: no structured editor or diff (PRD FR-PLN-004/005).
- Generation is synchronous; the UI shows a status message, not a percentage.
- Prohibited-technique detection is pattern-based (see `docs/RESEARCH_PLANNER.md` §11).
- A role without its own chain uses the default chain (recorded per plan as
  `routing_role`); Prompt 03 asked for an error when no planner is configured — the error
  is raised only when neither the planner nor the default chain exists.

---

## Phase 2 — AI Provider Management

### Development Prompt 02 changes (2026-11-26)

- **LiteLLM** now makes every provider completion call (PRD C5). LiteLLM's retries are
  disabled on every call and its Router is not used; PARE's `ModelRouter` remains the only
  component that retries or falls back. PARE's own HTTP client is passed on every LiteLLM
  route (no redirects, per-call timeout). Model discovery stays as direct read-only calls.
- Findings while switching, each now covered by a test: LiteLLM's default OpenAI client
  retried twice on its own (3 HTTP requests per call); LiteLLM followed redirects and re-sent
  the key; it silently ignores an HTTP client of the wrong type for a route (and one test
  call reached a real provider with a fake key before this was found — tests now block real
  provider hosts); its Gemini route ignored the timeout; it truncates long error bodies.
- New **`researcher`** role (migration `0003`), model **`capabilities`**, provider
  **`connection_status`**, and **prefill** of context window / prices / capabilities from
  LiteLLM's model map for known hosted models.
- New endpoints alongside the existing ones: `PUT /providers/{id}`,
  `POST /providers/{id}/enable|disable`, `GET/POST /models`, `PUT /models/{id}`,
  `GET/PUT /model-routing` (atomic multi-role update).
- Tests no longer read `apps/api/.env` (it can hold a real database URL).
- Alembic reads `DATABASE_URL` from `apps/api/.env` when it isn't in the environment.
- `docs/ARCHITECTURE.md` added; `docs/AI_PROVIDERS.md` updated.

**Cost:** LiteLLM adds ~200 MB per API process (measured 75 → 273 MB) and a slow import
(~15–19 s on the development machine), so the API imports it in a background thread at
startup. It fits the 512 MB API container with one worker.

### What was built (Phase 2, 2026-11-25)

- **Provider layer** (`apps/api/app/ai/`): error taxonomy and single retry/fallback decision
  table, three protocol adapters (OpenAI-compatible, Anthropic Messages, Gemini), provider
  registry for 7 provider types, `ModelRouter` (primary → ordered fallbacks, bounded
  exponential backoff with jitter, `Retry-After`, circuit breaker, structured-output repair),
  usage/health recorder.
- **Credential security**: AES-256-GCM envelope encryption (`app/core/crypto.py`), AAD bound
  to secret id + owner, KEK from `SECRETS_MASTER_KEY`, rotation via `python -m app.cli
  rotate-master-key`, write-only keys with `••••last4` masking, error-message scrubbing.
- **Database** (migration `0002`): `secrets`, `ai_providers`, `ai_models`, `model_routes`,
  `ai_routing_policies`, `usage_records`.
- **API**: providers, keys, models, connection tests, model discovery, routes per role,
  routing test, policy, health, usage (see `docs/AI_PROVIDERS.md` §6).
- **Interface for later phases**: `app.services.ai_service.AIService.complete()` /
  `complete_structured(schema=…)` — callers never see which provider answered.
- **UI**: `/ai-providers` — add-provider dialog, provider cards (masked key, health, models,
  test, enable/disable, edit, replace/delete key, delete), model discovery, routing editor
  (primary + fallbacks per role, routing test with per-attempt results), retry/fallback
  policy, health table, usage summary and recent calls. Nav no longer marks it "Coming soon".
- **Ops**: `setup-env` scripts generate `SECRETS_MASTER_KEY` and add it to an existing `.env`;
  `start.ps1` runs them on every start; Compose passes the key and maps
  `host.docker.internal` for local OpenAI-compatible servers.
- **Tooling**: `tools/stub-llm/stub_llm.py` — OpenAI-compatible stub with healthy and failing
  routes for manual testing without keys.

### Verification performed — Prompt 02 (2026-11-26)

| Check | Result |
|---|---|
| Backend tests (`pytest --cov=app`) | **302 passed**, 18 skipped (opt-in live checks), coverage 93 % |
| LiteLLM guarantees (every provider type) | one HTTP request per call on 503/429/500/timeout; PARE's client used; redirects not followed; keys only in headers |
| Migration `0003` up/down (incl. rollback with researcher data) | pass |
| `ruff check` / `ruff format --check` | clean |
| Frontend `typecheck`, `lint`, `vitest` (28 tests), `next build` | all pass |
| Browser, against the stub server through LiteLLM | routing test: retry, retry, fallback, success; connection tests made exactly 1 HTTP request each; Researcher role in the picker; `gpt-4o-mini` prefilled as "128k context · JSON · Tools · Vision" without any call to OpenAI |

### Verification performed — Phase 2 (2026-11-25, Windows 11, Python 3.13, Node 22, PostgreSQL 15)

| Check | Result |
|---|---|
| Backend tests (`pytest --cov=app`) | **223 passed**, 18 skipped (opt-in live checks), coverage 94 % |
| Existing Phase 1 regression tests | all pass (included above) |
| Migration up → down → up, model/migration drift | pass |
| `ruff check` / `ruff format --check` | clean |
| Frontend `typecheck`, `lint`, `vitest` (27 tests), `next build` | all pass |
| End-to-end in the browser against the stub server | add provider → auto connection test (failure classified, health "Degraded"), second provider, primary + fallback saved, routing test showed retry, retry, fallback, success; circuit breaker opened after repeated failures; usage and health tables populated |

Tests ran against a throwaway local PostgreSQL 15 cluster (CI uses PostgreSQL 16).

### Not yet verified — do these before treating Phase 2 as fully validated

- [ ] **Live provider calls.** No provider has been called through LiteLLM with a real key. Run
      `tests/test_live_providers.py` with real keys (at least OpenAI, Anthropic, Gemini per
      FR-LLM-024), then set `verification="live"` for passing types in `app/ai/registry.py`
      and record model + date here.
- [ ] **Docker**: Docker is not installed on the development machine, so `docker compose up
      --build` (API image with the new `cryptography`/`httpx` dependencies, migration `0002` on
      startup, key passed through Compose) has not been run. CI's `compose` job covers it.
- [ ] **Windows `start.ps1` on a real install**: the setup scripts were tested in isolation
      (fresh `.env`, upgrade of an existing `.env`, idempotent re-run); the full start script
      was not run.
- [ ] Phase 1 milestone checks from the plan: base app on Windows via Docker, registration and
      login, task CRUD, data survives restart.

### Known limitations / deferred

- Budget enforcement and spending caps (PRD §17.3) — not implemented; cost is an estimate and
  only for models with prices set.
- Circuit breaker uses consecutive transient failures only (not the ">50 % of last 20" rule).
- Rate limiting of connection tests is in-memory per API process.
- Price prefill from a model cost map (FR-LLM-002) is not implemented; prices are entered by
  the user.
- Auth failures never fall back (PRD FR-LLM-022). A rejected primary key blocks calls for that
  role until the key is fixed or the chain changed — intentional, so a broken key is not
  silently hidden.
- Provider/model names shown in examples are placeholders; use **Browse models** to see what
  your key can access.
