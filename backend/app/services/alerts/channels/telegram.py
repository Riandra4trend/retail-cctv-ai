"""Telegram Bot API ``sendMessage`` (HTML). Never attaches clips: only a deep link to the app."""

from __future__ import annotations

import html

import httpx

from app.config import Settings

from .base import AlertMessage, SendResult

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
        description = str(data.get("description") or f"HTTP {resp.status_code}")[:300]
        if resp.status_code == 429:
            retry_after = (data.get("parameters") or {}).get("retry_after")
            return SendResult.transient(f"telegram rate limited: {description}", float(retry_after) if retry_after else None)
        if resp.status_code >= 500:
            return SendResult.transient(f"telegram error: {description}")
        return SendResult.permanent(f"telegram rejected the message: {description}")
