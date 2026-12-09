"""Real headless Chromium against a local HTTP server (no internet).

Skipped unless PARE_BROWSER_TESTS=1 and Playwright's Chromium is installed
(``python -m playwright install chromium``). The SSRF guard would refuse 127.0.0.1, so
these tests pass their own ``decide`` that allows the local server except for chosen
paths; what they check is that the browser really asks ``decide`` for every request and
never goes where it refuses.
"""

import asyncio
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.fetch.browser import PlaywrightBrowser
from app.fetch.extract import extract_main_text

pytestmark = pytest.mark.skipif(
    os.environ.get("PARE_BROWSER_TESTS") != "1", reason="set PARE_BROWSER_TESTS=1 to run"
)

ARTICLE = (Path(__file__).parent / "fixtures" / "pages" / "article.html").read_bytes()
UA = "PAREBot/0.1 (personal research engine)"


class Handler(BaseHTTPRequestHandler):
    seen: list[tuple[str, str]] = []

    def log_message(self, *args: object) -> None:  # quiet
        pass

    def do_GET(self) -> None:
        Handler.seen.append((self.path, self.headers.get("User-Agent", "")))
        if self.path == "/article":
            body = ARTICLE.replace(
                b"</body>",
                b'<script src="/forbidden.js"></script><img src="/pic.png">'
                b'<script>document.body.insertAdjacentHTML("beforeend",'
                b'"<p>Rendered by script: Acme AI hires 50 engineers in Pune.</p>")'
                b"</script></body>",
            )
            self._send(200, "text/html; charset=utf-8", body)
        elif self.path == "/with-frame":
            body = ARTICLE.replace(b"</body>", b'<iframe src="/forbidden-frame"></iframe></body>')
            self._send(200, "text/html; charset=utf-8", body)
        elif self.path == "/hop":
            self._redirect("/forbidden-page")
        elif self.path == "/to-article":
            self._redirect("/article")
        elif self.path == "/big":
            self._send(200, "text/html", b"<html><body>" + b"x" * 200_000 + b"</body></html>")
        elif self.path == "/doc.pdf":
            self._send(200, "application/pdf", b"%PDF-1.4 fake")
        else:
            self._send(
                200, "text/html", b"<html><body><p>Should never be loaded.</p></body></html>"
            )

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


async def decide(url: str, is_navigation: bool) -> str | None:
    return "UNSAFE_URL:TEST" if "forbidden" in url else None


def load(url: str, max_bytes: int = 1_000_000):  # type: ignore[no-untyped-def]
    async def go():  # type: ignore[no-untyped-def]
        browser = PlaywrightBrowser()
        try:
            return await browser.load(
                url, decide=decide, timeout=15, max_bytes=max_bytes, user_agent=UA
            )
        finally:
            await browser.close()

    return asyncio.run(go())


def test_page_renders_and_refused_subresources_are_never_requested(server: str) -> None:
    Handler.seen.clear()
    page = load(f"{server}/article")
    assert page.status == 200 and page.content_type == "text/html" and page.error is None
    extracted = extract_main_text(page.html, page.final_url, 200_000)
    assert extracted is not None and "raised 40 million dollars" in extracted.text
    assert "Rendered by script" in page.html  # JavaScript ran
    paths = [p for p, _ in Handler.seen]
    assert "/forbidden.js" not in paths  # refused subresource never left the browser
    assert "/pic.png" not in paths  # images are skipped
    assert all(ua == UA for _, ua in Handler.seen)


def test_redirect_to_a_refused_url_is_not_followed(server: str) -> None:
    Handler.seen.clear()
    page = load(f"{server}/hop")
    assert page.refused_reason == "UNSAFE_URL:TEST"
    assert page.refused_url == f"{server}/forbidden-page"
    assert "/forbidden-page" not in [p for p, _ in Handler.seen]


def test_allowed_redirect_is_followed(server: str) -> None:
    page = load(f"{server}/to-article")
    assert page.final_url == f"{server}/article" and page.status == 200
    assert page.redirects == [f"{server}/article"]


def test_oversized_page_is_not_loaded(server: str) -> None:
    page = load(f"{server}/big", max_bytes=50_000)
    assert page.too_large and page.html is None


def test_non_html_is_not_read_as_a_page(server: str) -> None:
    page = load(f"{server}/doc.pdf")
    assert page.html is None  # recorded as skipped (unsupported) by the fetcher


def test_refused_iframe_is_left_out_but_the_page_loads(server: str) -> None:
    Handler.seen.clear()
    page = load(f"{server}/with-frame")
    assert page.status == 200 and page.refused_reason is None and page.html
    assert "/forbidden-frame" not in [p for p, _ in Handler.seen]
