"""Migrations: upgrade from empty, downgrade, re-upgrade, and no drift from the models."""

import uuid
from collections.abc import Iterator

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.models import Base
from tests.conftest import TEST_DATABASE_URL, _ensure_database, alembic_config

AI_TABLES = {
    "secrets",
    "ai_providers",
    "ai_models",
    "model_routes",
    "ai_routing_policies",
    "usage_records",
}


@pytest.fixture
def scratch_url() -> Iterator[str]:
    name = f"pare_mig_{uuid.uuid4().hex[:8]}"
    url = make_url(TEST_DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    _ensure_database(url)
    yield url
    admin = create_engine(make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()
    alembic_config(TEST_DATABASE_URL)  # restore DATABASE_URL for the rest of the suite


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_downgrade_upgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    assert _tables(scratch_url) >= AI_TABLES

    command.downgrade(cfg, "0001")
    remaining = _tables(scratch_url)
    assert not (AI_TABLES & remaining)
    assert {"users", "projects", "research_tasks", "audit_events"} <= remaining

    command.upgrade(cfg, "head")
    assert _tables(scratch_url) >= AI_TABLES


def test_models_match_migrations(scratch_url: str) -> None:
    command.upgrade(alembic_config(scratch_url), "head")
    engine = create_engine(scratch_url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": True})
            assert compare_metadata(ctx, Base.metadata) == []
    finally:
        engine.dispose()


def test_constraints_reject_bad_data(scratch_url: str) -> None:
    command.upgrade(alembic_config(scratch_url), "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.scalar(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'a@b.c', 'A', 'x') RETURNING id"
                )
            )
        for bad in (
            "INSERT INTO ai_providers (id, owner_id, provider_type, display_name) "
            "VALUES (gen_random_uuid(), :u, 'not-a-provider', 'x')",
            "INSERT INTO ai_providers (id, owner_id, provider_type, display_name, health_state) "
            "VALUES (gen_random_uuid(), :u, 'openai', 'x', 'sparkling')",
        ):
            with pytest.raises(Exception, match="check constraint"), engine.begin() as conn:
                conn.execute(text(bad), {"u": uid})
    finally:
        engine.dispose()


def test_0003_downgrade_keeps_researcher_usage_history(scratch_url: str) -> None:
    """Rolling back 0003 relabels 'researcher' usage as 'default' instead of failing."""
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'm@example.com', 'M', 'x') RETURNING id"
                )
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO usage_records (id, owner_id, provider_type, provider_name, "
                    "model_identifier, role, purpose, call_id, attempt, outcome, latency_ms) "
                    "VALUES (gen_random_uuid(), :u, 'openai', 'P', 'm', 'researcher', "
                    "'completion', gen_random_uuid(), 1, 'success', 5)"
                ),
                {"u": uid},
            )
        command.downgrade(cfg, "0002")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT role FROM usage_records")).scalar() == "default"
            cols = {c["name"] for c in inspect(conn).get_columns("ai_models")}
            assert "capabilities" not in cols
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()


def test_0004_research_plans_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'p@example.com', 'P', 'x') RETURNING id"
                )
            ).scalar()
            tid = conn.execute(
                text(
                    "INSERT INTO research_tasks (id, owner_id, title, objective, hints) "
                    "VALUES (gen_random_uuid(), :u, 'T', 'Objective text', "
                    "'{\"target_count\": 5}'::jsonb) RETURNING id"
                ),
                {"u": uid},
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO research_plans (id, task_id, owner_id, version, schema_version, "
                    "status, source, content, content_hash, input_snapshot, validation, "
                    "planner_provider, planner_model, routing_role, prompt_version, generation) "
                    "VALUES (gen_random_uuid(), :t, :u, 1, 1, 'generated', 'generated', "
                    "'{\"title\": \"x\"}', repeat('a', 64), '{}', '{}', 'P', 'm', 'planner', "
                    "'planner-v1', '{}')"
                ),
                {"t": tid, "u": uid},
            )
        with pytest.raises(Exception, match="immutable"), engine.begin() as conn:
            conn.execute(text("UPDATE research_plans SET version = 2"))

        command.downgrade(cfg, "0003")
        with engine.connect() as conn:
            assert "research_plans" not in inspect(conn).get_table_names()
            cols = {c["name"] for c in inspect(conn).get_columns("research_tasks")}
            assert "hints" not in cols
            fn = conn.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname = 'research_plans_immutable'")
            ).scalar()
            assert fn == 0
            assert conn.execute(text("SELECT count(*) FROM research_tasks")).scalar() == 1
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()


