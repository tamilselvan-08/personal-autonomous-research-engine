"""Test fixtures. Tests run against a real PostgreSQL database (never SQLite).

Set TEST_DATABASE_URL to point at a disposable database. It is created if missing,
migrated with Alembic once per session, and truncated between tests.
"""

import os
import secrets
import socket
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://pare:pare@localhost:5432/pare_test"
)

# Configure the app before it is imported anywhere.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault("JWT_SECRET", secrets.token_urlsafe(48))
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["ALLOW_REGISTRATION"] = "true"
# A fixed test-only key-encryption key (32 zero-padded bytes, never used outside tests).
os.environ["SECRETS_MASTER_KEY"] = "dGVzdC1vbmx5LWtleS1lbmNyeXB0aW9uLWtleS0zMmI"
os.environ["SECRETS_MASTER_KEY_ID"] = "test1"
os.environ.pop("SECRETS_PREVIOUS_KEYS", None)

from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from alembic import command  # noqa: E402
from app.core.config import Settings  # noqa: E402

# Tests must never read a developer's apps/api/.env: it can hold a real database URL and
# real secrets, and would make results depend on the machine.
Settings.model_config["env_file"] = None

# Real provider hosts. No automated test may reach them (only the opt-in live checks).
_PROVIDER_HOSTS = (
    ".openai.com",
    ".anthropic.com",
    "googleapis.com",
    ".deepseek.com",
    ".x.ai",
    ".mistral.ai",
)


@pytest.fixture(autouse=True, scope="session")
def _block_provider_network() -> Iterator[None]:
    """Fail fast if any code path bypasses the mocked transport and goes to a provider."""
    if os.environ.get("PARE_LIVE_TESTS") == "1":
        yield
        return
    real = socket.getaddrinfo

    def guarded(host, *args, **kwargs):  # type: ignore[no-untyped-def]
        if isinstance(host, str) and host.lower().rstrip(".").endswith(_PROVIDER_HOSTS):
            raise OSError(f"tests must not contact real provider hosts ({host})")
        return real(host, *args, **kwargs)

    socket.getaddrinfo = guarded  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.getaddrinfo = real  # type: ignore[assignment]


API_ROOT = Path(__file__).resolve().parents[1]
TABLES = [
    "report_messages",
    "run_changes",
    "reports",
    "extracted_claims",
    "source_extractions",
    "captured_sources",
    "domain_rate_limits",
    "task_runs",
    "password_reset_tokens",
    "usage_records",
    "model_routes",
    "ai_routing_policies",
    "ai_models",
    "ai_providers",
    "secrets",
    "audit_events",
    "research_plans",
    "research_tasks",
    "projects",
    "users",
]


def _ensure_database(url: str) -> None:
    parsed = make_url(url)
    admin = create_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": parsed.database}
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{parsed.database}"'))
    admin.dispose()


def alembic_config(url: str) -> Config:
    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_ROOT / "alembic"))
    os.environ["DATABASE_URL"] = url
    return cfg


@pytest.fixture(scope="session", autouse=True)
def _database() -> Iterator[None]:
    _ensure_database(TEST_DATABASE_URL)
    command.upgrade(alembic_config(TEST_DATABASE_URL), "head")
    yield


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    from app.core.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    from app.api.v1.routes import auth as auth_routes

    if auth_routes._login_limiter is not None:
        auth_routes._login_limiter.reset()
    if auth_routes._reset_limiter is not None:
        auth_routes._reset_limiter.reset()
    if auth_routes._reset_use_limiter is not None:
        auth_routes._reset_use_limiter.reset()
    from app.api.v1.routes import ai_providers as ai_routes

    if ai_routes._test_limiter is not None:
        ai_routes._test_limiter.reset()
    from app.api.v1.routes import runs as run_routes

    if run_routes._start_limiter is not None:
        run_routes._start_limiter.reset()
    if run_routes._ask_limiter is not None:
        run_routes._ask_limiter.reset()
    run_routes._streams.clear()


@pytest.fixture
def app():  # type: ignore[no-untyped-def]
    from app.core.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    return create_app()


