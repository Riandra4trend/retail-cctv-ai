"""E-mail via SMTP (stdlib ``smtplib`` in a worker thread)."""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from app.config import Settings

from .base import AlertMessage, SendResult


class EmailSender:
    name = "email"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def configured(self) -> bool:
        return bool(self.settings.smtp_host)

    def build(self, message: AlertMessage, target: str) -> EmailMessage:
        msg = EmailMessage()
        prefix = "[CCTV] "
        msg["Subject"] = (prefix + message.title)[:250]
        msg["From"] = self.settings.smtp_from
        msg["To"] = target
        msg.set_content("\n".join([message.title, "", *message.lines, "", message.link]))
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self.settings
        timeout = s.alert_http_timeout_seconds
        if s.smtp_ssl:
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host or "", s.smtp_port, timeout=timeout, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s.smtp_host or "", s.smtp_port, timeout=timeout)
        try:
            if s.smtp_starttls and not s.smtp_ssl:
                server.starttls(context=ssl.create_default_context())
            if s.smtp_user:
                server.login(s.smtp_user, s.smtp_password.get_secret_value() if s.smtp_password else "")
            server.send_message(msg)
        finally:
            try:
                server.quit()
            except Exception:
                pass

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult:
        if not self.configured():
            return SendResult.permanent("email is not configured")
        try:
            await asyncio.to_thread(self._send_sync, self.build(message, target))
        except smtplib.SMTPRecipientsRefused:
            return SendResult.permanent("recipient refused by the mail server")
        except smtplib.SMTPAuthenticationError:
            return SendResult.permanent("SMTP authentication failed")
        except (smtplib.SMTPException, OSError) as exc:
            return SendResult.transient(f"SMTP error: {exc.__class__.__name__}")
        return SendResult.success()
