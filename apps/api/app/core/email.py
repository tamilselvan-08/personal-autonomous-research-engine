"""Outgoing email over SMTP (standard library only).

Configured with SMTP_* environment variables. Credentials stay in the environment and are
never logged. ``send_email`` raises ``EmailNotConfiguredError`` when SMTP_HOST is unset,
and ``EmailDeliveryError`` (with a safe message) when delivery fails.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import Settings

logger = logging.getLogger("pare.email")


class EmailNotConfiguredError(RuntimeError):
    pass


class EmailDeliveryError(RuntimeError):
    pass


def email_configured(settings: Settings) -> bool:
    return bool(settings.smtp_host)


def build_message(
    settings: Settings, *, to: str, subject: str, text: str, html: str | None
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    return message


def send_email(
    settings: Settings, *, to: str, subject: str, text: str, html: str | None = None
) -> None:
    if not settings.smtp_host:
        raise EmailNotConfiguredError("SMTP_HOST is not set.")
    message = build_message(settings, to=to, subject=subject, text=text, html=html)
    timeout = settings.smtp_timeout_seconds
    try:
        if settings.smtp_security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                settings.smtp_host,
                settings.smtp_port,
                timeout=timeout,
                context=ssl.create_default_context(),
            )
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
        with client:
            if settings.smtp_security == "starttls":
                client.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                password = (
                    settings.smtp_password.get_secret_value() if settings.smtp_password else ""
                )
                client.login(settings.smtp_username, password)
            client.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        # The exception text can include server replies; log only its type.
        raise EmailDeliveryError(f"Email delivery failed ({type(exc).__name__}).") from None
