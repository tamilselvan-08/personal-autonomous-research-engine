"""SearXNG JSON search client.

SearXNG runs as a separate, unmodified container (AGPL-3.0; nothing is linked into PARE).
Its URL comes from configuration and is trusted; the result URLs come from the internet and
are untrusted: the fetcher checks every one of them (``app.fetch.url_safety``).
"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

# Tracking parameters that never change what a page shows.
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "yclid"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_URL_LENGTH = 2000


class SearchUnavailableError(RuntimeError):
    """SearXNG could not be reached or answered with something other than results."""


@dataclass(frozen=True)
class SearchHit:
    url: str  # normalised
    title: str
    snippet: str
    engine: str | None
    rank: int  # 1-based position in this query's results
    query: str


def normalize_url(url: str) -> str | None:
    """Canonical form used for de-duplication and storage, or None if not http(s)."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname or len(url) > MAX_URL_LENGTH:
        return None
    host = parts.hostname.lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        return None
    # Credentials (user:pass@) are dropped; the fetcher would refuse such URLs anyway.
    netloc = f"[{host}]" if ":" in host else host  # IPv6 literal
    if port not in (None, _DEFAULT_PORTS[scheme]):
        netloc = f"{netloc}:{port}"
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith(_TRACKING_PREFIXES)
    ]
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, urlencode(sorted(query)), ""))


class SearxngClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._http = http

    async def search(self, query: str, *, page: int = 1, limit: int = 10) -> list[SearchHit]:
        params = {"q": query, "format": "json", "pageno": str(page)}
        try:
            if self._http is not None:
                response = await self._http.get(
                    f"{self._base}/search", params=params, timeout=self._timeout
                )
            else:
                async with httpx.AsyncClient(follow_redirects=False) as client:
                    response = await client.get(
                        f"{self._base}/search", params=params, timeout=self._timeout
                    )
        except httpx.HTTPError as exc:
            raise SearchUnavailableError(f"SearXNG request failed ({type(exc).__name__})") from exc
        if response.status_code != 200:
            hint = (
                " (is the json format enabled in settings.yml?)"
                if response.status_code == 403
                else ""
            )
            raise SearchUnavailableError(f"SearXNG answered HTTP {response.status_code}{hint}")
        try:
            payload: Any = response.json()
        except ValueError as exc:
            raise SearchUnavailableError("SearXNG returned invalid JSON") from exc
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise SearchUnavailableError("SearXNG response has no results list")

        hits: list[SearchHit] = []
        seen: set[str] = set()
        for item in results:
            if not isinstance(item, dict):
                continue
            url = normalize_url(str(item.get("url") or ""))
            if url is None or url in seen:
                continue
            seen.add(url)
            hits.append(
                SearchHit(
                    url=url,
                    title=str(item.get("title") or "")[:300],
                    snippet=str(item.get("content") or "")[:1000],
                    engine=(str(item["engine"])[:50] if item.get("engine") else None),
                    rank=len(hits) + 1,
                    query=query,
                )
            )
            if len(hits) >= limit:
                break
        return hits
