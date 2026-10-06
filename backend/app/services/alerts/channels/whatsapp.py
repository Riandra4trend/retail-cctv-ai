"""WhatsApp Business Cloud API template message."""

from __future__ import annotations

import httpx

from app.config import Settings

from .base import AlertMessage, SendResult, retry_after_header


class WhatsAppSender:
    name = "whatsapp"

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http

    def configured(self) -> bool:
        return self.settings.whatsapp_token is not None and bool(self.settings.whatsapp_phone_number_id)

    def body(self, message: AlertMessage, target: str) -> dict[str, object]:
        lang = "id" if message.locale == "id" else "en_US"
        params = [message.title, message.store_name, message.local_time, message.link]
        return {
            "messaging_product": "whatsapp",
            "to": target.lstrip("+"),
            "type": "template",
            "template": {
                "name": self.settings.whatsapp_template_name,
                "language": {"code": lang},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": p[:1000]} for p in params]}],
            },
        }

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult:
        if not self.configured():
            return SendResult.permanent("whatsapp is not configured")
        url = f"{self.settings.whatsapp_api_base.rstrip('/')}/{self.settings.whatsapp_phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {self.settings.whatsapp_token.get_secret_value()}"}  # type: ignore[union-attr]
        try:
            resp = await self.http.post(url, json=self.body(message, target), headers=headers, timeout=self.settings.alert_http_timeout_seconds)
        except httpx.HTTPError as exc:
            return SendResult.transient(f"whatsapp request failed: {exc.__class__.__name__}")
        if 200 <= resp.status_code < 300:
            return SendResult.success()
        try:
            err = (resp.json().get("error") or {}).get("message") or f"HTTP {resp.status_code}"
        except ValueError:
            err = f"HTTP {resp.status_code}"
        if resp.status_code == 429:
            return SendResult.transient(f"whatsapp rate limited: {err}", retry_after_header(resp.headers.get("retry-after")))
        if resp.status_code >= 500:
            return SendResult.transient(f"whatsapp error: {err}")
        return SendResult.permanent(f"whatsapp rejected the message: {str(err)[:300]}")
