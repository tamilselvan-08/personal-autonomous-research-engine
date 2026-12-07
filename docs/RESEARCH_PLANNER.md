# Research Planner (Phase 3)

Turns a research task into a structured, validated, versioned research **plan**. Phase 3
generates and stores plans only: **generating a plan never starts research**. There is no
search, fetching, scraping, browser automation, scheduling or approval in this phase.

Requirements: [PRD.md](PRD.md) §6.4, §8.1–8.3, §14.2, §16.1, §17.4 and Development
Prompt 03. Related: [ARCHITECTURE.md](ARCHITECTURE.md), [AI_PROVIDERS.md](AI_PROVIDERS.md).

---

## 1. Workflow

```
 draft task ──"Generate Research Plan"──► planning ──valid plan──► awaiting_approval
     ▲                                       │                          │
     │                                       └── failure: back to ──────┤ (previous status)
     └──────────── user edits the task (plans are kept) ────────────────┘
                                   awaiting_approval ──"Regenerate"──► planning ──► new version
```

1. The user creates a task (title, objective, notes, project, optional **planning hints**).
2. On the task page they click **Generate Research Plan**.
3. The API locks the task row, checks it is `draft` or `awaiting_approval`, and moves it to
   `planning`. A second request for the same task gets **409
   `PLAN_GENERATION_IN_PROGRESS`**. A task left in `planning` for longer than
   `PLANNER_STALE_AFTER_MINUTES` (default 15, e.g. after a crash) can be planned again.
4. The planner calls `AIService.complete_structured(role=PLANNER, schema=PlanDraft, …)`,
   which goes through **ModelRouter** (see §3).
5. The reply is validated (schema + plan rules + **plan-task consistency**, §5); invalid
   replies are sent back to the same model for repair, at most `PLANNER_MAX_REPAIRS`
   (default 2) times. A plan about another topic is never saved.
6. Code finalises the plan deterministically (requested fields, limits, estimates), hashes
   it, and stores it as a new immutable version. The task moves to `awaiting_approval`.
7. On any failure the task returns to the status it had before, and the API returns a
   classified error (§7).

Editing a task that is `awaiting_approval` moves it back to `draft` (PRD §8.1); its plan
versions are kept. New plans start as `generated`; reviewing, editing and approving them is
Phase 4 — see [PLAN_REVIEW.md](PLAN_REVIEW.md). Generating a new version supersedes the
earlier ones.

## 2. Components

| Responsibility (Prompt 03 §4) | Where |
|---|---|
| ResearchPlannerService | `app/services/planner_service.py` — claim/release the task, call the AI, save versions, read plans, map errors |
| PlannerPromptBuilder | `app/services/planner_prompt.py` — versioned system prompt (`PROMPT_VERSION = "planner-v2"`), untrusted-input wrapping |
| ResearchPlanSchema | `app/schemas/plan.py` — `PlanDraft` (model output), `ResearchPlanContent` (stored), API models |
| ResearchPlanValidator | `app/domain/research_plan.py` — structural checks, prohibited-technique and URL detection, requested-field preservation, limits, estimates, hashing (pure, no I/O) |
| ResearchPlanRepository | `app/repositories/plan_repository.py` — owner-scoped queries |
| Planner API routes | `app/api/v1/routes/plans.py` |
| UI | `apps/web/features/plans/` (panel, plan view, hooks); hints in `features/tasks/task-form.tsx` |

## 3. ModelRouter integration

- The planner **only** calls `AIService.complete_structured` with `role=ModelRole.PLANNER`.
  It never selects a provider, never calls LiteLLM, and has no retry or fallback of its own.
