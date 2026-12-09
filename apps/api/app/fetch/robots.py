"""robots.txt: fetched safely, parsed with protego, cached per origin (RFC 9309).

- 2xx: the rules apply.
- 4xx (including 404): no rules, everything is allowed.
- 5xx, a timeout, a network error, or a redirect to an unsafe address: the site is treated
  as fully disallowed until the cache entry expires.
Redirects are followed by hand (at most 5), each hop checked by the SSRF guard.
"""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from protego import Protego

from app.fetch.url_safety import Resolver, UnsafeUrlError, check_url_async, system_resolver

MAX_ROBOTS_BYTES = 500_000
MAX_REDIRECTS = 5


@dataclass(frozen=True)
class RobotsVerdict:
    allowed: bool
    crawl_delay: float | None
    reason: str | None = None  # why everything is disallowed (unreachable robots.txt)


@dataclass
class _Entry:
    parser: Protego | None  # None: no rules (allow all)
    disallow_all_reason: str | None
    expires_at: float


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


class RobotsCache:
    def __init__(
        self,
        *,
        user_agent: str,
        token: str,
        ttl_seconds: float = 3600,
        timeout: float = 10.0,
        resolver: Resolver = system_resolver,
        allowed_ports: Iterable[int] = (80, 443),
        http: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._user_agent = user_agent
        self._token = token
        self._ttl = ttl_seconds
        self._timeout = timeout
        self._resolver = resolver
        self._ports = tuple(allowed_ports)
        self._http = http
        self._clock = clock
        self._cache: dict[str, _Entry] = {}

    async def check(self, url: str) -> RobotsVerdict:
        origin = origin_of(url)
        entry = self._cache.get(origin)
        if entry is None or entry.expires_at <= self._clock():
            entry = await self._load(origin)
            self._cache[origin] = entry
        if entry.disallow_all_reason is not None:
            return RobotsVerdict(False, None, entry.disallow_all_reason)
        if entry.parser is None:
            return RobotsVerdict(True, None)
        delay = entry.parser.crawl_delay(self._token)
        return RobotsVerdict(
            bool(entry.parser.can_fetch(url, self._token)),
            float(delay) if delay is not None else None,
        )

    async def _get(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        return await client.get(
            url, headers={"User-Agent": self._user_agent}, timeout=self._timeout
        )

    async def _load(self, origin: str) -> _Entry:
        expires = self._clock() + self._ttl
        url = f"{origin}/robots.txt"
        own_client = self._http is None
        client = self._http or httpx.AsyncClient(follow_redirects=False)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                try:
                    await check_url_async(url, resolver=self._resolver, allowed_ports=self._ports)
                except UnsafeUrlError as exc:
                    return _Entry(None, f"ROBOTS_UNSAFE_URL:{exc.code}", expires)
                try:
                    response = await self._get(client, url)
                except httpx.HTTPError as exc:
                    return _Entry(None, f"ROBOTS_UNREACHABLE:{type(exc).__name__}", expires)
                if response.is_redirect and response.headers.get("location"):
                    url = urljoin(url, response.headers["location"])
                    continue
                status = response.status_code
                if 200 <= status < 300:
                    body = response.content[:MAX_ROBOTS_BYTES].decode("utf-8", errors="replace")
                    return _Entry(Protego.parse(body), None, expires)
                if 400 <= status < 500:
                    return _Entry(None, None, expires)  # no robots.txt: allowed
                return _Entry(None, f"ROBOTS_HTTP_{status}", expires)
            # Too many redirects: RFC 9309 treats robots.txt as unavailable (allow all).
            return _Entry(None, None, expires)
        finally:
            if own_client:
                await client.aclose()
