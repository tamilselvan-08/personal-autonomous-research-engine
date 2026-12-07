"""Password reset: request, email, token rules, reset, session sign-out, rate limits.

No real email is sent: ``smtplib.SMTP`` is replaced by a recording fake.
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from app.core import email as email_module
from app.core.config import get_settings
from app.core.db import get_engine
from app.models import PasswordResetToken
from app.services import password_reset_service
from tests.conftest import register

API = "/api/v1/auth"
EMAIL = "priya@example.com"
OLD_PASSWORD = "correct-horse-42"
NEW_PASSWORD = "new-battery-staple-7"
GENERIC = "If an account exists for that email"


class FakeSMTP:
    """Records every message instead of sending it."""

    sent: list = []
    fail = False

    def __init__(self, host: str, port: int, timeout: float = 10) -> None:
        self.host, self.port = host, port
        self.calls: list[str] = []

    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, *exc) -> None:  # type: ignore[no-untyped-def]
        return None

    def starttls(self, context=None) -> None:  # type: ignore[no-untyped-def]
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")

    def send_message(self, message) -> None:  # type: ignore[no-untyped-def]
        if FakeSMTP.fail:
            raise OSError("connection refused by smtp.test with secret details")
        FakeSMTP.sent.append(message)


@pytest.fixture
def smtp(monkeypatch):  # type: ignore[no-untyped-def]
    FakeSMTP.sent = []
    FakeSMTP.fail = False
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_USERNAME", "pare")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("WEB_BASE_URL", "https://pare.example")
    monkeypatch.setattr(email_module.smtplib, "SMTP", FakeSMTP)
    get_settings.cache_clear()
    yield FakeSMTP
    get_settings.cache_clear()


@pytest.fixture
def user(client) -> dict:  # type: ignore[no-untyped-def]
    return register(client, email=EMAIL, password=OLD_PASSWORD)


def _token_from_email(message) -> str:  # type: ignore[no-untyped-def]
    body = message.get_body(preferencelist=("plain",)).get_content()
    match = re.search(r"https://pare\.example/reset-password#token=([A-Za-z0-9_\-]+)", body)
    assert match, body
    return match.group(1)


def _forgot(client, email: str = EMAIL):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/forgot-password", json={"email": email})


def _tokens() -> list[PasswordResetToken]:
    from app.core.db import get_session_factory

    with get_session_factory()() as db:
        return list(db.scalars(select(PasswordResetToken).order_by(PasswordResetToken.created_at)))


# --- requesting a reset ---------------------------------------------------------------


def test_same_answer_for_known_and_unknown_emails(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    known = _forgot(client)
    unknown = _forgot(client, "nobody@example.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert GENERIC in known.json()["message"]
    assert len(smtp.sent) == 1 and smtp.sent[0]["To"] == EMAIL
    assert len(_tokens()) == 1


def test_email_contains_a_single_use_link_and_only_a_hash_is_stored(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    _forgot(client, "  PRIYA@Example.com ")  # normalised
    message = smtp.sent[0]
    assert message["Subject"] == "Reset your PARE password"
    token = _token_from_email(message)
    assert len(token) >= 40
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "reset-password#token=" in html
    assert NEW_PASSWORD not in message.as_string() and OLD_PASSWORD not in message.as_string()
    (row,) = _tokens()
    assert row.token_hash == password_reset_service.hash_token(token)
    with get_engine().connect() as conn:  # the plaintext token is nowhere in the table
        dump = conn.execute(
            text("SELECT row_to_json(t)::text FROM password_reset_tokens t")
        ).scalar()
    assert token not in dump
    minutes = (row.expires_at - row.created_at).total_seconds() / 60
    assert 15 <= minutes <= 30


def test_a_new_request_invalidates_earlier_links(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    _forgot(client)
    _forgot(client)
    first, second = (_token_from_email(m) for m in smtp.sent)
    assert client.post(f"{API}/reset-password/validate", json={"token": first}).json() == {
        "valid": False
    }
    assert client.post(f"{API}/reset-password/validate", json={"token": second}).json() == {
        "valid": True
    }


def test_inactive_accounts_get_no_email(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false"))
    assert _forgot(client).status_code == 202
    assert smtp.sent == [] and _tokens() == []


def test_email_failure_is_not_revealed(client, user, smtp, caplog) -> None:  # type: ignore[no-untyped-def]
    smtp.fail = True
    r = _forgot(client)
    assert r.status_code == 202 and GENERIC in r.json()["message"]
    assert "Password reset email not sent" in caplog.text  # the logs are being captured
    assert "smtp-secret" not in caplog.text and "secret details" not in caplog.text


def test_without_smtp_nothing_is_sent_and_no_link_is_logged_outside_development(
    client, user, caplog, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("SMTP_HOST", raising=False)
    get_settings.cache_clear()
    assert get_settings().environment == "test"
    assert _forgot(client).status_code == 202
    assert len(_tokens()) == 1
    assert "SMTP is not configured" in caplog.text  # the logs are being captured
    assert "reset-password#token=" not in caplog.text


def test_development_logs_the_link_when_smtp_is_missing(client, user, caplog, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    get_settings.cache_clear()
    try:
        password_reset_service.process_reset_request(get_settings(), EMAIL)
    finally:
        monkeypatch.setenv("ENVIRONMENT", "test")
        get_settings.cache_clear()
    assert "reset-password#token=" in caplog.text


def test_invalid_email_is_rejected(client) -> None:  # type: ignore[no-untyped-def]
    assert _forgot(client, "not-an-email").status_code == 422


# --- resetting --------------------------------------------------------------------------


def test_reset_changes_the_password_and_signs_out_every_session(
    client, make_client, user, smtp
) -> None:  # type: ignore[no-untyped-def]
    assert client.get(f"{API}/me").status_code == 200  # signed in from registration
    _forgot(client)
    token = _token_from_email(smtp.sent[0])
    r = client.post(f"{API}/reset-password", json={"token": token, "new_password": NEW_PASSWORD})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/me").status_code == 401  # old session no longer valid
    other = make_client()
    bad = other.post(f"{API}/login", json={"email": EMAIL, "password": OLD_PASSWORD})
    assert bad.status_code == 401
    good = other.post(f"{API}/login", json={"email": EMAIL, "password": NEW_PASSWORD})
    assert good.status_code == 200
    (row,) = _tokens()
    assert row.used_at is not None


def test_tokens_work_only_once(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    _forgot(client)
    token = _token_from_email(smtp.sent[0])
    body = {"token": token, "new_password": NEW_PASSWORD}
    assert client.post(f"{API}/reset-password", json=body).status_code == 200
    again = client.post(f"{API}/reset-password", json=body | {"new_password": "another-pass-99"})
    assert again.status_code == 400 and again.json()["error"]["code"] == "RESET_TOKEN_INVALID"
    assert client.post(f"{API}/reset-password/validate", json={"token": token}).json() == {
        "valid": False
    }


def test_expired_and_unknown_tokens_are_rejected(client, user, smtp, db_session) -> None:  # type: ignore[no-untyped-def]
    _forgot(client)
    token = _token_from_email(smtp.sent[0])
    db_session.execute(
        update(PasswordResetToken).values(
            created_at=datetime.now(UTC) - timedelta(hours=2),
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )
    db_session.commit()
    for t in (token, "x" * 43):
        r = client.post(f"{API}/reset-password", json={"token": t, "new_password": NEW_PASSWORD})
        assert r.status_code == 400 and r.json()["error"]["code"] == "RESET_TOKEN_INVALID"
        assert "expired" in r.json()["error"]["message"]


def test_new_password_must_meet_the_password_rules(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    _forgot(client)
    token = _token_from_email(smtp.sent[0])
    for weak in ("short1", "onlyletterslong", " spaced-password-1"):
        r = client.post(f"{API}/reset-password", json={"token": token, "new_password": weak})
        assert r.status_code == 422, weak
    # The token is still usable after rejected attempts.
    assert client.post(f"{API}/reset-password/validate", json={"token": token}).json() == {
        "valid": True
    }


def test_reset_requests_are_rate_limited(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    limit = get_settings().password_reset_rate_limit
    codes = [_forgot(client).status_code for _ in range(limit + 1)]
    assert codes[:limit] == [202] * limit and codes[-1] == 429
    assert len(smtp.sent) == limit


def test_reset_works_without_being_signed_in_and_without_csrf_cookie(
    make_client, user, smtp
) -> None:  # type: ignore[no-untyped-def]
    anonymous = make_client()
    _forgot(anonymous)
    token = _token_from_email(smtp.sent[0])
    r = anonymous.post(f"{API}/reset-password", json={"token": token, "new_password": NEW_PASSWORD})
    assert r.status_code == 200


def test_using_a_link_has_its_own_looser_limit(client, user, smtp) -> None:  # type: ignore[no-untyped-def]
    """Requesting emails up to the limit must not block opening and using the link."""
    limit = get_settings().password_reset_rate_limit
    for _ in range(limit):
        _forgot(client)
    token = _token_from_email(smtp.sent[-1])
    assert client.post(f"{API}/reset-password/validate", json={"token": token}).json() == {
        "valid": True
    }
    weak = client.post(
        f"{API}/reset-password", json={"token": token, "new_password": "weakpassword"}
    )
    assert weak.status_code == 422
    ok = client.post(f"{API}/reset-password", json={"token": token, "new_password": NEW_PASSWORD})
    assert ok.status_code == 200
