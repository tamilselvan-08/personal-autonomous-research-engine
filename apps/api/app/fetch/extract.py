"""Main-text extraction (trafilatura) and detection of pages PARE must not get past."""

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import trafilatura

_WS = re.compile(r"[ \t\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")
# Less than this is navigation or an empty shell, not main content worth citing.
MIN_TEXT_CHARS = 40

BLOCKING_STATUSES = {401: "HTTP_401", 403: "HTTP_403", 407: "HTTP_407", 429: "HTTP_429"}
# Lower-case markers of CAPTCHAs and bot challenges. Seeing one means: stop, record the page
# as blocked. PARE never solves or bypasses them.
_CHALLENGE_MARKERS = (
    "g-recaptcha",
    "recaptcha/api",
    "hcaptcha.com",
    "h-captcha",
    "challenges.cloudflare.com",
    "cf-turnstile",
    "cf-challenge",
    "cf_chl_",
    "verify you are human",
    "are you a robot",
    "unusual traffic from your computer",
)
_PASSWORD_FIELD = re.compile(r"<input[^>]+type\s*=\s*[\"']?password", re.IGNORECASE)
_LOGIN_PATH = re.compile(r"/(login|log-in|signin|sign-in|auth|sso|account/login)(/|$|\?)", re.I)


@dataclass(frozen=True)
class ExtractedText:
    title: str | None
    text: str
    content_hash: str


def normalize_text(text: str) -> str:
    lines = [_WS.sub(" ", line).strip() for line in text.replace("\r\n", "\n").split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_main_text(html: str, url: str, max_chars: int) -> ExtractedText | None:
    """Main content of an HTML page without navigation and boilerplate, or None."""
    raw = trafilatura.extract(
        html,
        url=url,
        favor_precision=True,
        include_comments=False,
        include_tables=True,
        include_images=False,
        include_links=False,
        output_format="txt",
    )
    if not raw:
        return None
    text = normalize_text(raw)[:max_chars]
    if len(text) < MIN_TEXT_CHARS:
        return None
    title: str | None = None
    try:
        metadata = trafilatura.extract_metadata(html, default_url=url)
        title = (metadata.title or None) if metadata is not None else None
    except Exception:  # metadata is optional; never fail the page over it
        title = None
    return ExtractedText(
        title=title[:300] if title else None, text=text, content_hash=content_hash(text)
    )


def detect_block(status: int | None, final_url: str, html: str | None) -> str | None:
    """Why this page is a login wall, CAPTCHA or access refusal, or None if it isn't."""
    if status in BLOCKING_STATUSES:
        return BLOCKING_STATUSES[status]
    path = urlsplit(final_url).path or "/"
    if _LOGIN_PATH.search(path):
        return "LOGIN_PAGE"
    if html:
        lowered = html.lower()
        if any(marker in lowered for marker in _CHALLENGE_MARKERS):
            return "CAPTCHA_OR_CHALLENGE"
        if _PASSWORD_FIELD.search(html):
            return "LOGIN_FORM"
    return None
