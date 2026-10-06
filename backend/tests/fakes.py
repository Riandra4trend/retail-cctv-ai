"""Test doubles: an in-process NATS bus with scriptable edge responders."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cctv_contracts.commands import CommandReply, EdgeCommand

from app.services.bus import BusMessage, BusTimeout, BusUnavailable, Subscription


def subject_matches(pattern: str, subject: str) -> bool:
    p_parts, s_parts = pattern.split("."), subject.split(".")
    for i, p in enumerate(p_parts):
        if p == ">":
            return len(s_parts) > i
        if i >= len(s_parts):
            return False
        if p != "*" and p != s_parts[i]:
            return False
    return len(p_parts) == len(s_parts)


@dataclass
class Published:
    subject: str
    data: bytes
    headers: dict[str, str] | None


@dataclass
class FakeBus:
    connected: bool = True
    published: list[Published] = field(default_factory=list)
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    responders: list[tuple[str, Callable[..., Any]]] = field(default_factory=list)
    subs: list[Subscription] = field(default_factory=list)

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def publish(self, subject: str, data: bytes, headers: dict[str, str] | None = None) -> None:
        if not self.connected:
            raise BusUnavailable("down")
        self.published.append(Published(subject, data, headers))
        for sub in list(self.subs):
            if sub.active and subject_matches(sub.subject, subject):
                await sub.handler(BusMessage(subject=subject, data=data, headers=dict(headers or {})))

    async def request(self, subject: str, data: bytes, timeout: float) -> bytes:
        if not self.connected:
            raise BusUnavailable("down")
        doc = json.loads(data)
        self.requests.append((subject, doc))
        for pattern, fn in self.responders:
            if subject_matches(pattern, subject):
                result = fn(EdgeCommand.model_validate(doc))
                if inspect.isawaitable(result):
                    result = await result
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, CommandReply):
                    return result.model_dump_json().encode()
                return json.dumps(result).encode()
        raise BusUnavailable("no responders")

    async def subscribe(self, subject: str, handler: Any, queue: str | None = None) -> Subscription:
        sub = Subscription(self, subject, handler, queue)
        self.subs.append(sub)
        return sub

    async def _unsubscribe(self, sub: Subscription) -> None:
        if sub in self.subs:
            self.subs.remove(sub)

    # ------------------------------------------------------------------ helpers
    def respond(self, pattern: str, fn: Callable[..., Any]) -> None:
        self.responders.insert(0, (pattern, fn))

    def edge_ok(self, store_id: Any, data: dict[str, Any] | Callable[[EdgeCommand], dict[str, Any]] | None = None) -> list[EdgeCommand]:
        """Answer every command for the store with ok=True (optionally with data)."""
        seen: list[EdgeCommand] = []

        def handler(cmd: EdgeCommand) -> CommandReply:
            seen.append(cmd)
            payload = data(cmd) if callable(data) else (data or {})
            return CommandReply(request_id=cmd.request_id, ok=True, data=payload)

        self.respond(f"cctv.cmd.{store_id}", handler)
        return seen

    def edge_timeout(self, store_id: Any) -> None:
        def handler(cmd: EdgeCommand) -> Exception:
            return BusTimeout("timeout")

        self.respond(f"cctv.cmd.{store_id}", handler)

    def commands(self, ctype: str | None = None) -> list[dict[str, Any]]:
        return [doc for _, doc in self.requests if ctype is None or doc.get("type") == ctype]


class FakeJsMsg:
    """Minimal JetStream message for consumer tests."""

    class _Meta:
        def __init__(self, n: int) -> None:
            self.num_delivered = n

    def __init__(self, subject: str, data: bytes, num_delivered: int = 1) -> None:
        self.subject = subject
        self.data = data
        self.headers: dict[str, str] = {}
        self.metadata = self._Meta(num_delivered)
        self.acked = False
        self.naked: float | None = None

    async def ack(self) -> None:
        self.acked = True

    async def nak(self, delay: float | None = None) -> None:
        self.naked = delay if delay is not None else 0.0

    async def term(self) -> None:
        self.acked = True


async def wait_for(predicate: Callable[[], bool], timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()