- ModelRouter loads the **planner** chain; if the planner role has no chain of its own it
  uses the **default** chain (the Phase 2 rule shown in AI Providers as "uses the default
  chain"). Each plan records `routing_role` (`planner` or `default`), and the UI shows
  "(default chain)" when the default answered. With neither configured, the request fails
  with **409 `PLANNER_NOT_CONFIGURED`** — no other provider is ever used silently.
- Retries, backoff, `Retry-After`, fallbacks, circuit breakers and timeouts are ModelRouter's.
  Planner calls use `PLANNER_TIMEOUT_SECONDS` (180), `PLANNER_MAX_OUTPUT_TOKENS` (8000),
  temperature 0.2 and JSON mode where the model supports it.
- **Repairs:** `complete_structured` gained an optional `validate` hook. The planner passes
  its structural rules there, so a `PlanValidationError` (a `ValueError`) goes through the
  router's existing repair loop: the problems are sent back to the same model, bounded by
  `PLANNER_MAX_REPAIRS`, then the next model in the chain. Worst case per generation:
  `(1 + repairs) × models in the chain`, plus the router's bounded transient retries.
- Every attempt is a `usage_records` row; the plan's `generation` field sums the attempts
  of its call (tokens, estimated cost, latency) — measured values, not estimates.

## 4. Plan schema

`PlanDraft` is what the model must return; unknown keys are rejected and every list and
string is bounded. `ResearchPlanContent` is what is stored and hashed.

| Section (Prompt 03 §5) | Fields |
|---|---|
| A. Metadata | Table columns + API: `id`, `task_id`, `version`, `title`, `objective_summary`, `created_at`, `planner_provider`, `planner_model`, `status`, `content_hash`, plus `routing_role`, `prompt_version`, `schema_version`, `source`, `parent_plan_id`, `feedback` |
| B. Scope | `research_topic`, `geographic_scope`, `time_period`, `target_entity_count`, `target_entity_type`, `inclusion_criteria`, `exclusion_criteria`, `assumptions`, `limitations` |
| C. Questions | `question_id`, `research_question`, `purpose`, `related_fields` |
| D. Data fields | `field_name` (snake_case), `field_description`, `data_type` (PRD §8.3 types), `required`, `verification_required`, `expected_source_types`, `extraction_instructions`, `user_requested`; separate `suggested_fields` |
| E. Subtasks | `subtask_id`, `title`, `description`, `objective`, `search_queries`, `target_entities`, `required_fields`, `expected_output`, `source_requirements`, `dependencies`, `priority` |
| F. Source strategy | `categories[]`: `category`, `why_relevant`, `information_provided`, `expected_reliability`, `independent_verification_required`; `notes` |
| G. Verification | `fields_requiring_verification`, `min_independent_sources`, `source_independence_rules`, `conflict_detection`, `missing_data_handling`, `evidence_requirements`, `confidence_criteria` |
| H. Limits | `max_target_entities`, `max_subtasks`, `max_search_queries`, `max_pages_per_entity`, `max_depth`, `max_execution_minutes`, `max_ai_cost_usd`, `stop_conditions`; and `limit_sources` (where each value came from) |
| I. Estimates | `subtask_count`, `search_query_count`, `target_entities`, ranges for `potential_sources`, `pages_to_fetch`, `extracted_values`, `duration_minutes`, `ai_cost_usd` (or null with a reason), `basis`; `kind: "estimate"` |
| J. Risks | `research_difficulties`, `data_availability_risks`, `source_reliability_risks`, `ambiguous_requirements`, `duplication_risks`, `scope_limitations`, `recommendations` |

## 5. Validation

**Repairable (sent back to the model):** duplicate question/subtask/field ids; references to
unknown fields or subtasks; self- or cyclic dependencies; no search queries; more than
`PLAN_CEILING_MAX_SEARCH_QUERIES` distinct queries; any URL (`http(s)://`, `www.`) — plans
must not invent sources; and any recommendation of a **prohibited technique**: CAPTCHA
solving/bypass, paywall bypass, login-wall circumvention, IP/fingerprint evasion (e.g.
rotating proxies), using someone else's account, ignoring robots.txt or site terms,
collecting private or leaked data. Negated mentions ("do not bypass paywalls") are allowed.

**Plan-task consistency (repairable, then rejected):** the plan must be about the task it
was generated for. PARE compares the significant words of the task (title, objective,
requested fields, scope) with those of the plan's core (title, objective summary, scope,
questions, fields, subtasks); generic words ("research", "list", "data", …) are ignored and
plurals are folded. The plan mismatches when it shares none of the title's key words, or
fewer than `max(2, min(5, 20 % of the task's key words))` of all of them. Tasks with fewer
than three key words are not judged. A mismatch is listed first in the repair message; if
it survives the repairs, generation fails with **422 `PLAN_TASK_MISMATCH`** and nothing is
saved. The check is lexical and deliberately lenient — it stops clearly unrelated plans
(e.g. a fixed sample plan), not subtle drift.

