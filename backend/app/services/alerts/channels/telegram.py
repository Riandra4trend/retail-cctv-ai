"""Telegram Bot API ``sendMessage`` (HTML). Never attaches clips: only a deep link to the app.

Telegram's own error text is logged; deliveries and the channel test only carry fixed reasons.
"""

from __future__ import annotations

import html
import logging

import httpx

from app.config import Settings

from .base import AlertMessage, SendResult

log = logging.getLogger(__name__)

KNOWN_ERRORS = (
    ("chat not found", "chat not found: check the chat id and that the bot was added to the chat"),
    ("blocked by the user", "the bot was blocked by the recipient"),
    ("not a member", "the bot is not a member of this chat"),
    ("kicked", "the bot was removed from this chat"),
    ("unauthorized", "the bot token was rejected"),
)

_SEVERITY_ICON = {"critical": "\U0001f534", "high": "\U0001f7e0", "medium": "\U0001f7e1", "low": "⚪"}


def render_html(message: AlertMessage) -> str:
    icon = "✅" if message.kind == "resolved" else _SEVERITY_ICON.get(message.severity, "")
    head = f"{icon} <b>{html.escape(message.title)}</b>".strip()
    body = "\n".join(html.escape(line) for line in message.lines if line)
    label = "Lihat di aplikasi" if message.locale == "id" else "Open in app"
    link = f'<a href="{html.escape(message.link, quote=True)}">{label}</a>'
    return "\n".join(p for p in (head, body, link) if p)


class TelegramSender:
    name = "telegram"

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http

    def configured(self) -> bool:
        tok = self.settings.telegram_bot_token
        return tok is not None and bool(tok.get_secret_value())

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult:
        if not self.configured():
            return SendResult.permanent("telegram is not configured")
        token = self.settings.telegram_bot_token.get_secret_value()  # type: ignore[union-attr]
        url = f"{self.settings.telegram_api_base.rstrip('/')}/bot{token}/sendMessage"
        body = {
            "chat_id": target,
            "text": render_html(message)[:4096],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = await self.http.post(url, json=body, timeout=self.settings.alert_http_timeout_seconds)
        except httpx.HTTPError as exc:
            return SendResult.transient(f"telegram request failed: {exc.__class__.__name__}")
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code == 200 and data.get("ok", True):
            return SendResult.success()
        description = str(data.get("description") or "")[:300]
        log.warning("telegram send failed", extra={"status": resp.status_code, "provider_error": description})
        if resp.status_code == 429:
            retry_after = (data.get("parameters") or {}).get("retry_after")
            return SendResult.transient(f"telegram rate limited (HTTP {resp.status_code})", float(retry_after) if retry_after else None)
        if resp.status_code >= 500:
            return SendResult.transient(f"telegram error (HTTP {resp.status_code})")
        return SendResult.permanent(f"telegram rejected the message: {known_reason(resp.status_code, description)}")


def known_reason(status: int, description: str) -> str:
    """A fixed reason for Telegram's error text; the text itself is never stored or returned."""
    lowered = description.lower()
    return next((reason for needle, reason in KNOWN_ERRORS if needle in lowered), f"HTTP {status}")
