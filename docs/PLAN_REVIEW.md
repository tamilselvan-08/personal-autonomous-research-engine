# Plan Review & Human Approval (Phase 4)

A human reviews a generated research plan, edits it if needed, and explicitly approves one
**exact version**. Only an approved, unchanged, current version makes a task eligible for
the (future) execution phases. **Nothing in this phase executes research**: generating,
editing, reviewing or approving a plan never searches, fetches, scrapes or automates a
browser, and there is no execution endpoint.

Requirements: [PRD.md](PRD.md) §6.5, §8.1, §8.4, §14.2 and Development Prompt 04.
Related: [RESEARCH_PLANNER.md](RESEARCH_PLANNER.md) (plan generation), [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. Plan lifecycle

Each plan **version** has a status (`research_plans.status`); transitions live in one module,
`app/domain/plan_lifecycle.py`.

```
 generated ──start review──► under_review ──approve──► approved ──revoke──► approval_revoked
                                │      │                                         │
               request changes  │      │ reject                    start review ───┘ (back to under_review)
                                ▼      ▼
                   changes_requested   rejected
                        │
                        └─start review──► under_review

 any non-final version ──(a newer version is saved)──► superseded
```

| From | Allowed to |
|---|---|
| `generated` | `under_review`, `superseded` |
| `under_review` | `approved`, `changes_requested`, `rejected`, `superseded` |
| `changes_requested` | `under_review`, `superseded` |
| `approved` | `approval_revoked`, `superseded` |
| `approval_revoked` | `under_review`, `superseded` |
| `rejected`, `superseded` | — (final for that version) |

- A plan is approved only from `under_review`: the user must start a review first.
- Saving an edit or regenerating creates a **new version**; every earlier version that can be
  superseded becomes `superseded`. Edited versions start as `under_review` (the user wrote
  them while reviewing); generated versions start as `generated`.
- Migration `0005` marks every pre-existing non-latest version as `superseded`.

### Task status

| Event | Task status |
|---|---|
| Plan generated | `planning` → `awaiting_approval` (Phase 3) |
| Version approved | `awaiting_approval` → `approved` |
| Approval revoked | `approved` → `awaiting_approval` |
| New version while approved (edit) | `approved` → `awaiting_approval`; the approval becomes `superseded` |
| Task edited | `awaiting_approval` → `draft` (plans kept; generate a new plan to continue) |

Plans can be reviewed, edited or approved only while the task is `awaiting_approval` or
`approved`. An approved task can't be regenerated: revoke first (or edit the plan).

## 2. Editing rules

`PUT /research-plans/{id}/review` saves the user's edits as a new version
(`source = "edited"`, `parent_plan_id` = the edited version). Editable: title, objective
summary, scope (topic, geographic scope, time period, target count, inclusion/exclusion,
assumptions, limitations), research questions, extraction fields, suggested fields,
subtasks (including search queries and dependencies), source strategy, verification
strategy, limits, risks and recommendations.

Validation (`finalise_edit` in `app/domain/research_plan.py`) is **strict — nothing is fixed
behind the user's back**; every problem is returned as a 422 `PLAN_VALIDATION_FAILED` with a
list:

- the Pydantic schema (`PlanEdit`), as for generated plans;
- unique ids and names; references to existing fields and subtasks; no dependency cycles;
  no duplicate search queries or subtask titles;
- **mandatory requirements kept**: every field in the task's `required_fields` stays in the
  extraction fields and stays required; the task's target count can't change;
- **no unsafe limits**: nothing above the task's hard limits (`max_target_entities`,
  `max_execution_minutes`, `max_ai_cost_usd`) or the system ceilings; `max_subtasks` and
  `max_search_queries` can't be below the plan's own size;
- no recommendations of prohibited techniques (CAPTCHA/paywall/login-wall bypass, IP or
  fingerprint evasion, robots.txt/terms violations, private data). URLs are allowed in user
  edits (users may name real sources; the planner may not).

Limits the user changed are labelled "Set in plan review" (source `user`); estimates are
recomputed by code. Saving an identical plan is rejected (`PLAN_UNCHANGED`). The edited
version and every earlier version stay immutable (database trigger from migration `0004`).

## 3. Comparing versions