@pytest.fixture
def make_client(app) -> Callable[..., TestClient]:  # type: ignore[no-untyped-def]
    def _make(csrf: bool = True) -> TestClient:
        headers = {"X-PARE-CSRF": "1"} if csrf else {}
        return TestClient(app, headers=headers)

    return _make


@pytest.fixture
def client(make_client) -> TestClient:  # type: ignore[no-untyped-def]
    return make_client()


def register(
    client: TestClient,
    email: str = "priya@example.com",
    password: str = "correct-horse-42",
    display_name: str = "Priya",
) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": display_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def auth_client(make_client) -> TestClient:  # type: ignore[no-untyped-def]
    c = make_client()
    register(c)
    return c


@pytest.fixture
def other_client(make_client) -> TestClient:  # type: ignore[no-untyped-def]
    c = make_client()
    register(c, email="dev@example.com", display_name="Dev")
    return c


@pytest.fixture
def db_session():  # type: ignore[no-untyped-def]
    from app.core.db import get_session_factory

    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


# --- approved tasks for run tests (test_task_runs, test_run_sources) ------------------------

OBJECTIVE = "Identify AI startups headquartered in Bengaluru with public funding data."


@pytest.fixture
def adapter(app):  # type: ignore[no-untyped-def]
    from app.ai.router import ModelRouter
    from app.api.v1.routes.plans import get_ai_service
    from app.core.config import get_settings
    from app.core.db import get_session_factory
    from app.services.ai_service import AIService
    from tests.ai_helpers import ScriptedAdapter

    scripted = ScriptedAdapter()
    app.dependency_overrides[get_ai_service] = lambda: AIService(
        ModelRouter(
            get_session_factory(), get_settings(), lambda spec: scripted, sleep=lambda s: None
        )
    )
    yield scripted
    app.dependency_overrides.pop(get_ai_service, None)


def approved_task(client, adapter) -> dict:  # type: ignore[no-untyped-def]
    from tests.ai_helpers import API, add_provider, set_chain
    from tests.plan_fixtures import draft_json

    p = add_provider(client, "Planner AI", "plan-model", supports_json=True)
    set_chain(client, [p["models"][0]["id"]], role="planner")
    task = client.post(
        f"{API}/tasks",
        json={"title": "Bengaluru AI startups", "objective": OBJECTIVE},
    ).json()
    adapter.script("plan-model", [draft_json()] * 3)
    plan = client.post(f"{API}/tasks/{task['id']}/plans/generate").json()
    plan = client.post(
        f"{API}/research-plans/{plan['id']}/review-decision",
        json={"action": "start_review", "expected_status": "generated"},
    ).json()
    approval = client.post(
        f"{API}/research-plans/{plan['id']}/approve",
        json={"plan_version": 1, "content_hash": plan["content_hash"], "confirm": True},
    )
    assert approval.status_code == 201, approval.text
    return {"task": task, "plan": plan, "approval": approval.json()}


@pytest.fixture
def approved(auth_client, adapter) -> dict:  # type: ignore[no-untyped-def]
    return approved_task(auth_client, adapter)


@pytest.fixture
def settings():  # type: ignore[no-untyped-def]
    from app.core.config import get_settings

    return get_settings()


@pytest.fixture
def factory():  # type: ignore[no-untyped-def]
    from app.core.db import get_session_factory

    return get_session_factory()


@pytest.fixture
def ai(adapter, settings):  # type: ignore[no-untyped-def]
    """The real AIService and ModelRouter over ScriptedAdapter (run steps that call the AI)."""
    from app.ai.router import ModelRouter
    from app.core.db import get_session_factory
    from app.services.ai_service import AIService

    return AIService(
        ModelRouter(get_session_factory(), settings, lambda spec: adapter, sleep=lambda s: None)
    )


@pytest.fixture
def models(auth_client) -> None:  # type: ignore[no-untyped-def]
    """Extractor and report-writer models: "extract-model" and "report-model"."""
    from tests.ai_helpers import add_provider, set_chain

    ext = add_provider(auth_client, "Extractor AI", "extract-model", supports_json=True)
    set_chain(auth_client, [ext["models"][0]["id"]], role="extractor")
    rep = add_provider(auth_client, "Writer AI", "report-model", supports_json=True)
    set_chain(auth_client, [rep["models"][0]["id"]], role="summarizer")
