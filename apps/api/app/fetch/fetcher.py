"""Read one URL safely: SSRF guard -> robots.txt -> per-domain wait -> browser -> block
detection -> main-text extraction. Every outcome is reported; nothing raises for a bad page.
"""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from app.fetch.browser import BrowserBackend
from app.fetch.extract import detect_block, extract_main_text
from app.fetch.rate_limit import domain_key
from app.fetch.robots import RobotsCache
from app.fetch.url_safety import Resolver, SafeUrl, UnsafeUrlError, check_url_async, system_resolver
from app.models.enums import SourceStatus

HTML_TYPES = ("text/html", "application/xhtml+xml", "")

# Waits for this domain's next slot: (domain, minimum interval seconds) -> None.
RateLimiter = Callable[[str, float], Awaitable[None]]


@dataclass(frozen=True)
class FetchOutcome:
    status: SourceStatus
    url: str
    final_url: str | None = None
    http_status: int | None = None
    content_type: str | None = None
    title: str | None = None
    text: str | None = None
    content_hash: str | None = None
    reason: str | None = None
    method: str = "browser"


class PageFetcher:
    def __init__(
        self,
        *,
        browser: BrowserBackend,
        robots: RobotsCache,
        rate_limiter: RateLimiter,
        user_agent: str,
        timeout: float,
        max_bytes: int,
        max_text_chars: int,
        domain_interval: float,
        resolver: Resolver = system_resolver,
        allowed_ports: Iterable[int] = (80, 443),
    ) -> None:
        self._browser = browser
        self._robots = robots
        self._rate_limiter = rate_limiter
        self._user_agent = user_agent
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._max_text_chars = max_text_chars
        self._interval = domain_interval
        self._resolver = resolver
        self._ports = tuple(allowed_ports)

    async def _guard(self, url: str) -> SafeUrl:
        return await check_url_async(url, resolver=self._resolver, allowed_ports=self._ports)

    async def decide(self, url: str, is_navigation: bool) -> str | None:
        """Route decision for the browser: SSRF guard for every request, robots.txt too for
        navigations (the page itself, redirects, frames)."""
        try:
            await self._guard(url)
        except UnsafeUrlError as exc:
            return f"UNSAFE_URL:{exc.code}"
        if is_navigation:
            verdict = await self._robots.check(url)
            if not verdict.allowed:
                return verdict.reason or "ROBOTS_DISALLOWED"
        return None

    async def fetch(self, url: str) -> FetchOutcome:
        try:
            await self._guard(url)
        except UnsafeUrlError as exc:
            return FetchOutcome(SourceStatus.UNSAFE_URL, url, reason=exc.code)
        verdict = await self._robots.check(url)
        if not verdict.allowed:
            return FetchOutcome(
                SourceStatus.ROBOTS_DISALLOWED, url, reason=verdict.reason or "ROBOTS_DISALLOWED"
            )
        await self._rate_limiter(domain_key(url), max(self._interval, verdict.crawl_delay or 0))

        page = await self._browser.load(
            url,
            decide=self.decide,
            timeout=self._timeout,
            max_bytes=self._max_bytes,
            user_agent=self._user_agent,
        )
        base = {
            "url": url,
            "final_url": page.final_url,
            "http_status": page.status,
            "content_type": page.content_type or None,
        }
        if page.refused_reason is not None:
            status = (
                SourceStatus.UNSAFE_URL
                if page.refused_reason.startswith("UNSAFE_URL")
                else SourceStatus.ROBOTS_DISALLOWED
            )
            return FetchOutcome(
                status, **(base | {"final_url": page.refused_url}), reason=page.refused_reason
            )
        if page.too_large:
            return FetchOutcome(SourceStatus.SKIPPED, **base, reason="TOO_LARGE")
        if page.error is not None:
            return FetchOutcome(SourceStatus.FAILED, **base, reason=page.error)
        if block := detect_block(page.status, page.final_url, page.html):
            return FetchOutcome(SourceStatus.BLOCKED, **base, reason=block)
        if page.status is not None and page.status >= 400:
            return FetchOutcome(SourceStatus.FAILED, **base, reason=f"HTTP_{page.status}")
        if (page.content_type or "") not in HTML_TYPES or page.html is None:
            return FetchOutcome(SourceStatus.SKIPPED, **base, reason="UNSUPPORTED_CONTENT_TYPE")
        extracted = extract_main_text(page.html, page.final_url, self._max_text_chars)
        if extracted is None:
            return FetchOutcome(SourceStatus.FAILED, **base, reason="NO_MAIN_TEXT")
        return FetchOutcome(
            SourceStatus.CAPTURED,
            **base,
            title=extracted.title,
            text=extracted.text,
            content_hash=extracted.content_hash,
        )
