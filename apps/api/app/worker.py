"""ARQ worker entry point:  arq app.worker.WorkerSettings

Redis is only the queue; PostgreSQL (``task_runs``) is the source of truth. The ``sweep``
cron job runs at startup and every 30 seconds: it re-queues runs whose worker died (expired
lease) and re-sends job messages that Redis lost, so restarting Redis or the worker never
loses a run.
"""

from arq import cron
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.jobs.runs import execute_run, shutdown, startup, sweep

_settings = get_settings()
configure_logging(_settings.log_level, _settings.log_format)


class WorkerSettings:
    functions = [execute_run]
    cron_jobs = [cron(sweep, second={0, 30}, run_at_startup=True, unique=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = _settings.worker_max_jobs
    job_timeout = _settings.worker_job_timeout_seconds
    # Retries are decided by run_service (attempts in PostgreSQL), not by ARQ: a job that
    # ARQ re-delivers after a worker restart finds the run already handled and skips it.
    max_tries = 1
    allow_abort_jobs = True
    # Refreshes the Redis health-check key the Browser Manager reads as "worker online".
    health_check_interval = _settings.worker_health_check_seconds
