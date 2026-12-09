"""Headless Chromium (Playwright) page loading with every request checked.

- One browser per worker; a fresh context per page (no cookies, storage or logins carried
  over), downloads off, service workers and WebSockets blocked, images/media/fonts skipped.
- Every request (the page, its redirects, frames and subresources) goes through
  ``context.route``. The ``decide`` callback (SSRF guard; robots.txt for navigations)
  returns a reason to refuse, or None to allow.
- Navigations are fetched inside the route handler without following redirects, so each
  redirect target is checked *before* the browser goes there.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urljoin

# A reason to refuse the request, or None to allow it.
Decide = Callable[[str, bool], Awaitable[str | None]]

_SKIPPED_RESOURCE_TYPES = frozenset({"image", "media", "font", "websocket", "eventsource"})


@dataclass
class BrowserResponse:
    final_url: str
    status: int | None = None
    content_type: str | None = None
    html: str | None = None
    # Set when a navigation (first load or a redirect) was refused by ``decide``.
    refused_url: str | None = None
    refused_reason: str | None = None
    error: str | None = None
    too_large: bool = False
    redirects: list[str] = field(default_factory=list)


class BrowserBackend(Protocol):
    async def load(
        self, url: str, *, decide: Decide, timeout: float, max_bytes: int, user_agent: str
    ) -> BrowserResponse: ...


def _is_main_frame(request: Any) -> bool:
    try:
        return request.frame.parent_frame is None
    except Exception:  # no frame (service worker) or detached: treat as not the page
        return False


async def route_request(
    route: Any,
    request: Any,
    *,
    decide: Decide,
    result: BrowserResponse,
    timeout: float,
    max_bytes: int,
) -> None:
    """Playwright route handler (kept separate so its decisions can be unit tested)."""
    if request.resource_type in _SKIPPED_RESOURCE_TYPES:
        await route.abort("blockedbyclient")
        return
    is_navigation = bool(request.is_navigation_request())
    # Only the page itself decides the outcome; a refused iframe is just left out.
    main = is_navigation and _is_main_frame(request)
    reason = await decide(request.url, is_navigation)
    if reason is not None:
        if main:
            result.refused_url, result.refused_reason = request.url, reason
        await route.abort("blockedbyclient")
        return
    if not is_navigation:
        await route.continue_()
        return
    # Navigation: fetch it ourselves without following redirects.
    response = await route.fetch(max_redirects=0, timeout=timeout * 1000)
    location = response.headers.get("location")
    if 300 <= response.status < 400 and location:
        target = urljoin(request.url, location)
        reason = await decide(target, True)
        if reason is not None:
            if main:
                result.refused_url, result.refused_reason = target, reason
            await route.abort("blockedbyclient")
            return
        if main:
            result.redirects.append(target)
        await route.fulfill(response=response)  # the browser follows; routed again
        return
    body = await response.body()
    if len(body) > max_bytes:
        if main:
            result.too_large = True
        await route.abort("blockedbyclient")
        return
    await route.fulfill(response=response, body=body)


class PlaywrightBrowser:
    """Chromium through Playwright. ``start`` once per worker, ``close`` on shutdown."""

    def __init__(self) -> None:
        self._playwright: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        async with self._lock:
            if self._browser is not None:
                return
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=True, args=["--disable-dev-shm-usage"]
            )

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
            if self._playwright is not None:
                await self._playwright.stop()
            self._browser = self._playwright = None

    async def load(
        self, url: str, *, decide: Decide, timeout: float, max_bytes: int, user_agent: str
    ) -> BrowserResponse:
        if self._browser is None:
            await self.start()
        result = BrowserResponse(final_url=url)
        context = await self._browser.new_context(
            user_agent=user_agent,
            accept_downloads=False,
            service_workers="block",
            java_script_enabled=True,
            viewport={"width": 1280, "height": 900},
        )
        try:

            async def handler(route: Any, request: Any) -> None:
                await route_request(
                    route,
                    request,
                    decide=decide,
                    result=result,
                    timeout=timeout,
                    max_bytes=max_bytes,
                )

            async def refuse_socket(ws: Any) -> None:
                await ws.close()

            await context.route("**/*", handler)
            await context.route_web_socket("**/*", refuse_socket)
            page = await context.new_page()
            try:
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=timeout * 1000
                )
            except Exception as exc:  # navigation refused, timed out or failed
                if result.refused_reason is None and not result.too_large:
                    result.error = f"NAVIGATION_FAILED:{type(exc).__name__}"
                return result
            if response is None:
                result.error = "NO_RESPONSE"
                return result
            # Give script-rendered pages a moment, never long.
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=min(3000, timeout * 500))
            result.final_url = page.url
            result.status = response.status
            result.content_type = (response.headers.get("content-type") or "").split(";")[0].strip()
            if result.content_type in ("text/html", "application/xhtml+xml", ""):
                result.html = await page.content()
            return result
        finally:
            await context.close()
