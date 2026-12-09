"""Fetching without network or browser: robots.txt (MockTransport), block detection,
trafilatura extraction, the browser's per-request decisions, and PageFetcher's order of
checks (with a fake browser backend)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.fetch.browser import BrowserResponse, route_request
from app.fetch.extract import content_hash, detect_block, extract_main_text
from app.fetch.fetcher import PageFetcher
from app.fetch.robots import RobotsCache
from app.models.enums import SourceStatus

PAGES = Path(__file__).parent / "fixtures" / "pages"
UA = "PAREBot/0.1 (personal research engine)"
PUBLIC = "93.184.215.14"


def public_resolver(host: str, port: int) -> list[str]:
    return ["10.0.0.9"] if host.startswith("internal") else [PUBLIC]


def robots_with(handler, **kwargs: Any) -> RobotsCache:  # type: ignore[no-untyped-def]
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return RobotsCache(
        user_agent=UA, token="PAREBot", resolver=public_resolver, http=http, **kwargs
    )


ROBOTS = """
User-agent: *
Disallow: /private/

User-agent: PAREBot
Disallow: /no-pare/
Crawl-delay: 5
"""


# --- robots.txt -----------------------------------------------------------------------------


def test_robots_rules_apply_with_crawl_delay() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=ROBOTS)

    robots = robots_with(handler)
    allowed = asyncio.run(robots.check("https://site.com/ok"))
    refused = asyncio.run(robots.check("https://site.com/no-pare/page"))
    assert allowed.allowed and allowed.crawl_delay == 5.0
    assert not refused.allowed
    assert requests[0].headers["user-agent"] == UA
    assert len(requests) == 1  # cached per origin


@pytest.mark.parametrize("status", [401, 403, 404, 410])
def test_missing_robots_txt_allows_everything(status: int) -> None:
    robots = robots_with(lambda r: httpx.Response(status))
    verdict = asyncio.run(robots.check("https://site.com/anything"))
    assert verdict.allowed and verdict.crawl_delay is None


@pytest.mark.parametrize("status", [500, 503])
def test_server_error_disallows_everything(status: int) -> None:
    verdict = asyncio.run(robots_with(lambda r: httpx.Response(status)).check("https://s.com/"))
    assert not verdict.allowed and verdict.reason == f"ROBOTS_HTTP_{status}"


def test_unreachable_robots_disallows_everything() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    verdict = asyncio.run(robots_with(handler).check("https://s.com/"))
    assert not verdict.allowed and verdict.reason.startswith("ROBOTS_UNREACHABLE")


def test_robots_redirect_to_a_private_address_is_not_followed() -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://internal.corp/robots.txt"})

    verdict = asyncio.run(robots_with(handler).check("https://s.com/page"))
    assert not verdict.allowed and verdict.reason == "ROBOTS_UNSAFE_URL:NON_PUBLIC_ADDRESS"
    assert requests == ["https://s.com/robots.txt"]


def test_robots_cache_expires() -> None:
    now = [0.0]
    count = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        count[0] += 1
        return httpx.Response(200, text=ROBOTS)

    robots = robots_with(handler, ttl_seconds=60, clock=lambda: now[0])
    asyncio.run(robots.check("https://s.com/a"))
    now[0] = 30
    asyncio.run(robots.check("https://s.com/b"))
    now[0] = 61
    asyncio.run(robots.check("https://s.com/c"))
    assert count[0] == 2


# --- block detection --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "url", "html", "reason"),
    [
        (403, "https://s.com/a", "<p>x</p>", "HTTP_403"),
        (429, "https://s.com/a", "<p>x</p>", "HTTP_429"),
        (401, "https://s.com/a", "", "HTTP_401"),
        (200, "https://s.com/login?next=/a", "<p>x</p>", "LOGIN_PAGE"),
        (200, "https://s.com/account/signin", "<p>x</p>", "LOGIN_PAGE"),
        (200, "https://s.com/a", '<form><input type="password" name="pw"></form>', "LOGIN_FORM"),
        (
            200,
            "https://s.com/a",
            '<div class="g-recaptcha" data-sitekey="k"></div>',
            "CAPTCHA_OR_CHALLENGE",
        ),
        (
            200,
            "https://s.com/a",
            '<script src="https://hcaptcha.com/1/api.js">',
            "CAPTCHA_OR_CHALLENGE",
        ),
        (200, "https://s.com/a", '<div class="cf-turnstile"></div>', "CAPTCHA_OR_CHALLENGE"),
        (200, "https://s.com/a", "<h1>Verify you are human</h1>", "CAPTCHA_OR_CHALLENGE"),
    ],
)
def test_walls_and_challenges_are_detected(status: int, url: str, html: str, reason: str) -> None:
    assert detect_block(status, url, html) == reason


def test_ordinary_page_is_not_blocked() -> None:
    html = (PAGES / "article.html").read_text(encoding="utf-8")
    assert detect_block(200, "https://news.example.com/acme-raises", html) is None


# --- extraction -------------------------------------------------------------------------------


def test_main_text_is_extracted_without_boilerplate() -> None:
    html = (PAGES / "article.html").read_text(encoding="utf-8")
    first = extract_main_text(html, "https://news.example.com/acme-raises", 200_000)
    again = extract_main_text(html, "https://news.example.com/acme-raises", 200_000)
    assert first is not None and again is not None
    assert first.title == "Acme AI raises Series B"
    assert "raised 40 million dollars in a Series B round" in first.text
    assert "Subscribe to our newsletter" not in first.text  # navigation / footer dropped
    assert "Cookie settings" not in first.text
    assert first.content_hash == content_hash(first.text) == again.content_hash
    assert len(first.content_hash) == 64


def test_text_is_capped() -> None:
    html = (PAGES / "article.html").read_text(encoding="utf-8")
    assert len(extract_main_text(html, "https://n.example.com/a", 1000).text) <= 1000


def test_page_without_main_text_gives_none() -> None:
    html = "<html><body><nav><a href='/'>Home</a></nav></body></html>"
    assert extract_main_text(html, "https://s.com/", 200_000) is None


# --- browser route decisions ------------------------------------------------------------------


class FakeRoute:
    def __init__(self, fetched: Any = None) -> None:
        self.fetched = fetched
        self.actions: list[str] = []

    async def abort(self, code: str = "") -> None:
        self.actions.append("abort")

    async def continue_(self) -> None:
        self.actions.append("continue")

    async def fetch(self, **kwargs: Any) -> Any:
        assert kwargs["max_redirects"] == 0  # redirects are never followed blindly
        self.actions.append("fetch")
        return self.fetched

    async def fulfill(self, **kwargs: Any) -> None:
        self.actions.append("fulfill")


class FakeFetched:
    def __init__(self, status: int, headers: dict | None = None, body: bytes = b"") -> None:
        self.status = status
        self.headers = headers or {}
        self._body = body

    async def body(self) -> bytes:
        return self._body


def request(url: str, *, navigation: bool, kind: str = "document", main: bool = True) -> Any:
    frame = SimpleNamespace(parent_frame=None if main else object())
    return SimpleNamespace(
        url=url, resource_type=kind, is_navigation_request=lambda: navigation, frame=frame
    )


async def decide(url: str, is_navigation: bool) -> str | None:
    if "10.0.0" in url or "internal" in url:
        return "UNSAFE_URL:NON_PUBLIC_ADDRESS"
    if is_navigation and "/private/" in url:
        return "ROBOTS_DISALLOWED"
    return None


def run_route(route: FakeRoute, req: Any, result: BrowserResponse, max_bytes: int = 1000) -> None:
    asyncio.run(
        route_request(route, req, decide=decide, result=result, timeout=5, max_bytes=max_bytes)
    )


def test_safe_subresource_continues_and_private_one_is_aborted() -> None:
    result = BrowserResponse(final_url="https://s.com/")
    ok, bad = FakeRoute(), FakeRoute()
    run_route(ok, request("https://cdn.s.com/app.js", navigation=False, kind="script"), result)
    run_route(bad, request("http://10.0.0.5/x.js", navigation=False, kind="script"), result)
    assert ok.actions == ["continue"] and bad.actions == ["abort"]
    assert result.refused_reason is None  # a refused subresource doesn't refuse the page


def test_images_media_and_fonts_are_skipped() -> None:
    result = BrowserResponse(final_url="https://s.com/")
    for kind in ("image", "media", "font", "websocket"):
        route = FakeRoute()
        run_route(route, request("https://s.com/x", navigation=False, kind=kind), result)
        assert route.actions == ["abort"]


def test_redirect_target_is_checked_before_the_browser_follows() -> None:
    result = BrowserResponse(final_url="https://s.com/")
    to_private = FakeRoute(FakeFetched(302, {"location": "http://internal.corp/admin"}))
    run_route(to_private, request("https://s.com/go", navigation=True), result)
    assert to_private.actions == ["fetch", "abort"]
    assert result.refused_url == "http://internal.corp/admin"
    assert result.refused_reason == "UNSAFE_URL:NON_PUBLIC_ADDRESS"

    result = BrowserResponse(final_url="https://s.com/")
    to_disallowed = FakeRoute(FakeFetched(301, {"location": "/private/page"}))
    run_route(to_disallowed, request("https://s.com/go", navigation=True), result)
    assert to_disallowed.actions == ["fetch", "abort"]
    assert result.refused_url == "https://s.com/private/page"

    result = BrowserResponse(final_url="https://s.com/")
    to_public = FakeRoute(FakeFetched(302, {"location": "https://www.s.com/page"}))
    run_route(to_public, request("https://s.com/go", navigation=True), result)
    assert to_public.actions == ["fetch", "fulfill"] and result.redirects == [
        "https://www.s.com/page"
    ]


def test_oversized_page_is_not_loaded() -> None:
    result = BrowserResponse(final_url="https://s.com/")
    route = FakeRoute(FakeFetched(200, {"content-type": "text/html"}, b"x" * 2000))
    run_route(route, request("https://s.com/big", navigation=True), result, max_bytes=1000)
    assert route.actions == ["fetch", "abort"] and result.too_large


# --- PageFetcher ------------------------------------------------------------------------------


class FakeBrowser:
    def __init__(self, response: BrowserResponse | None = None) -> None:
        self.response = response
        self.loaded: list[str] = []

    async def load(self, url: str, **kwargs: Any) -> BrowserResponse:
        self.loaded.append(url)
        assert kwargs["user_agent"] == UA
        return self.response or BrowserResponse(final_url=url)


def make_fetcher(browser: FakeBrowser, robots_text: str = ROBOTS) -> tuple[PageFetcher, list]:
    waits: list[tuple[str, float]] = []

    async def limiter(domain: str, interval: float) -> None:
        waits.append((domain, interval))

    fetcher = PageFetcher(
        browser=browser,
        robots=robots_with(lambda r: httpx.Response(200, text=robots_text)),
        rate_limiter=limiter,
        user_agent=UA,
        timeout=5,
        max_bytes=1_000_000,
        max_text_chars=200_000,
        domain_interval=2.0,
        resolver=public_resolver,
    )
    return fetcher, waits


def article_response(url: str, **overrides: Any) -> BrowserResponse:
    html = (PAGES / "article.html").read_text(encoding="utf-8")
    fields = {"final_url": url, "status": 200, "content_type": "text/html", "html": html}
    return BrowserResponse(**(fields | overrides))


def test_unsafe_url_never_reaches_the_browser() -> None:
    browser = FakeBrowser()
    fetcher, waits = make_fetcher(browser)
    outcome = asyncio.run(fetcher.fetch("http://internal.corp/secret"))
    assert outcome.status is SourceStatus.UNSAFE_URL and outcome.reason == "NON_PUBLIC_ADDRESS"
    assert browser.loaded == [] and waits == []


def test_robots_disallowed_page_is_never_fetched() -> None:
    browser = FakeBrowser()
    fetcher, waits = make_fetcher(browser)
    outcome = asyncio.run(fetcher.fetch("https://news.example.com/no-pare/x"))
    assert outcome.status is SourceStatus.ROBOTS_DISALLOWED and browser.loaded == []


def test_captured_page_waits_for_the_domain_slot_using_crawl_delay() -> None:
    url = "https://www.news.example.co.uk/acme"
    browser = FakeBrowser(article_response(url))
    fetcher, waits = make_fetcher(browser)
    outcome = asyncio.run(fetcher.fetch(url))
    assert outcome.status is SourceStatus.CAPTURED and outcome.title == "Acme AI raises Series B"
    assert outcome.text and outcome.content_hash == content_hash(outcome.text)
    assert waits == [("example.co.uk", 5.0)]  # eTLD+1; Crawl-delay above the 2 s default


def test_blocked_page_is_recorded_without_text() -> None:
    url = "https://news.example.com/paywalled"
    html = '<html><body><form><input type="password"></form><p>Members only</p></body></html>'
    browser = FakeBrowser(article_response(url, html=html))
    outcome = asyncio.run(make_fetcher(browser)[0].fetch(url))
    assert outcome.status is SourceStatus.BLOCKED and outcome.reason == "LOGIN_FORM"
    assert outcome.text is None and outcome.content_hash is None


@pytest.mark.parametrize(
    ("overrides", "status", "reason"),
    [
        ({"status": 403}, SourceStatus.BLOCKED, "HTTP_403"),
        ({"status": 404}, SourceStatus.FAILED, "HTTP_404"),
        (
            {"content_type": "application/pdf", "html": None},
            SourceStatus.SKIPPED,
            "UNSUPPORTED_CONTENT_TYPE",
        ),
        ({"too_large": True}, SourceStatus.SKIPPED, "TOO_LARGE"),
        (
            {"error": "NAVIGATION_FAILED:TimeoutError"},
            SourceStatus.FAILED,
            "NAVIGATION_FAILED:TimeoutError",
        ),
        ({"html": "<html><body></body></html>"}, SourceStatus.FAILED, "NO_MAIN_TEXT"),
        (
            {"refused_url": "http://10.0.0.1/", "refused_reason": "UNSAFE_URL:NON_PUBLIC_ADDRESS"},
            SourceStatus.UNSAFE_URL,
            "UNSAFE_URL:NON_PUBLIC_ADDRESS",
        ),
        (
            {"refused_url": "https://s.com/private/x", "refused_reason": "ROBOTS_DISALLOWED"},
            SourceStatus.ROBOTS_DISALLOWED,
            "ROBOTS_DISALLOWED",
        ),
    ],
)
def test_page_outcomes(overrides: dict, status: SourceStatus, reason: str) -> None:
    url = "https://news.example.com/page"
    outcome = asyncio.run(
        make_fetcher(FakeBrowser(article_response(url, **overrides)))[0].fetch(url)
    )
    assert outcome.status is status and outcome.reason == reason
    assert outcome.text is None


def test_decide_checks_robots_only_for_navigations() -> None:
    fetcher, _ = make_fetcher(FakeBrowser())
    assert asyncio.run(fetcher.decide("https://s.com/no-pare/app.js", False)) is None
    assert asyncio.run(fetcher.decide("https://s.com/no-pare/page", True)) == "ROBOTS_DISALLOWED"
    assert asyncio.run(fetcher.decide("http://127.0.0.1/", False)).startswith("UNSAFE_URL")


def test_refused_iframe_does_not_refuse_the_page() -> None:
    result = BrowserResponse(final_url="https://s.com/")
    route = FakeRoute()
    frame = request("http://10.0.0.5/widget", navigation=True, kind="document", main=False)
    run_route(route, frame, result)
    assert route.actions == ["abort"] and result.refused_reason is None