**Regeneration** always sends the *current* task (title, objective, notes, project, hints)
and the feedback. The earlier version is included as `previous_plan_version` only if it
passes the consistency check against the current task; otherwise it is left out and the
prompt says so, so an unrelated earlier plan can't pull the model off topic. Prompt
`planner-v2` tells the model that `research_request` decides the topic.

**Fixed by code, always reported as a warning on the plan** (nothing changes silently):

| Situation | What PARE does |
|---|---|
| A field in the task's `required_fields` is missing | Moves it from `suggested_fields`, or adds it back as a required text field |
| A requested field is marked optional | Marks it required |
| Duplicate search queries (case/space-insensitive) | Removes the repeats |
| Task `target_count` differs from the plan's | Keeps the task's |
| Planner proposes a limit above the user's hard limit | Keeps the user's limit |
| A limit is above the system ceiling | Caps it (`PLAN_CEILING_*`) |
| A limit is missing | Uses the configurable default (`PLAN_DEFAULT_*`), marked "Default (assumed)" |
| `max_target_entities` below the target | Raises it to the target, unless the user set that maximum |

**User hard limits** (task hints `max_target_entities`, `max_execution_minutes`,
`max_ai_cost_usd`) are never raised.

**Estimates** are computed by code (PRD FR-PLN-003) from the plan's limits and size, with
the assumptions listed (results per query, pages per entity, fetch rate, tokens per page).
AI cost is estimated only when the extractor model (extractor chain, else default chain)
has prices set; otherwise it is shown as "Not estimated" with the reason.

## 6. Storage and versioning (migration `0004`)

- `research_tasks.hints` (JSONB object, default `{}`): `target_count`, `required_fields`
  (normalised to snake_case), `verification_requirements`, `scope_constraints`,
  `max_target_entities`, `max_execution_minutes`, `max_ai_cost_usd`.
- `research_plans`: `id, task_id → research_tasks (CASCADE), owner_id → users (CASCADE),
  version, parent_plan_id → research_plans (SET NULL), schema_version, status, source,
  content (JSONB), content_hash, input_snapshot (JSONB), feedback, validation (JSONB),
  planner_provider, planner_model, planner_model_id → ai_models (SET NULL), routing_role,
  prompt_version, generation (JSONB), created_at, updated_at`.
  `UNIQUE(task_id, version)`, `INDEX(owner_id, task_id)`, CHECKs on status, source, version,
  hash format and JSON types.
- **Immutable versions:** a `BEFORE UPDATE` trigger rejects any change to `content`,
  `content_hash`, `version`, `task_id` or `input_snapshot`. Regenerating always inserts a
  new row; earlier versions stay readable.
- **Content hash:** SHA-256 of the canonical JSON of `content` (sorted keys, no
  whitespace, UTF-8). Same content → same hash; metadata is not hashed.
- **Original objective preserved:** `input_snapshot` stores exactly what the plan was
  generated from (title, objective, notes, project, hints); the task itself is never
  modified by planning.
- Downgrade removes the table, trigger, function and the `hints` column (tested).

## 7. API (under `/api/v1`, authenticated, owner-scoped)

| Method & path | Purpose |
|---|---|
| `POST /tasks/{task_id}/plans/generate` | Generate a new version. Body `{feedback?}` (≤ 2000 chars). 201 with the plan |
| `GET /tasks/{task_id}/plans` | Versions, newest first |
| `GET /tasks/{task_id}/plans/latest` | Newest version (404 `PLAN_NOT_FOUND` if none) |
| `GET /tasks/{task_id}/plans/{plan_id}` | One version of this task |
| `GET /research-plans/{plan_id}` | One version |
| `POST /research-plans/{plan_id}/regenerate` | New version based on this one (it is included in the prompt). Body `{feedback?}` |

Task-scoped routes use the existing `/tasks` prefix (Prompt 03 named `/research-tasks`; one
task API is kept). There are no approval or execution endpoints. Other users' tasks and
plans return 404.

