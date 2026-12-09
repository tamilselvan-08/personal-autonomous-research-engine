"""SearXNG JSON client, with HTTP mocked by httpx.MockTransport (no network)."""

import asyncio
import json

import httpx
import pytest

from app.search.searxng import SearchUnavailableError, SearxngClient, normalize_url

BASE = "http://searxng:8080"


def client_for(handler) -> SearxngClient:  # type: ignore[no-untyped-def]
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SearxngClient(BASE, timeout=5, http=http)


def results(*items: dict) -> dict:
    return {"query": "q", "results": list(items)}


def test_search_sends_json_format_and_parses_results() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=results(
                {
                    "url": "https://Example.com/a?utm_source=x&b=2&a=1#top",
                    "title": "A",
                    "content": "snippet A",
                    "engine": "duckduckgo",
                },
                {"url": "https://example.com/a?a=1&b=2", "title": "A again"},  # duplicate
                {"url": "ftp://example.com/file", "title": "not http"},
                {"url": "javascript:alert(1)", "title": "script"},
                {"url": "http://other.org/", "title": "B", "engine": "brave"},
            ),
        )

    hits = asyncio.run(client_for(handler).search("bengaluru ai startups"))
    params = seen[0].url.params
    assert seen[0].url.path == "/search"
    assert params["format"] == "json" and params["q"] == "bengaluru ai startups"
    assert [h.url for h in hits] == ["https://example.com/a?a=1&b=2", "http://other.org/"]
    assert [h.rank for h in hits] == [1, 2]
    assert hits[0].title == "A" and hits[0].snippet == "snippet A"
    assert hits[0].engine == "duckduckgo" and hits[0].query == "bengaluru ai startups"


def test_limit_caps_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=results(*({"url": f"https://e{i}.com/"} for i in range(20)))
        )

    assert len(asyncio.run(client_for(handler).search("q", limit=5))) == 5


def test_zero_results_is_not_an_error() -> None:
    hits = asyncio.run(client_for(lambda r: httpx.Response(200, json=results())).search("q"))
    assert hits == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403, text="Forbidden"),  # json format not enabled
        httpx.Response(500, text="boom"),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, content=json.dumps({"no": "results"}).encode()),
    ],
)
def test_bad_answers_raise_search_unavailable(response: httpx.Response) -> None:
    with pytest.raises(SearchUnavailableError):
        asyncio.run(client_for(lambda r: response).search("q"))


def test_network_errors_raise_search_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with pytest.raises(SearchUnavailableError):
        asyncio.run(client_for(handler).search("q"))


@pytest.mark.parametrize(
    ("raw", "normal"),
    [
        ("HTTPS://Example.COM:443/Path?b=1&a=2#frag", "https://example.com/Path?a=2&b=1"),
        ("http://example.com:80", "http://example.com/"),
        ("http://example.com:8080/x", "http://example.com:8080/x"),
        ("https://x.org/?gclid=1&fbclid=2&utm_medium=m&id=7", "https://x.org/?id=7"),
        ("https://u:p@x.org/", "https://x.org/"),
        ("http://[2606:4700::1111]/", "http://[2606:4700::1111]/"),
        ("mailto:a@b.c", None),
        ("not a url", None),
    ],
)
def test_normalize_url(raw: str, normal: str | None) -> None:
    assert normalize_url(raw) == normal
