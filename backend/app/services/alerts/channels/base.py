from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class AlertMessage:
    event_id: str
    kind: str  # opened | resolved
    locale: str
    title: str
    lines: list[str]
    severity: str
    store_name: str
    local_time: str
    link: str
    payload: dict[str, Any] = field(default_factory=dict)  # JSON for webhooks

    @property
    def text(self) -> str:
        return "\n".join([self.title, *self.lines, self.link])


@dataclass
class SendResult:
    ok: bool
    retryable: bool = True
    retry_after: float | None = None
    error: str | None = None

    @classmethod
    def success(cls) -> SendResult:
        return cls(ok=True)

    @classmethod
    def permanent(cls, error: str) -> SendResult:
        return cls(ok=False, retryable=False, error=error)

    @classmethod
    def transient(cls, error: str, retry_after: float | None = None) -> SendResult:
        return cls(ok=False, retryable=True, error=error, retry_after=retry_after)


class ChannelSender(Protocol):
    name: str

    def configured(self) -> bool: ...

    async def send(self, message: AlertMessage, target: str, secret: str | None = None) -> SendResult: ...


def retry_after_header(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
