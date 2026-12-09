"""Maintenance commands.

    python -m app.cli generate-master-key      # print a new SECRETS_MASTER_KEY value
    python -m app.cli rotate-master-key        # re-wrap all stored keys under the active key
    python -m app.cli check-secrets            # verify every stored key can be decrypted
    python -m app.cli run-task <task-id>       # queue a run of the task's approved plan
    python -m app.cli run-task <task-id> --inline   # ...and execute it here (no Redis needed)

Rotation procedure (see README "Credential encryption"):
  1. Move the current key to SECRETS_PREVIOUS_KEYS as "<old id>:<old key>".
  2. Set SECRETS_MASTER_KEY to a new key and SECRETS_MASTER_KEY_ID to a new id.
  3. Restart the API, then run ``rotate-master-key``.
  4. Run ``check-secrets``; when it reports 0 on old keys, remove SECRETS_PREVIOUS_KEYS.
"""

import asyncio
import sys
import uuid
from collections import Counter

from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import (
    DecryptionError,
    EncryptionNotConfiguredError,
    generate_master_key,
    get_keyring,
)
from app.core.db import get_session_factory
from app.core.errors import AppError
from app.models import ResearchTask, Secret, TaskRun
from app.services import run_service, secret_service


def _rotate() -> int:
    keyring = get_keyring(get_settings())
    with get_session_factory()() as db:
        changed = secret_service.rewrap_all(db, keyring)
    print(f"Re-wrapped {changed} secret(s) under key '{keyring.active_id}'.")
    return 0


def _check() -> int:
    keyring = get_keyring(get_settings())
    failures = 0
    by_key: Counter[str] = Counter()
    with get_session_factory()() as db:
        for secret in db.scalars(select(Secret)):
            by_key[secret.kek_id] += 1
            try:
                secret_service.reveal(keyring, secret, secret.owner_id)
            except DecryptionError:
                failures += 1
    print("Secrets by key id: " + (", ".join(f"{k}={v}" for k, v in by_key.items()) or "none"))
    print(f"Undecryptable: {failures}")
    stale = sum(v for k, v in by_key.items() if k != keyring.active_id)
    print(f"Still on previous keys: {stale}")
    return 1 if failures else 0


def _run_task(args: list[str]) -> int:
    """Queue a run of an approved task (as its owner); with --inline, execute it here."""
    from app.jobs import queue, runs

    if not args:
        print("Usage: run-task <task-id> [--inline]", file=sys.stderr)
        return 64
    try:
        task_id = uuid.UUID(args[0])
    except ValueError:
        print("Error: task id must be a UUID.", file=sys.stderr)
        return 64
    settings = get_settings()
    factory = get_session_factory()
    with factory() as db:
        task = db.get(ResearchTask, task_id)
        if task is None:
            print("Error: research task not found.", file=sys.stderr)
            return 1
        try:
            run = run_service.create_run(db, settings, task.owner_id, task.id)
        except AppError as exc:
            print(f"Error ({exc.code}): {exc}", file=sys.stderr)
            return 1
    print(f"Run {run.id} queued for task {task_id}.")
    if "--inline" in args:
        ctx = {"settings": settings, "session_factory": factory, "worker_id": runs.new_worker_id()}

        async def _inline() -> str:
            try:
                return await runs.execute_run(ctx, str(run.id))
            finally:
                await runs.close_pipeline(ctx)

        outcome = asyncio.run(_inline())
    else:
        job_id = asyncio.run(queue.send_run_job(settings, run))
        with factory() as db:
            queue.record_sent(db, run.id, job_id)
        outcome = (
            "enqueued" if job_id else "queued (Redis unavailable; the worker sweeper will send it)"
        )
    with factory() as db:
        final = db.get(TaskRun, run.id)
        task = db.get(ResearchTask, task_id)
        run_status = final.status if final is not None else "missing"
        task_status = task.status.value if task is not None else "missing"
        print(f"Outcome: {outcome}. Run status: {run_status}; task status: {task_status}.")
    return 0


def main(argv: list[str]) -> int:
    command = argv[0] if argv else ""
    try:
        if command == "generate-master-key":
            print(generate_master_key())
            return 0
        if command == "rotate-master-key":
            return _rotate()
        if command == "check-secrets":
            return _check()
        if command == "run-task":
            return _run_task(argv[1:])
    except (EncryptionNotConfiguredError, DecryptionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(__doc__)
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
