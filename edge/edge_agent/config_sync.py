"""Edge configuration sync (architecture 3.2, ``GET /api/v1/edge/config``).

* Polls every ``EDGE_CONFIG_POLL_SECONDS`` with ``Authorization: Bearer <device token>`` and
  ``If-None-Match: "<version>"``; ``304`` is a no-op, ``200`` is validated with
  :class:`~cctv_contracts.config.EdgeConfig` before anything changes.
* The last valid document is cached atomically (temp file + ``os.replace``) at
  ``DATA_DIR/config_cache.json`` and loaded first on start-up, so the box keeps enforcing rules
  while the internet is down.
* An invalid document keeps the previous config and is surfaced as ``config_error`` in the
  health message; ``401``/``403`` is logged loudly, keeps the cache and is surfaced as well.
* A ``config_changed`` command triggers an immediate refresh.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
from cctv_contracts.config import EdgeConfig
from pydantic import ValidationError

log = logging.getLogger(__name__)

ConfigCallback = Callable[[EdgeConfig], Awaitable[None] | None]


def _short_validation_error(exc: ValidationError, limit: int = 3) -> str:
    parts = []
    for err in exc.errors()[:limit]:
        loc = ".".join(str(p) for p in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    more = len(exc.errors()) - limit
    return "; ".join(parts) + (f" (+{more} more)" if more > 0 else "")


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class ConfigSync:
    def __init__(
        self,
        *,
        backend_url: str,
        token: str | None,
        data_dir: Path,
        poll_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
        on_config: ConfigCallback | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.backend_url = backend_url.rstrip("/")
        self.token = token
        self.cache_path = Path(data_dir) / "config_cache.json"
        self.poll_seconds = poll_seconds
        self._own_client = client is None
        self.client = client or httpx.AsyncClient(timeout=15.0)
        self.on_config = on_config
        self.clock = clock
        self.current: EdgeConfig | None = None
        self.etag: str | None = None
        self.config_error: str | None = None
        self.auth_error = False
        self.last_success: float | None = None
        self._refresh = asyncio.Event()
        self._last_net_warn = 0.0

    # ------------------------------------------------------------------ cache

    def load_cache(self) -> EdgeConfig | None:
        if not self.cache_path.exists():
            return None
        try:
            cfg = EdgeConfig.model_validate_json(self.cache_path.read_bytes())
        except (ValidationError, ValueError, OSError) as exc:
            msg = _short_validation_error(exc) if isinstance(exc, ValidationError) else str(exc)
            log.warning("cached config is unusable (%s); waiting for the backend", msg)
            self.config_error = f"cached config invalid: {msg}"[:1000]
            return None
        if not cfg.version:
            cfg = cfg.with_version()
        self.current = cfg
        self.etag = cfg.version
        log.info("loaded cached config", extra={"config_version": cfg.version, "cameras": len(cfg.cameras)})
        return cfg

    def _write_cache(self, cfg: EdgeConfig) -> None:
        try:
            write_atomic(self.cache_path, cfg.model_dump_json().encode("utf-8"))
        except OSError as exc:
            log.error("could not write the config cache: %s", exc)

    # ------------------------------------------------------------------ polling

    async def poll_once(self) -> bool:
        """Fetch the config once. Returns True when a new config was applied."""
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.etag:
            headers["If-None-Match"] = f'"{self.etag}"'
        try:
            resp = await self.client.get(f"{self.backend_url}/api/v1/edge/config", headers=headers)
        except httpx.HTTPError as exc:
            now = self.clock()
            if now - self._last_net_warn > 300:
                log.warning("config poll failed (%s); keeping the current config", type(exc).__name__)
                self._last_net_warn = now
            return False
        if resp.status_code == 304:
            self.last_success = self.clock()
            self._clear_auth()
            return False
        if resp.status_code in (401, 403):
            if not self.auth_error:
                log.error(
                    "backend rejected the edge device token (HTTP %s) - check EDGE_TOKEN; keeping the cached config",
                    resp.status_code,
                )
            self.auth_error = True
            self.config_error = f"unauthorized (HTTP {resp.status_code}): the device token was rejected"
            return False
        if resp.status_code != 200:
            log.warning("config poll returned HTTP %s; keeping the current config", resp.status_code)
            return False
        self._clear_auth()
        try:
            data: Any = resp.json()
            cfg = EdgeConfig.model_validate(data)
        except (ValueError, json.JSONDecodeError) as exc:
            self.config_error = f"invalid config: not JSON ({exc})"[:1000]
            log.error("backend sent an unparsable config; keeping the previous one")
            return False
        except ValidationError as exc:
            self.config_error = f"invalid config: {_short_validation_error(exc)}"[:1000]
            log.error("backend sent an invalid config; keeping the previous one", extra={"error": self.config_error})
            return False
        etag = (resp.headers.get("ETag") or "").strip().strip('"').removeprefix("W/").strip('"')
        if not cfg.version:
            cfg = cfg.with_version()
        version = etag or cfg.version
        self.last_success = self.clock()
        self.config_error = None
        if self.current is not None and self.current.version == cfg.version:
            self.etag = version
            return False
        self.etag = version
        self.current = cfg
        self._write_cache(cfg)
        log.info("new config received", extra={"config_version": cfg.version, "cameras": len(cfg.cameras), "rules": len(cfg.rules)})
        if self.on_config is not None:
            res = self.on_config(cfg)
            if inspect.isawaitable(res):
                await res
        return True

    def _clear_auth(self) -> None:
        if self.auth_error:
            log.info("backend accepted the device token again")
        if self.auth_error and self.config_error and self.config_error.startswith("unauthorized"):
            self.config_error = None
        self.auth_error = False

    def trigger_refresh(self) -> None:
        self._refresh.set()

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.poll_once()
            except Exception:  # never let the poll loop die
                log.exception("config poll crashed")
            self._refresh.clear()
            waiter = asyncio.ensure_future(self._refresh.wait())
            stopper = asyncio.ensure_future(stop.wait())
            try:
                await asyncio.wait({waiter, stopper}, timeout=self.poll_seconds, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for f in (waiter, stopper):
                    if not f.done():
                        f.cancel()

    async def close(self) -> None:
        if self._own_client:
            await self.client.aclose()
