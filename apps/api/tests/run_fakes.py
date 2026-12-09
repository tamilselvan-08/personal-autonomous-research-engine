"""Fake searcher, fetcher and AI for run tests: no network, no browser, no model."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from app.fetch.extract import content_hash
from app.fetch.fetcher import FetchOutcome
from app.models.enums import SourceStatus
from app.search.searxng import SearchHit, SearchUnavailableError


def page_text(url: str) -> str:
    return f"Main text of {url}. Acme raised 10 million dollars."


class FakeSearcher:
    """Returns ``per_query`` hits for each query; URLs are derived from the query."""

    def __init__(self, per_query: int = 3, fail_on: Callable[[str, int], bool] | None = None):
        self.per_query = per_query
        self.fail_on = fail_on
        self.calls: list[str] = []

    async def search(self, query: str, *, page: int = 1, limit: int = 10) -> list[SearchHit]:
        self.calls.append(query)
        if self.fail_on and self.fail_on(query, len(self.calls)):
            raise SearchUnavailableError("SearXNG answered HTTP 502")
        slug = "-".join(query.lower().split())
        return [
            SearchHit(
                url=f"https://site{i}.example.com/{slug}",
                title=f"{query} {i}",
                snippet="",
                engine="duckduckgo",
                rank=i,
                query=query,
            )
            for i in range(1, min(self.per_query, limit) + 1)
        ]


class FakeFetcher:
    """Captures every page unless told otherwise via ``statuses`` (url substring -> status)."""

    def __init__(
        self,
        statuses: dict[str, SourceStatus] | None = None,
        on_fetch: Callable[[str, int], None] | None = None,
        text_for: Callable[[str], str] = page_text,
    ):
        self.statuses = statuses or {}
        self.on_fetch = on_fetch
        self.text_for = text_for
        self.calls: list[str] = []

    async def fetch(self, url: str) -> FetchOutcome:
        self.calls.append(url)
        if self.on_fetch:
            self.on_fetch(url, len(self.calls))
        for needle, status in self.statuses.items():
            if needle in url:
                return FetchOutcome(
                    status, url, final_url=url, reason=f"FAKE_{status.value.upper()}"
                )
        text = self.text_for(url)
        return FetchOutcome(
            SourceStatus.CAPTURED,
            url,
            final_url=url,
            http_status=200,
            content_type="text/html",
            title=f"Title of {url}",
            text=text,
            content_hash=content_hash(text),
        )


class FakeAI:
    """Stands in for AIService in run tests that don't exercise extraction: the extractor
    finds nothing, so the report is PARE's own "no findings" report (no AI call)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def complete_structured(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        schema = kwargs["schema"]
        return SimpleNamespace(
            data=schema.model_validate({"claims": []}),
            call_id=None,
            provider_name="fake",
            model_identifier="fake",
            est_cost_usd=None,
        )