`GET /research-plans/{id}/compare?against={other_id}` returns a structured difference
(`app/domain/plan_diff.py`): title/summary changes; added, removed and changed extraction
fields, suggested fields, research questions, subtasks and source categories (matched by
their identifiers, so reordering isn't a change); and field-level before/after for limits,
verification strategy, scope and risks. Only versions of the same task can be compared.

## 4. Approval

`POST /research-plans/{id}/approve` with `{plan_version, content_hash, confirm: true}` —
the version and hash the user saw in the confirmation dialog. Inside one transaction, with
the task row locked:

1. The plan belongs to the user; the task is `awaiting_approval`.
2. The version is the task's **latest** (`PLAN_VERSION_STALE` otherwise).
3. `plan_version` and `content_hash` equal the stored ones (`PLAN_CHANGED_SINCE_VIEWED`).
4. The stored content re-validates and **re-hashes** to the stored hash
   (`PLAN_INTEGRITY_FAILED`).
5. The plan passes the structural rules (`PLAN_VALIDATION_FAILED`).
6. The plan is about the task as it is now — the plan-task consistency check of
   [RESEARCH_PLANNER.md §5](RESEARCH_PLANNER.md#5-validation) (422 `PLAN_TASK_MISMATCH`,
   with `details.problems`). Plans saved before the check existed can't be approved if
   they are about another topic.
7. The version is `under_review` (`INVALID_PLAN_TRANSITION`).
8. A `plan_approvals` row is inserted (approver, time, version, hash, limits snapshot); the
   plan becomes `approved` and the task `approved`; a review event is recorded.

A database trigger re-checks that the approval's version, hash, task and owner match the
plan, and a partial unique index allows **one active approval per task** — a concurrent
second approval gets 409 `ALREADY_APPROVED`. Approval requires an authenticated request
with `confirm: true`; no page load, background request or model output can approve.

## 5. Revocation

`POST /research-plans/{id}/revoke-approval` with `{approval_id, reason?, confirm: true}`.
Allowed only while the task is `approved` (not after execution starts — future
`queued`/`running`/`paused` → 409 `PLAN_IN_EXECUTION`). The approval row is **kept** and
marked `revoked` with `revoked_at`, `revoked_by` and the reason; the plan becomes
`approval_revoked`; the task returns to `awaiting_approval`. An approval record can't be
reactivated or rewritten (trigger); approving again creates a new record.

## 6. History and audit

- **Approval history** — `plan_approvals` rows for the task, newest first, with approver,
  revoker, reason and supersession time.
- **Review history** — every plan event of every version of the task, stored in the existing
  append-only `audit_events` table (entity type `research_plan`): `plan.generated`,
  `plan.review_started`, `plan.changes_requested`, `plan.rejected`, `plan.edited` (with the
  change summary and what changed), `plan.approved`, `plan.approval_revoked`,
  `plan.superseded`. No separate events table was created: the audit log already provides
  actor, action, details and time.
- Every task status change is also audited (`task.status_changed`).

## 7. Execution eligibility

`app/services/execution_eligibility.py` — `check_execution_eligibility(db, settings, owner_id,
task_id)` — is the reusable gate for future execution modules. It returns
`{eligible, plan_id, plan_version, approval_id, content_hash, reasons[]}` and is eligible
only when **all** hold:

| Check | Reason code when it fails |
|---|---|
| The task exists and belongs to the user | `TASK_NOT_FOUND` |
| The task is `approved` | `TASK_NOT_APPROVED` |
| An active approval exists | `NO_APPROVED_PLAN`, `APPROVAL_REVOKED`, `APPROVAL_SUPERSEDED` |
| The approved plan exists | `PLAN_MISSING` |
| The approval names this exact version | `VERSION_MISMATCH` |
| Stored hash = approved hash | `HASH_MISMATCH` |
| Re-hashing the stored content = approved hash | `CONTENT_ALTERED` |
| The content validates and passes the plan rules | `PLAN_INVALID` |
| The version is `approved` | `PLAN_NOT_APPROVED` |
| It is the latest version (not superseded) | `PLAN_SUPERSEDED` |

`GET /tasks/{id}/execution-eligibility` exposes the check read-only; the review page shows
it. It never starts, queues or schedules anything.

## 8. API (under `/api/v1`, authenticated, owner-scoped; other users get 404)

| Method & path | Purpose |
|---|---|
| `GET /research-plans/{id}/review` | Version + task title/objective/hints + status + allowed actions + active approval + eligibility (read-only) |
| `PUT /research-plans/{id}/review` | Save edits as a new version. Body `{base_content_hash, plan, change_summary?}`. 201 |
| `POST /research-plans/{id}/review-decision` | `{action: start_review \| request_changes \| reject, expected_status, comment?}` |
| `GET /research-plans/{id}/versions` | All versions of the task with status, latest and approved flags |
| `GET /research-plans/{id}/compare?against=` | Structured difference |
| `POST /research-plans/{id}/approve` | `{plan_version, content_hash, confirm: true, comment?}`. 201 |
| `POST /research-plans/{id}/revoke-approval` | `{approval_id, reason?, confirm: true}` |
| `GET /research-plans/{id}/approval-history` | Approval records of the task |
| `GET /research-plans/{id}/review-history` | Review events of the task |
| `GET /tasks/{id}/execution-eligibility` | Eligibility result (checks only) |

`review-decision` is an addition to the endpoints suggested in Prompt 04 (the start review /
request changes / reject actions needed an endpoint). **Stale-request protection:** edits
send the hash of the version they started from, decisions send the status the user saw,
approvals send version + hash, revocations send the approval id; every state change locks
the task row. Errors: `PLAN_VERSION_STALE`, `PLAN_STATE_CHANGED`,
`PLAN_CHANGED_SINCE_VIEWED`, `INVALID_PLAN_TRANSITION`, `TASK_NOT_REVIEWABLE`,
`ALREADY_APPROVED`, `APPROVAL_NOT_ACTIVE`, `APPROVAL_NOT_FOUND`, `PLAN_IN_EXECUTION`,
`PLAN_VALIDATION_FAILED`, `PLAN_UNCHANGED`, `PLAN_INTEGRITY_FAILED`, `PLAN_COMPARE_MISMATCH`,
`PLAN_TASK_MISMATCH`.

## 9. Database (migration `0005`)

- `research_plans.status` CHECK widened to the seven statuses; `source` gains `edited`;
  new `status_changed_at`. Non-latest existing versions are backfilled to `superseded`.
- `plan_approvals`: `id, plan_id → research_plans (CASCADE), task_id → research_tasks
  (CASCADE), owner_id → users (CASCADE), plan_version, content_hash, status (active |
  revoked | superseded), approved_by → users (SET NULL), approved_at, limits_snapshot,
  revoked_at, revoked_by, revocation_reason, superseded_at`. CHECKs on status, hash format
  and status/timestamp consistency; partial unique index (one active per task); indexes on
  `(owner_id, task_id)` and `plan_id`.
- Triggers: `plan_approvals_match_plan` (insert must match the plan's version/hash/task/
  owner), `plan_approvals_immutable` (identity fields never change; an ended approval can't
  become active again). Research plan content stays immutable (`0004`).
- Downgrade drops the table, triggers and column, resets plan statuses to `generated`
  (edited → `regenerated`) and returns approved tasks to `awaiting_approval` (tested).

## 10. UI

The task page's Research plan panel shows each version's status and a **Review plan**
button. The review page (`/research/{task}/plans/{plan}`) shows the original objective,
status, version picker, generated/last-modified times, planner, content hash, eligibility,
and the actions the server allows: **Start review**, **Edit plan**, **Request changes**,
**Reject**, **Approve Research Plan** (confirmation dialog with the summary), **Revoke
approval** (confirmation with reason). Tabs: the plan (collapsible sections A–J), **Compare
versions**, **History** (approval and review history). Earlier versions open read-only with a
link to the latest. Buttons are disabled while a request is in flight (no double submits).

## 11. Testing

```bash
cd apps/api
pytest tests/test_plan_review_api.py          # lifecycle, edits, diff, approval, revocation, eligibility
pytest tests/test_migrations.py -k "0005"     # upgrade/downgrade/backfill
cd ../web && npx vitest run features/plans    # review UI
```

Backend tests run against PostgreSQL with plans generated through the real ModelRouter and a
scripted model; they include concurrent approvals (threads), a simulated transaction failure
(nothing persisted), content tampering detected by the eligibility hash check, database
trigger enforcement, ownership and authentication. No live AI provider calls are involved.

## 12. Known limitations

- Single-user ownership: the approver is always the owner; there is no separate reviewer
  role or multi-person approval.
- The editor is a structured form; there is no raw-JSON mode and no undo history inside one
  editing session (cancelling discards the edits).
- Review history is capped at the 500 most recent events per task.
- Eligibility is checked, not enforced by an execution endpoint — there is none yet; future
  execution modules must call `check_execution_eligibility` (PRD FR-APR-002).
