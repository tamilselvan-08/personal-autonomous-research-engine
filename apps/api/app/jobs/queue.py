"""Sending run job messages from outside the worker (API, CLI).

Best effort by design: if Redis is unreachable the run simply stays ``queued`` in PostgreSQL
and the worker's sweeper sends the message later. Never fails the caller's request.
"""

import dataclasses
import logging
import uuid

from arq import create_pool
from arq.connections import RedisSettings
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import TaskRun
from app.services import run_service

logger = logging.getLogger("pare.queue")


async def send_run_job(settings: Settings, run: TaskRun) -> str | None:
    """Enqueue ``execute_run`` for the run's current attempt. Returns the job id, or None."""
    job_id = run_service.job_id_for(run)
    # Fail fast: an API request must not wait on arq's default connection retries.
    redis = dataclasses.replace(
        RedisSettings.from_dsn(settings.redis_url), conn_timeout=2, conn_retries=0
    )
    try:
        pool = await create_pool(redis)
    except Exception:
        logger.warning("redis unavailable; the sweeper will enqueue run %s", run.id)
        return None
    try:
        defer = run.scheduled_for if run.scheduled_for > run_service.utcnow() else None
        await pool.enqueue_job("execute_run", str(run.id), _job_id=job_id, _defer_until=defer)
    except Exception:
        logger.warning("enqueue failed; the sweeper will enqueue run %s", run.id)
        return None
    finally:
        await pool.aclose()
    return job_id


def record_sent(db: Session, run_id: uuid.UUID, job_id: str | None) -> None:
    if job_id is not None:
        run_service.mark_enqueued(db, run_id, job_id)