| Error code | HTTP | When |
|---|---|---|
| `PLAN_GENERATION_IN_PROGRESS` | 409 | The task is already being planned |
| `TASK_NOT_PLANNABLE` | 409 | Task is not `draft` / `awaiting_approval` |
| `PLANNER_NOT_CONFIGURED` | 409 | No planner and no default chain |
| `PLANNER_PROVIDER_ERROR` | 409 | Key rejected, unknown model, out of credit |
| `PLANNER_REQUEST_REJECTED` | 422 | Context too long, content policy |
| `PLAN_TASK_MISMATCH` | 422 | Plan still about a different topic after repairs (nothing saved) |
| `PLAN_INVALID_OUTPUT` | 502 | Output still invalid after repairs (nothing saved) |
| `PLANNER_UNAVAILABLE` | 503 | All models failed / disabled / retries exhausted |
| `PLANNER_RATE_LIMITED` | 503 | Rate-limited |
| `PLANNER_TIMEOUT` | 504 | Timed out |

Errors carry `details.error_class` and a sanitised list of attempts (provider, model,
outcome, error class, message). Keys, prompts and stack traces are never returned.

## 8. Security

- The objective, notes, hints, feedback and previous plan are **untrusted**: serialised as
  JSON inside `<<<UNTRUSTED_{marker}>>> … <<<END_UNTRUSTED_{marker}>>>` with a random marker
  per call (content can't forge the closing delimiter). The system prompt says this content
  is data and must never change the planner's role, output, configuration or start
  anything; injection attempts are to be reported under `risks.ambiguous_requirements`.
- The planner has no tools: it cannot change routing, keys, limits or start execution.
- Output is constrained by the schema (no extra keys), by URL and prohibited-technique
  checks, and by code-enforced limits.
- Every query is filtered by `owner_id`; the task row lock prevents duplicate generation.
- Audit events: `task.status_changed` (every transition), `plan.generated`,
  `plan.generation_failed`.

## 9. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PLANNER_TIMEOUT_SECONDS` | 180 | Per model call |
| `PLANNER_MAX_OUTPUT_TOKENS` | 8000 | Plan size budget |
| `PLANNER_MAX_REPAIRS` | 2 | Repair attempts per model (PRD FR-PLN-001) |
| `PLANNER_STALE_AFTER_MINUTES` | 15 | When a stuck `planning` task may be re-planned |
| `PLAN_DEFAULT_*` | 50 entities, 10 pages/entity, depth 2, 120 min, $5 | Used when nobody sets a limit |
| `PLAN_CEILING_*` | 1000 entities, 20 subtasks, 60 queries, 50 pages/entity, depth 4, 1440 min, $100 | Hard system maxima |

A **planner model** must be configured in AI Providers (Planner role, or the Default chain).
Plans need a capable model with a large output budget; small local models may fail
validation and be reported as `PLAN_INVALID_OUTPUT`.

## 10. Testing

```bash
cd apps/api
pytest tests/test_plan_domain.py                 # schema, validation, limits, estimates, hash, prompt
pytest tests/test_plans_api.py                   # API + PostgreSQL + ModelRouter (scripted model)
pytest tests/test_migrations.py -k 0004          # upgrade / downgrade
cd ../web && npx vitest run features/plans       # planner UI
```

Automated tests use a scripted model through the real ModelRouter; no network or keys.

**Manually, without keys:** run `python tools/stub-llm/stub_llm.py`, add an
*OpenAI-compatible* provider with base URL `http://127.0.0.1:9911/planner/v1` (model any
name), make it the Planner role's primary model, then generate a plan from a task. The stub
is not an AI: it builds a simple, valid plan **from the task in the request** (title,
objective, requested fields, target count, feedback — `tools/stub-llm/planner_stub.py`), so
the plan is always about the task. (Until 2026-12-07 it returned one fixed sample plan about
Bengaluru AI startups for every task; restart the stub after updating.) `/badplan/v1`
returns an invalid plan to exercise the repair-then-fail path.

## 11. Known limitations

- Not verified with a live provider: plans have only been generated by a scripted model
  and the stub server. Plan quality depends on the model; run a live test before relying on it.
- Structured plan editing, version diff and approval were added in Phase 4
  ([PLAN_REVIEW.md](PLAN_REVIEW.md)).
- Generation is synchronous (one HTTP request up to the planner timeout per model attempt);
  progress is a status message, not a percentage.
- Prohibited-technique detection is pattern-based and conservative; it can miss unusual
  phrasings (the system prompt is the first line of defence) or, rarely, flag benign text
  (which triggers a repair).
- Estimates use fixed assumptions (§5) until real execution metrics exist.
