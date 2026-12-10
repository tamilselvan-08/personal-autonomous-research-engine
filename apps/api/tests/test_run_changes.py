# ruff: noqa: F811 - pytest fixtures imported from other test modules
"""What changed since the previous completed run (migration 0014) on real PostgreSQL.

Two runs of the same task read the same URLs; the second run's pages say 12 instead of 10
million dollars. The summary model goes through the real AIService with ScriptedAdapter.
"""

import json
import re
import uuid

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app.models import RunChange
from app.services.change_prompt import CHANGES_PROMPT_VERSION
from tests.ai_helpers import API
from tests.run_fakes import FakeFetcher
from tests.test_run_reports import UNTRUSTED, _prompts, _run, claim, draft, reply
from tests.test_runs_api import sender  # noqa: F401 - fixture


def _text(amount: int):  # type: ignore[no-untyped-def]
    return lambda url: f"Main text of {url}. Acme raised {amount} million dollars."


def _funding(amount: int) -> str:
    return reply(
        claim(
            "total_funding_usd",
            f"{amount} million dollars",
            f"Acme raised {amount} million dollars",
        )
    )


def _summary(headline: str, *bullets: str) -> str:
    return json.dumps({"headline": headline, "bullets": list(bullets) or [headline]})


GOOD = _summary(
    "Acme's funding changed [S1][P1].", "Acme now reports 12 million dollars, up from 10 [S1][P1]."
)


def _two_runs(factory, settings, approved, ai, adapter, *summaries):  # type: ignore[no-untyped-def]
    adapter.script("extract-model", [_funding(10), reply()])
    adapter.script("report-model", [draft("Acme raised 10 million dollars [S1].")])
    first, _, outcome = _run(
        factory, settings, approved, ai, fetcher=FakeFetcher(text_for=_text(10))
    )
    assert outcome == "completed"
    adapter.script("extract-model", [_funding(12), reply()])
    adapter.script("report-model", [draft("Acme raised 12 million dollars [S1]."), *summaries])
    second, _, outcome = _run(
        factory, settings, approved, ai, fetcher=FakeFetcher(text_for=_text(12))
    )
    assert outcome == "completed"
    return first, second


def _row(factory, run_id) -> RunChange | None:  # type: ignore[no-untyped-def]
    with factory() as db:
        return db.get(RunChange, run_id)


def test_second_run_stores_the_diff_and_a_guarded_summary(  # type: ignore[no-untyped-def]
    approved, auth_client, adapter, ai, models, factory, settings
) -> None:
    first, second = _two_runs(factory, settings, approved, ai, adapter, GOOD)
    assert _row(factory, first.id) is None  # the first run has nothing to compare with
    row = _row(factory, second.id)
    assert row is not None and row.previous_run_id == first.id
    assert row.prompt_version == CHANGES_PROMPT_VERSION
    assert row.summary_markdown == (
        "Acme's funding changed [S1][P1].\n\n- Acme now reports 12 million dollars, up from 10 "
        "[S1][P1]."
    )
    assert row.diff["counts"]["changed_values"] == 1
    assert row.diff["changed_values"][0]["previous_value"] == "10 million dollars"
    assert row.diff["counts"]["changed_sources"] >= 1  # same URL, new content hash

    # The prompt holds only the diff, inside one untrusted block.
    prompt = _prompts(adapter, "report-model")[-1][-1].content
    blocks = UNTRUSTED.findall(prompt)
    assert len(blocks) == 1
    assert json.loads(blocks[0][1])["changes"]["counts"] == row.diff["counts"]

    r = auth_client.get(f"{API}/runs/{second.id}/changes")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["previous_run"]["id"] == str(first.id)
    assert body["summary_markdown"] == row.summary_markdown
    assert set(body["sources"]) >= {"S1"} and set(body["previous_sources"]) >= {"P1"}
    assert all(re.fullmatch(r"P\d+", k) for k in body["previous_sources"])

    r = auth_client.get(f"{API}/runs/{first.id}/changes")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NO_PREVIOUS_RUN"


def test_a_rejected_summary_keeps_the_plain_diff(  # type: ignore[no-untyped-def]
    approved, adapter, ai, models, factory, settings
) -> None:
    bad = _summary("Funding went up [S9].", "Expect more next year.")
    _, second = _two_runs(factory, settings, approved, ai, adapter, bad, bad)
    row = _row(factory, second.id)
    assert row is not None and row.summary_markdown is None
    assert row.diff["counts"]["changed_values"] == 1
    retry = _prompts(adapter, "report-model")[-1][-1].content
    assert "UNRESOLVED_CITATION: [S9]" in retry and "UNCITED_FINDING" in retry


def test_a_model_failure_never_fails_the_run(  # type: ignore[no-untyped-def]
    approved, adapter, ai, models, factory, settings
) -> None:
    # Nothing scripted for the summary: the model's replies can't be read.
    _, second = _two_runs(factory, settings, approved, ai, adapter)
    row = _row(factory, second.id)
    assert row is not None and row.summary_markdown is None


def test_owner_only_and_computed_on_the_fly_for_older_runs(  # type: ignore[no-untyped-def]
    approved, auth_client, other_client, adapter, ai, models, factory, settings
) -> None:
    _, second = _two_runs(factory, settings, approved, ai, adapter, GOOD)
    assert other_client.get(f"{API}/runs/{second.id}/changes").status_code == 404
    with factory() as db:
        db.execute(delete(RunChange).where(RunChange.run_id == second.id))
        db.commit()
    body = auth_client.get(f"{API}/runs/{second.id}/changes").json()
    assert body["summary_markdown"] is None
    assert body["counts"]["changed_values"] == 1


@pytest.mark.parametrize(
    "summary",
    ["Funding changed [P99].", "Funding changed [S1] https://evil.example/", "See [x](y) [S1]."],
)
def test_the_trigger_rechecks_ids_and_links(  # type: ignore[no-untyped-def]
    approved, adapter, ai, models, factory, settings, summary
) -> None:
    first, second = _two_runs(factory, settings, approved, ai, adapter, GOOD)
    with factory() as db:
        db.execute(delete(RunChange).where(RunChange.run_id == second.id))
        db.commit()
        db.add(
            RunChange(
                run_id=second.id,
                previous_run_id=first.id,
                owner_id=second.owner_id,
                diff={"counts": {}},
                summary_markdown=summary,
            )
        )
        with pytest.raises(DBAPIError):
            db.commit()


def test_rows_are_append_only_and_compare_one_task(  # type: ignore[no-untyped-def]
    approved, adapter, ai, models, factory, settings
) -> None:
    first, second = _two_runs(factory, settings, approved, ai, adapter, GOOD)
    with factory() as db, pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE run_changes SET summary_markdown = NULL WHERE run_id = :id"),
            {"id": second.id},
        )
    with factory() as db:
        db.add(
            RunChange(
                run_id=first.id,
                previous_run_id=first.id,
                owner_id=first.owner_id,
                diff={"counts": {}},
            )
        )
        with pytest.raises(DBAPIError):
            db.commit()
    with factory() as db:
        assert db.scalar(select(RunChange.run_id).where(RunChange.run_id == uuid.uuid4())) is None