def test_0005_approvals_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'a@example.com', 'A', 'x') RETURNING id"
                )
            ).scalar()
            tid = conn.execute(
                text(
                    "INSERT INTO research_tasks (id, owner_id, title, objective, status) "
                    "VALUES (gen_random_uuid(), :u, 'T', 'Objective text', 'approved') "
                    "RETURNING id"
                ),
                {"u": uid},
            ).scalar()
            pid = conn.execute(
                text(
                    "INSERT INTO research_plans (id, task_id, owner_id, version, schema_version, "
                    "status, source, content, content_hash, input_snapshot, validation, "
                    "planner_provider, planner_model, routing_role, prompt_version, generation) "
                    "VALUES (gen_random_uuid(), :t, :u, 1, 1, 'approved', 'edited', "
                    "'{\"title\": \"x\"}', repeat('a', 64), '{}', '{}', 'P', 'm', 'planner', "
                    "'planner-v1', '{}') RETURNING id"
                ),
                {"t": tid, "u": uid},
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO plan_approvals (id, plan_id, task_id, owner_id, plan_version, "
                    "content_hash, status, approved_by, limits_snapshot) VALUES "
                    "(gen_random_uuid(), :p, :t, :u, 1, repeat('a', 64), 'active', :u, '{}')"
                ),
                {"p": pid, "t": tid, "u": uid},
            )

        command.downgrade(cfg, "0004")
        with engine.connect() as conn:
            assert "plan_approvals" not in inspect(conn).get_table_names()
            row = conn.execute(text("SELECT status, source FROM research_plans")).one()
            assert tuple(row) == ("generated", "regenerated")
            task_status = conn.execute(text("SELECT status FROM research_tasks")).scalar()
            assert task_status == "awaiting_approval"
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert "plan_approvals" in inspect(conn).get_table_names()
    finally:
        engine.dispose()


def test_0005_backfills_superseded_versions(scratch_url: str) -> None:
    """Plans generated before the lifecycle existed: only each task's latest stays current."""
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "0004")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'b@example.com', 'B', 'x') RETURNING id"
                )
            ).scalar()
            tid = conn.execute(
                text(
                    "INSERT INTO research_tasks (id, owner_id, title, objective) "
                    "VALUES (gen_random_uuid(), :u, 'T', 'Objective text') RETURNING id"
                ),
                {"u": uid},
            ).scalar()
            for version in (1, 2, 3):
                conn.execute(
                    text(
                        "INSERT INTO research_plans (id, task_id, owner_id, version, "
                        "schema_version, status, source, content, content_hash, input_snapshot, "
                        "validation, planner_provider, planner_model, routing_role, "
                        "prompt_version, generation) VALUES (gen_random_uuid(), :t, :u, :v, 1, "
                        "'generated', 'generated', '{}', repeat('a', 64), '{}', '{}', 'P', 'm', "
                        "'planner', 'planner-v1', '{}')"
                    ),
                    {"t": tid, "u": uid, "v": version},
                )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT version, status FROM research_plans ORDER BY version")
            ).all()
            assert [tuple(r) for r in rows] == [
                (1, "superseded"),
                (2, "superseded"),
                (3, "generated"),
            ]
    finally:
        engine.dispose()


def test_0007_task_runs_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'a@example.com', 'A', 'x') RETURNING id"
                )
            ).scalar()
            tid = conn.execute(
                text(
                    "INSERT INTO research_tasks (id, owner_id, title, objective, status, "
                    "schedule_interval_minutes, next_run_at) VALUES (gen_random_uuid(), :u, "
                    "'T', 'Objective text', 'running', 60, now()) RETURNING id"
                ),
                {"u": uid},
            ).scalar()
            pid = conn.execute(
                text(
                    "INSERT INTO research_plans (id, task_id, owner_id, version, schema_version, "
                    "status, source, content, content_hash, input_snapshot, validation, "
                    "planner_provider, planner_model, routing_role, prompt_version, generation) "
                    "VALUES (gen_random_uuid(), :t, :u, 1, 1, 'approved', 'generated', "
                    "'{\"title\": \"x\"}', repeat('a', 64), '{}', '{}', 'P', 'm', 'planner', "
                    "'planner-v2', '{}') RETURNING id"
                ),
                {"t": tid, "u": uid},
            ).scalar()
            aid = conn.execute(
                text(
                    "INSERT INTO plan_approvals (id, plan_id, task_id, owner_id, plan_version, "
                    "content_hash, status, approved_by, limits_snapshot) VALUES "
                    "(gen_random_uuid(), :p, :t, :u, 1, repeat('a', 64), 'active', :u, '{}') "
                    "RETURNING id"
                ),
                {"p": pid, "t": tid, "u": uid},
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO task_runs (id, owner_id, task_id, plan_id, approval_id, "
                    "plan_version, content_hash, status, trigger, max_attempts, attempt, "
                    "lease_owner, lease_expires_at) VALUES (gen_random_uuid(), :u, :t, :p, :a, "
                    "1, repeat('a', 64), 'running', 'manual', 3, 1, 'w1', now())"
                ),
                {"u": uid, "t": tid, "p": pid, "a": aid},
            )

        command.downgrade(cfg, "0006")
        with engine.connect() as conn:
            assert "task_runs" not in inspect(conn).get_table_names()
            columns = {c["name"] for c in inspect(conn).get_columns("research_tasks")}
            assert not {"schedule_interval_minutes", "next_run_at"} & columns
            # Without runs behind it, the task returns to 'approved' (approval kept).
            assert conn.execute(text("SELECT status FROM research_tasks")).scalar() == "approved"
            assert conn.execute(text("SELECT status FROM plan_approvals")).scalar() == "active"
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert "task_runs" in inspect(conn).get_table_names()
    finally:
        engine.dispose()


