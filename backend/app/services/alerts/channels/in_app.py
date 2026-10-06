"""In-app notifications are created synchronously when the event is first seen (see
:mod:`app.services.alerts.planner`); this sender only exists so a re-queued in-app delivery
is marked sent by the dispatcher."""

from __future__ import annotations

from .base import AlertMessage, SendResult


class InAppSender:
    name = "in_app"

    def configured(self) -> bool:
        return True

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult:
        return SendResult.success()
