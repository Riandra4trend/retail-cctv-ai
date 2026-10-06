"""LiteLLM gateway for Gemini (PRD "Gemini usage").

* Aliases: ``summary`` -> gemini-3.5-flash-lite, ``rules``/``chat`` -> gemini-3.8-flash, with
  ``fallback`` -> gemini-2.5-flash on 429/errors (LiteLLM Router fallbacks, retries, timeout,
  per-deployment rpm).
* An in-process token bucket plus a persisted daily request budget (``llm_usage``, counted per
  Pacific-time day like the free tier) protect the quota.
* Responses are cached in ``llm_cache`` keyed by sha256(alias + messages + schema + tools).
* Privacy gate: payloads containing images, base64/data URLs or raw bytes are refused - Gemini
  only ever receives aggregated metrics or event JSON.
* Never called from the ingest / real-time paths. Without an API key, with Gemini disabled for
  the organization or with the budget exhausted, :class:`LLMUnavailable` is raised and callers
  fall back to deterministic output.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from app.config import Settings
from app.db import Database
from app.models import LLMCache, LLMUsage, utcnow

log = logging.getLogger(__name__)

ALIASES = ("summary", "rules", "chat", "fallback")
_PACIFIC = ZoneInfo("America/Los_Angeles")
_DATA_URL = re.compile(r"data:[a-z]+/[a-z0-9.+\-]+;base64,", re.IGNORECASE)
_BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{300,}={0,2}")
_IMAGE_PART_TYPES = {"image_url", "input_image", "image", "file", "input_audio", "video_url"}


class LLMUnavailable(Exception):
    """No key / disabled / budget exhausted / provider failure: use the deterministic fallback."""


class LLMPrivacyError(LLMUnavailable):
    pass


class LLMOutputInvalid(Exception):
    def __init__(self, message: str, raw: str | None) -> None:
        super().__init__(message)
        self.raw = raw


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResult:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str | None = None
    parsed: BaseModel | None = None
    cached: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


def privacy_check(payload: Any, path: str = "$") -> None:
    """Raise :class:`LLMPrivacyError` when anything looks like media or binary data."""
    if isinstance(payload, (bytes, bytearray, memoryview)):
        raise LLMPrivacyError(f"binary data at {path} is never sent to the LLM")
    if isinstance(payload, str):
        if _DATA_URL.search(payload):
            raise LLMPrivacyError(f"data URL at {path} is never sent to the LLM")
        if _BASE64_BLOB.search(payload):
            raise LLMPrivacyError(f"base64-like blob at {path} is never sent to the LLM")
        return
    if isinstance(payload, dict):
        if str(payload.get("type", "")).lower() in _IMAGE_PART_TYPES:
            raise LLMPrivacyError(f"media content part at {path} is never sent to the LLM")
        for key, value in payload.items():
            if str(key).lower() in ("image_url", "image", "jpeg_b64", "snapshot_jpeg_b64", "input_image", "inline_data"):
                raise LLMPrivacyError(f"media field {key!r} at {path} is never sent to the LLM")
            privacy_check(value, f"{path}.{key}")
        return
    if isinstance(payload, (list, tuple)):
        for i, item in enumerate(payload):
            privacy_check(item, f"{path}[{i}]")


class TokenBucket:
    def __init__(self, rate_per_minute: int) -> None:
        self.capacity = max(1, rate_per_minute)
        self.tokens = float(self.capacity)
        self.rate = self.capacity / 60.0
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            async with self._lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return True
                wait = (1 - self.tokens) / self.rate
            if time.monotonic() + wait > deadline:
                return False
            await asyncio.sleep(min(wait, 0.5))


def pacific_day(now: datetime | None = None) -> Any:
    return (now or utcnow()).astimezone(_PACIFIC).date()


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def normalize_response(resp: Any) -> LLMResult:
    choices = _get(resp, "choices") or []
    if not choices:
        raise LLMUnavailable("the model returned no choices")
    message = _get(choices[0], "message") or {}
    content = _get(message, "content")
    calls: list[ToolCall] = []
    for i, tc in enumerate(_get(message, "tool_calls") or []):
        fn = _get(tc, "function") or {}
        raw_args = _get(fn, "arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except (ValueError, TypeError):
            args = {}
        calls.append(ToolCall(id=str(_get(tc, "id") or f"call_{i}"), name=str(_get(fn, "name") or ""), arguments=args if isinstance(args, dict) else {}))
    usage = _get(resp, "usage") or {}
    return LLMResult(
        content=content if isinstance(content, str) else None,
        tool_calls=calls,
        model=_get(resp, "model"),
        input_tokens=int(_get(usage, "prompt_tokens", 0) or 0),
        output_tokens=int(_get(usage, "completion_tokens", 0) or 0),
    )


def extract_json(text: str | None) -> Any:
    if not text:
        raise ValueError("empty response")
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        start, end = t.find("{"), t.rfind("}")
        if start >= 0 and end > start:
            return json.loads(t[start : end + 1])
        raise


class LLMGateway:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self._router: Any = None
        self.bucket = TokenBucket(settings.llm_rpm)

    # ------------------------------------------------------------------ configuration
    @property
    def has_key(self) -> bool:
        key = self.settings.gemini_api_key
        return key is not None and bool(key.get_secret_value())

    def enabled(self, gemini_enabled: bool = True) -> bool:
        return self.has_key and gemini_enabled

    def model_for(self, alias: str) -> str:
        return {
            "summary": self.settings.llm_model_summary,
            "rules": self.settings.llm_model_rules,
            "chat": self.settings.llm_model_chat,
            "fallback": self.settings.llm_model_fallback,
        }[alias]

    def router_config(self) -> dict[str, Any]:
        key = self.settings.gemini_api_key.get_secret_value() if self.settings.gemini_api_key else None
        model_list = [
            {
                "model_name": alias,
                "litellm_params": {
                    "model": self.model_for(alias),
                    "api_key": key,
                    "rpm": self.settings.llm_rpm,
                    "timeout": self.settings.llm_timeout_seconds,
                },
            }
            for alias in ALIASES
        ]
        return {
            "model_list": model_list,
            "fallbacks": [{"summary": ["fallback"]}, {"rules": ["fallback"]}, {"chat": ["fallback"]}],
            "num_retries": self.settings.llm_num_retries,
            "timeout": self.settings.llm_timeout_seconds,
            "retry_after": 1,
            "allowed_fails": 3,
            "cooldown_time": 30,
        }

    def _get_router(self) -> Any:
        if self._router is None:
            from litellm import Router  # heavy import: only when an LLM call actually happens

            self._router = Router(**self.router_config())
        return self._router

    async def _acompletion(self, alias: str, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        """The single boundary to LiteLLM (patched in tests)."""
        return await self._get_router().acompletion(model=alias, messages=messages, **kwargs)

    # ------------------------------------------------------------------ main entry
    async def complete(
        self,
        alias: str,
        messages: list[dict[str, Any]],
        *,
        schema: type[BaseModel] | None = None,
        json_schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        use_cache: bool = True,
        gemini_enabled: bool = True,
    ) -> LLMResult:
        if alias not in ALIASES:
            raise ValueError(f"unknown LLM alias {alias!r}")
        privacy_check(messages)
        if not self.enabled(gemini_enabled):
            raise LLMUnavailable("Gemini is not configured or disabled")
        schema_doc = json_schema or (schema.model_json_schema() if schema else None)
        key = hashlib.sha256(
            json.dumps({"a": alias, "m": messages, "s": schema_doc, "t": tools}, sort_keys=True, default=str).encode()
        ).hexdigest()
        if use_cache:
            cached = await self._cache_get(key)
            if cached is not None:
                result = LLMResult(
                    content=cached.get("content"),
                    tool_calls=[ToolCall(**tc) for tc in cached.get("tool_calls", [])],
                    model=cached.get("model"),
                    cached=True,
                )
                if schema is not None:
                    result.parsed = self._parse(schema, result.content)
                self._count(alias, "cache")
                return result
        await self._check_budget()
        if not await self.bucket.acquire(timeout=3.0):
            self._count(alias, "rate_limited")
            raise LLMUnavailable("LLM rate limit reached; try again shortly")
        kwargs: dict[str, Any] = {"temperature": temperature}
        if schema_doc is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": (schema.__name__ if schema else "response"), "schema": schema_doc},
            }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        try:
            resp = await self._acompletion(alias, messages, **kwargs)
        except LLMUnavailable:
            raise
        except Exception as exc:
            await self._record_usage(self.model_for(alias), ok=False)
            self._count(alias, "error")
            log.warning("LLM call (%s) failed: %s", alias, exc.__class__.__name__)
            raise LLMUnavailable(f"LLM provider error: {exc.__class__.__name__}") from exc
        result = normalize_response(resp)
        await self._record_usage(result.model or self.model_for(alias), ok=True, tokens=(result.input_tokens, result.output_tokens))
        self._count(alias, "ok")
        if schema is not None:
            result.parsed = self._parse(schema, result.content)  # may raise LLMOutputInvalid (not cached)
        if use_cache:
            await self._cache_put(key, alias, result)
        return result

    def _parse(self, schema: type[BaseModel], content: str | None) -> BaseModel:
        try:
            return schema.model_validate(extract_json(content))
        except (ValueError, ValidationError) as exc:
            raise LLMOutputInvalid(f"response does not match {schema.__name__}: {exc}", content) from exc

    def _count(self, alias: str, outcome: str) -> None:
        try:
            from app.metrics import LLM_CALLS

            LLM_CALLS.labels(alias=alias, outcome=outcome).inc()
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------ budget & cache
    async def requests_today(self) -> int:
        async with self.db.session() as session:
            total = (await session.execute(select(func.coalesce(func.sum(LLMUsage.requests), 0)).where(LLMUsage.day == pacific_day()))).scalar_one()
        return int(total or 0)

    async def _check_budget(self) -> None:
        if await self.requests_today() >= self.settings.llm_daily_request_budget:
            raise LLMUnavailable("daily LLM budget exhausted")

    async def _record_usage(self, model: str, *, ok: bool, tokens: tuple[int, int] = (0, 0)) -> None:
        try:
            async with self.db.session() as session:
                day = pacific_day()
                row = (await session.execute(select(LLMUsage).where(LLMUsage.day == day, LLMUsage.model == model))).scalar_one_or_none()
                if row is None:
                    row = LLMUsage(day=day, model=model, requests=0, failures=0, input_tokens=0, output_tokens=0)
                    session.add(row)
                row.requests += 1
                if not ok:
                    row.failures += 1
                row.input_tokens += tokens[0]
                row.output_tokens += tokens[1]
                await session.commit()
        except Exception:
            log.warning("could not record LLM usage", exc_info=True)

    async def _cache_get(self, key: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(LLMCache, key)
            if row is None or row.expires_at <= utcnow():
                return None
            return dict(row.response)

    async def _cache_put(self, key: str, alias: str, result: LLMResult) -> None:
        data = {
            "content": result.content,
            "tool_calls": [{"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in result.tool_calls],
            "model": result.model,
        }
        try:
            async with self.db.session() as session:
                row = await session.get(LLMCache, key)
                expires = utcnow() + timedelta(seconds=self.settings.llm_cache_ttl_seconds)
                if row is None:
                    session.add(LLMCache(key=key, alias=alias, model=result.model, response=data, expires_at=expires))
                else:
                    row.response, row.model, row.expires_at = data, result.model, expires
                await session.commit()
        except Exception:
            log.warning("could not store LLM cache entry", exc_info=True)
