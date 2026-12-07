"""Password reset: request a link, check a link, set a new password.

Security properties:

* Tokens are 256-bit values from ``secrets``; only their SHA-256 hash is stored.
* A token expires after ``PASSWORD_RESET_TOKEN_MINUTES`` (15–30), works once, and every
  earlier unused token of the user is invalidated when a new one is issued.
* Requesting a reset never reveals whether an account exists: the API always answers the
  same way, and the lookup and email happen in a background task so timing doesn't differ.
* Resetting the password invalidates all of the user's outstanding tokens and signs out
  every existing session (``token_version`` is incremented).
* Passwords are only ever stored as bcrypt hashes and never sent by email.
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.db import get_session_factory
from app.core.email import (
    EmailDeliveryError,
    EmailNotConfiguredError,
    email_configured,
    send_email,
)
from app.core.errors import AppError
from app.core.security import hash_password
from app.models import PasswordResetToken, User
from app.services import audit_service
from app.services.auth_service import get_by_email

logger = logging.getLogger("pare.auth")

INVALID_TOKEN = "This reset link is invalid or has expired. Request a new one."  # noqa: S105


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def reset_link(settings: Settings, token: str) -> str:
    # The token is in the URL fragment: browsers never send it to the web server, so it
    # can't end up in server access logs or Referer headers.
    return f"{settings.web_base_url.rstrip('/')}/reset-password#token={token}"


def issue_token(db: Session, settings: Settings, user: User) -> str:
    """Create a token for ``user``, invalidating their earlier ones. Commits."""
    now = datetime.now(UTC)
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    token = new_token()
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            created_at=now,
            expires_at=now + timedelta(minutes=settings.password_reset_token_minutes),
        )
    )
    audit_service.record(
        db,
        actor_id=user.id,
        action="user.password_reset_requested",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    return token


def _email_text(settings: Settings, user: User, link: str) -> tuple[str, str]:
    minutes = settings.password_reset_token_minutes
    text = (
        f"Hello {user.display_name},\n\n"
        "Someone asked to reset the password of your PARE account. If it was you, open this "
        f"link within {minutes} minutes to choose a new password:\n\n{link}\n\n"
        "The link works once. If you didn't ask for this, ignore this email; your password "
        "stays the same.\n"
    )
    html = (
        f"<p>Hello {_escape(user.display_name)},</p>"
        "<p>Someone asked to reset the password of your PARE account. If it was you, open this "
        f"link within {minutes} minutes to choose a new password:</p>"
        f'<p><a href="{_escape(link)}">Reset your password</a></p>'
        "<p>The link works once. If you didn't ask for this, ignore this email; your password "
        "stays the same.</p>"
    )
    return text, html


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def process_reset_request(settings: Settings, email: str) -> None:
    """Background task: issue a token and email it, if the account exists and is active.

    Runs after the response is sent, with its own database session. Never raises.
    """
    try:
        with get_session_factory()() as db:
            user = get_by_email(db, email)
            if user is None or not user.is_active:
                logger.info("Password reset requested for an unknown or inactive account")
                return
            token = issue_token(db, settings, user)
            link = reset_link(settings, token)
            if not email_configured(settings):
                if settings.environment == "development":
                    logger.warning(
                        "SMTP is not configured; development reset link for %s: %s",
                        user.email,
                        link,
                    )
                else:
                    logger.warning("Password reset requested but SMTP is not configured")
                return
            text, html = _email_text(settings, user, link)
            try:
                send_email(
                    settings,
                    to=user.email,
                    subject="Reset your PARE password",
                    text=text,
                    html=html,
                )
                logger.info("Password reset email sent", extra={"user_id": str(user.id)})
            except (EmailDeliveryError, EmailNotConfiguredError) as exc:
                logger.error("Password reset email not sent: %s", exc)
    except Exception:  # noqa: BLE001 - a background task must not crash the worker
        logger.exception("Password reset request failed")


def _usable_token(db: Session, token: str, *, lock: bool = False) -> PasswordResetToken | None:
    if not token or len(token) > 200:
        return None
    query = select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token))
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    now = datetime.now(UTC)
    if row is None or row.used_at or row.invalidated_at or row.expires_at <= now:
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    return row


def token_is_valid(db: Session, token: str) -> bool:
    """For the reset screen: is this link still usable? Does not consume it."""
    return _usable_token(db, token) is not None


def reset_password(db: Session, settings: Settings, token: str, new_password: str) -> None:
    row = _usable_token(db, token, lock=True)
    if row is None:
        db.rollback()
        raise AppError(INVALID_TOKEN, code="RESET_TOKEN_INVALID", status_code=400)
    user = db.get(User, row.user_id, with_for_update=True)
    assert user is not None  # checked by _usable_token  # noqa: S101
    now = datetime.now(UTC)
    user.password_hash = hash_password(new_password, rounds=settings.bcrypt_rounds)
    user.token_version += 1  # signs out every existing session
    row.used_at = now
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.id != row.id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
    )
    audit_service.record(
        db,
        actor_id=user.id,
        action="user.password_reset",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    logger.info("Password reset completed", extra={"user_id": str(user.id)})
