"""Signed JSON webhooks: ``X-CCTV-Signature: sha256=HMAC(secret, "<timestamp>.<body>")``."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import httpx

from app.config import Settings

from .base import AlertMessage, SendResult, retry_after_header


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


class WebhookSender:
    name = "webhook"

    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http

    def configured(self) -> bool:
        return True

    def default_secret(self) -> str:
        if self.settings.webhook_signing_secret is not None:
            return self.settings.webhook_signing_secret.get_secret_value()
        return self.settings.derive_key("webhook").hex()

    def body(self, message: AlertMessage) -> bytes:
        doc = {
            "type": f"event.{message.kind}",
            "event_id": message.event_id,
            "title": message.title,
            "severity": message.severity,
            "store_name": message.store_name,
            "link": message.link,
            "event": message.payload,
        }
        return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult:
        body = self.body(message)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "cctv-backend-webhook/1",
            "X-CCTV-Timestamp": timestamp,
            "X-CCTV-Signature": sign(secret or self.default_secret(), timestamp, body),
            "X-CCTV-Event": message.kind,
        }
        try:
            resp = await self.http.post(target, content=body, headers=headers, timeout=self.settings.alert_http_timeout_seconds)
        except httpx.HTTPError as exc:
            return SendResult.transient(f"webhook request failed: {exc.__class__.__name__}")
        if 200 <= resp.status_code < 300:
            return SendResult.success()
        if resp.status_code == 429 or resp.status_code >= 500:
            return SendResult.transient(f"webhook answered HTTP {resp.status_code}", retry_after_header(resp.headers.get("retry-after")))
        if resp.status_code in (408, 425):
            return SendResult.transient(f"webhook answered HTTP {resp.status_code}")
        return SendResult.permanent(f"webhook answered HTTP {resp.status_code}")