def test_0008_captured_sources_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.begin() as conn:
            uid = conn.execute(
                text(
                    "INSERT INTO users (id, email, display_name, password_hash) "
                    "VALUES (gen_random_uuid(), 'a@example.com', 'A', 'x') RETURNING id"
                )
            ).scalar()
            tid = conn.execute(
                text(
                    "INSERT INTO research_tasks (id, owner_id, title, objective, status) "
                    "VALUES (gen_random_uuid(), :u, 'T', 'Objective text', 'running') RETURNING id"
                ),
                {"u": uid},
            ).scalar()
            pid = conn.execute(
                text(
                    "INSERT INTO research_plans (id, task_id, owner_id, version, schema_version, "
                    "status, source, content, content_hash, input_snapshot, validation, "
                    "planner_provider, planner_model, routing_role, prompt_version, generation) "
                    "VALUES (gen_random_uuid(), :t, :u, 1, 1, 'approved', 'generated', "
                    "'{\"title\": \"x\"}', repeat('a', 64), '{}', '{}', 'P', 'm', 'planner', "
                    "'planner-v2', '{}') RETURNING id"
                ),
                {"t": tid, "u": uid},
            ).scalar()
            aid = conn.execute(
                text(
                    "INSERT INTO plan_approvals (id, plan_id, task_id, owner_id, plan_version, "
                    "content_hash, status, approved_by, limits_snapshot) VALUES "
                    "(gen_random_uuid(), :p, :t, :u, 1, repeat('a', 64), 'active', :u, '{}') "
                    "RETURNING id"
                ),
                {"p": pid, "t": tid, "u": uid},
            ).scalar()
            rid = conn.execute(
                text(
                    "INSERT INTO task_runs (id, owner_id, task_id, plan_id, approval_id, "
                    "plan_version, content_hash, status, trigger, max_attempts, attempt, "
                    "lease_owner, lease_expires_at) VALUES (gen_random_uuid(), :u, :t, :p, :a, "
                    "1, repeat('a', 64), 'running', 'manual', 3, 1, 'w1', now()) RETURNING id"
                ),
                {"u": uid, "t": tid, "p": pid, "a": aid},
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO captured_sources (id, run_id, task_id, owner_id, citation_number, "
                    "url, method, status, content_hash, extracted_text) VALUES "
                    "(gen_random_uuid(), :r, :t, :u, 1, 'https://e.com/', 'browser', 'captured', "
                    "repeat('b', 64), 'text')"
                ),
                {"r": rid, "t": tid, "u": uid},
            )
            conn.execute(
                text(
                    "INSERT INTO domain_rate_limits (domain, next_allowed_at) "
                    "VALUES ('e.com', now())"
                )
            )
        with pytest.raises(Exception, match="immutable"), engine.begin() as conn:
            conn.execute(text("UPDATE captured_sources SET extracted_text = 'changed'"))

        command.downgrade(cfg, "0007")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert not {"captured_sources", "domain_rate_limits"} & tables
            assert "task_runs" in tables
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM pg_proc WHERE proname = 'captured_sources_immutable'"
                    )
                ).scalar()
                == 0
            )
        command.upgrade(cfg, "head")
        assert {"captured_sources", "domain_rate_limits"} <= _tables(scratch_url)
    finally:
        engine.dispose()


