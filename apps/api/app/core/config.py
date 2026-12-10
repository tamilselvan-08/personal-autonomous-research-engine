"""Application configuration loaded from environment variables.

All settings come from the environment (or a local `.env` file in development).
Secrets are never given defaults that would work in production.
"""

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

APP_VERSION = "0.2.0"

_PLACEHOLDER_SECRETS = {"change-me", "changeme", "replace-me", "CHANGE_ME_TO_A_LONG_RANDOM_STRING"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "PARE"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"

    database_url: str = Field(
        default="postgresql+psycopg://pare:pare@localhost:5432/pare",
        description="SQLAlchemy URL. Use the psycopg (v3) driver.",
    )
    database_echo: bool = False

    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_ttl_minutes: int = Field(default=720, ge=5, le=60 * 24 * 7)

    session_cookie_name: str = "pare_session"
    session_cookie_secure: bool = False  # True when served over HTTPS

    # NoDecode: accept comma-separated env values ("a,b") as well as JSON lists.
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1", "api", "testserver"]

    bcrypt_rounds: int = Field(default=12, ge=4, le=15)

    allow_registration: bool = True
    login_rate_limit_per_minute: int = Field(default=10, ge=1)

    # --- Password reset & email ---------------------------------------------------------
    # Where the web app is served: reset links point here.
    web_base_url: str = "http://localhost:3000"
    password_reset_token_minutes: int = Field(default=30, ge=15, le=30)
    # Requests per 15 minutes, per client IP and per email address.
    password_reset_rate_limit: int = Field(default=5, ge=1)
    # SMTP for outgoing email. Without SMTP_HOST no email is sent; in development the reset
    # link is written to the API log instead.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "PARE <no-reply@localhost>"
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=10.0, ge=1, le=120)

    # --- Credential encryption (AI provider API keys) -------------------------------
    # Key-encryption key (KEK): 32 random bytes, base64/base64url encoded. Kept only in the
    # environment, never in the database. Without it, provider features are unavailable.
    secrets_master_key: SecretStr | None = None
    secrets_master_key_id: str = Field(default="k1", pattern=r"^[A-Za-z0-9_\-]{1,32}$")
    # Previous KEKs kept for decryption during rotation: "k1:<base64>,k0:<base64>".
    secrets_previous_keys: SecretStr | None = None

    # --- AI provider calls ------------------------------------------------------------
    ai_request_timeout_seconds: float = Field(default=60.0, ge=1, le=600)
    ai_connection_test_timeout_seconds: float = Field(default=20.0, ge=1, le=120)
    ai_connection_test_rate_limit_per_minute: int = Field(default=6, ge=1)

    # --- Research planner (Phase 3) -----------------------------------------------------
    planner_timeout_seconds: float = Field(default=180.0, ge=10, le=900)
    planner_max_output_tokens: int = Field(default=8000, ge=1000, le=32000)
    # Repair attempts per model when the reply fails validation (PRD FR-PLN-001: 2).
    planner_max_repairs: int = Field(default=2, ge=0, le=3)
    # A task stuck in 'planning' longer than this (e.g. after a crash) may be re-planned.
    planner_stale_after_minutes: int = Field(default=15, ge=1, le=240)
    # Defaults used when neither the user nor the planner sets a limit, and ceilings the
    # planner can never exceed. User hard limits are never raised.
    plan_default_max_target_entities: int = Field(default=50, ge=1)
    plan_default_max_pages_per_entity: int = Field(default=10, ge=1)
    plan_default_max_depth: int = Field(default=2, ge=0)
    plan_default_max_execution_minutes: int = Field(default=120, ge=1)
    plan_default_max_ai_cost_usd: float = Field(default=5.0, ge=0)
    plan_ceiling_max_target_entities: int = Field(default=1000, ge=1)
    plan_ceiling_max_subtasks: int = Field(default=20, ge=1)
    plan_ceiling_max_search_queries: int = Field(default=60, ge=1)
    plan_ceiling_max_pages_per_entity: int = Field(default=50, ge=1)
    plan_ceiling_max_depth: int = Field(default=4, ge=0)
    plan_ceiling_max_execution_minutes: int = Field(default=1440, ge=1)
    plan_ceiling_max_ai_cost_usd: float = Field(default=100.0, ge=0)

    # --- Background jobs (Redis + ARQ) and search ----------------------------------------
    # Redis is only the job queue: PostgreSQL (task_runs) is the source of truth.
    redis_url: str = "redis://localhost:6379/0"
    searxng_url: str = "http://localhost:8888"
    # A running run's worker lease; heartbeats extend it. An expired lease = worker lost.
    run_lease_seconds: int = Field(default=120, ge=10, le=3600)
    run_max_attempts: int = Field(default=3, ge=1, le=10)
    # Re-enqueue a queued run whose job message is older than this (lost Redis job).
    run_requeue_after_seconds: int = Field(default=300, ge=30, le=86400)
    run_retry_backoff_seconds: int = Field(default=30, ge=0, le=3600)
    worker_max_jobs: int = Field(default=4, ge=1, le=64)
    worker_job_timeout_seconds: int = Field(default=3600, ge=60, le=86400)
    # How often a worker checks whether its running run was cancelled (a cheap read).
    run_cancel_check_seconds: float = Field(default=2.0, ge=0.5, le=30)
    # ARQ refreshes its Redis health-check key this often; the Browser Manager reads it.
    worker_health_check_seconds: int = Field(default=30, ge=5, le=3600)

    # --- Search and fetching (migration 0008) -------------------------------------------
    searxng_timeout_seconds: float = Field(default=15.0, ge=1, le=120)
    search_results_per_query: int = Field(default=10, ge=1, le=50)
    # Most sources one run reads (also capped by the plan's entities x pages per entity).
    run_max_sources: int = Field(default=30, ge=1, le=1000)
    fetch_timeout_seconds: float = Field(default=20.0, ge=2, le=120)
    fetch_max_bytes: int = Field(default=5_000_000, ge=10_000, le=50_000_000)
    fetch_max_text_chars: int = Field(default=200_000, ge=1_000, le=2_000_000)
    # Minimum seconds between requests to one registrable domain, across all workers
    # (PRD default 0.5 requests/s). robots.txt Crawl-delay raises it, never lowers it.
    fetch_domain_interval_seconds: float = Field(default=2.0, ge=0.1, le=600)
    fetch_allowed_ports: Annotated[list[int], NoDecode] = [80, 443]
    robots_cache_seconds: int = Field(default=3600, ge=60, le=86400)
    fetch_user_agent: str = "PAREBot/0.1 (personal research engine)"
    # Report export: a Unicode TrueType font for PDFs (a "-Bold.ttf" sibling is used if
    # present). Unset: DejaVu Sans or Arial if installed, else reportlab's bundled Vera.
    pdf_font_path: str | None = None
    # Product token matched against robots.txt User-agent lines.
    robots_product_name: str = "PAREBot"

    # --- Extraction and reports (migration 0009) ----------------------------------------
    # Page text shown to the extractor (the verbatim check always uses the full stored text).
    extract_max_source_chars: int = Field(default=30_000, ge=1_000, le=200_000)
    extract_max_output_tokens: int = Field(default=4000, ge=256, le=32_000)
    report_max_output_tokens: int = Field(default=6000, ge=256, le=32_000)
    # Drafts the report writer may produce before the run fails with REPORT_REJECTED.
    report_max_format_attempts: int = Field(default=2, ge=1, le=5)
    ai_step_timeout_seconds: float = Field(default=120.0, ge=10, le=900)

    # Execution API and schedules (migration 0010).
    run_start_rate_limit_per_minute: int = Field(default=10, ge=1)
    # Follow-up questions on reports (migration 0012).
    followup_rate_limit_per_minute: int = Field(default=10, ge=1)
    run_events_poll_seconds: float = Field(default=1.0, ge=0.05, le=30)
    run_events_heartbeat_seconds: float = Field(default=15.0, ge=1, le=120)
    run_events_max_seconds: float = Field(default=1800.0, ge=1, le=86400)
    run_events_max_streams_per_user: int = Field(default=5, ge=1, le=100)
    schedule_batch_size: int = Field(default=50, ge=1, le=1000)

    public_api_base_url: str = "http://localhost:8000"
    default_timezone: str = "UTC"

    @field_validator("jwt_secret")
    @classmethod
    def _reject_placeholder_secret(cls, value: str) -> str:
        if value.strip() in _PLACEHOLDER_SECRETS:
            raise ValueError(
                "JWT_SECRET is still the placeholder value. Run scripts/setup-env "
                "or set a random string of at least 32 characters."
            )
        return value

    @field_validator("cors_origins", "allowed_hosts", "fetch_allowed_ports", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                return json.loads(stripped)
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
