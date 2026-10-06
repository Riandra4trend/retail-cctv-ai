"""Small in-process per-user rate limiter for expensive endpoints (LLM features)."""

from __future__ import annotations

import time
from collections import defaultdict, deque

from app.errors import RateLimited


class UserRateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, per_minute: int) -> None:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] >= 60.0:
            q.popleft()
        if len(q) >= max(1, per_minute):
            retry = int(60 - (now - q[0])) + 1
            raise RateLimited(headers={"Retry-After": str(retry)}, details={"retry_after_seconds": retry})
        q.append(now)


limiter = UserRateLimiter()