def test_0009_extraction_reports_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    new_tables = {"source_extractions", "extracted_claims", "reports"}
    assert new_tables <= _tables(scratch_url)
    engine = create_engine(scratch_url)
    try:
        with engine.connect() as conn:
            triggers = set(
                conn.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars()
            )
        assert {
            "reports_citation_guard",
            "reports_immutable",
            "extracted_claims_immutable",
            "source_extractions_immutable",
        } <= triggers

        command.downgrade(cfg, "0008")
        with engine.connect() as conn:
            assert not new_tables & set(inspect(conn).get_table_names())
            functions = set(
                conn.execute(
                    text(
                        "SELECT proname FROM pg_proc WHERE proname IN "
                        "('reports_citation_guard', 'pare_reject_update')"
                    )
                ).scalars()
            )
            assert functions == set()
        assert "captured_sources" in _tables(scratch_url)
        command.upgrade(cfg, "head")
        assert new_tables <= _tables(scratch_url)
    finally:
        engine.dispose()


def test_0010_run_schedules_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)
    try:
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("research_tasks")}
            assert {"max_runs", "runs_completed"} <= columns
            indexes = {i["name"] for i in inspect(conn).get_indexes("research_tasks")}
            assert "ix_research_tasks_next_run_at" in indexes
            user = conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, display_name) VALUES "
                    "(gen_random_uuid(), 'm@example.com', 'x', 'M') RETURNING id"
                )
            ).scalar_one()
            insert = text(
                "INSERT INTO research_tasks (id, owner_id, title, objective, max_runs) "
                "VALUES (gen_random_uuid(), :u, 't', 'objective text', :m)"
            )
            conn.execute(insert, {"u": user, "m": 1})
            with pytest.raises(IntegrityError):
                conn.execute(insert, {"u": user, "m": 0})
            conn.rollback()

        command.downgrade(cfg, "0009")
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("research_tasks")}
            assert not {"max_runs", "runs_completed"} & columns
            assert {"schedule_interval_minutes", "next_run_at"} <= columns  # 0007's stay
            indexes = {i["name"] for i in inspect(conn).get_indexes("research_tasks")}
            assert "ix_research_tasks_next_run_at" not in indexes
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()


def test_0011_source_recent_index_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)

    def indexes() -> dict[str, list[str]]:
        with engine.connect() as conn:
            return {
                i["name"]: i["column_names"] for i in inspect(conn).get_indexes("captured_sources")
            }

    try:
        assert indexes()["ix_captured_sources_owner_fetched_at"] == ["owner_id", "fetched_at"]
        command.downgrade(cfg, "0010")
        assert "ix_captured_sources_owner_fetched_at" not in indexes()
        assert "ix_captured_sources_owner_task" in indexes()  # 0008's index stays
        command.upgrade(cfg, "head")
        assert "ix_captured_sources_owner_fetched_at" in indexes()
    finally:
        engine.dispose()


def test_0012_report_messages_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)

    def state() -> tuple[bool, set[str]]:
        with engine.connect() as conn:
            exists = inspect(conn).has_table("report_messages")
            triggers = set(
                conn.execute(
                    text("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'report_messages_%'")
                ).scalars()
            )
            return exists, triggers

    try:
        assert state() == (True, {"report_messages_guard", "report_messages_immutable"})
        command.downgrade(cfg, "0011")
        assert state() == (False, set())
        with engine.connect() as conn:
            assert not conn.execute(
                text("SELECT 1 FROM pg_proc WHERE proname = 'report_messages_guard'")
            ).first()
            # 0009's shared function stays for the other immutable tables.
            assert conn.execute(
                text("SELECT 1 FROM pg_proc WHERE proname = 'pare_reject_update'")
            ).first()
        command.upgrade(cfg, "head")
        assert state()[0]
    finally:
        engine.dispose()


def test_0013_and_0014_upgrade_and_downgrade(scratch_url: str) -> None:
    cfg = alembic_config(scratch_url)
    command.upgrade(cfg, "head")
    engine = create_engine(scratch_url)

    def state() -> tuple[bool, bool]:
        with engine.connect() as conn:
            insp = inspect(conn)
            paused = "schedule_paused_at" in {c["name"] for c in insp.get_columns("research_tasks")}
            return paused, insp.has_table("run_changes")

    try:
        assert state() == (True, True)
        command.downgrade(cfg, "0013")
        assert state() == (True, False)
        with engine.connect() as conn:
            assert not conn.execute(
                text("SELECT 1 FROM pg_proc WHERE proname = 'run_changes_guard'")
            ).first()
        command.downgrade(cfg, "0012")
        assert state() == (False, False)
        command.upgrade(cfg, "head")
        assert state() == (True, True)
    finally:
        engine.dispose()
