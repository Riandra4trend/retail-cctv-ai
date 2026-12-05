"""Application settings (environment variables with the ``CCTV_`` prefix)."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from cctv_contracts.logs import default_level, normalize_level

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CCTV_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # ------------------------------------------------------------------ general
    env: Literal["development", "test", "staging", "production"] = "development"
    # CCTV_LOG_LEVEL or LOG_LEVEL (stdlib or pino names); unset: info in production, debug elsewhere.
    log_level: str | None = Field(default=None, validation_alias=AliasChoices("CCTV_LOG_LEVEL", "LOG_LEVEL"))
    # JSON lines on stdout; unset: on in production, readable text elsewhere.
    log_json: bool | None = None
    api_prefix: str = "/api/v1"
    # Comma-separated string ("http://a,http://b") or a JSON list.
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"])
    # Base URLs used to build links (Telegram deep links, absolute media URLs). When the API
    # base URL (CCTV_PUBLIC_BASE_URL) is empty, signed media URLs are relative
    # (``/api/v1/media/stream/...``).
    public_web_url: str = "http://localhost:5173"
    public_api_url: str = Field(default="", validation_alias=AliasChoices("CCTV_PUBLIC_BASE_URL", "CCTV_PUBLIC_API_URL"))

    # ------------------------------------------------------------------ secrets
    # Master secret: Fernet key for camera URLs / channel secrets, HMAC for media tokens and
    # the dev-mode JWT key are all derived from it. Must be changed in production.
    secret_key: SecretStr = SecretStr("dev-only-insecure-secret-change-me")

    # ------------------------------------------------------------------ database
    database_url: str = f"sqlite+aiosqlite:///{(BACKEND_ROOT / 'data' / 'cctv.db').as_posix()}"
    db_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # Create tables with ``metadata.create_all`` on startup (SQLite development only; Postgres
    # deployments use Alembic migrations).
    db_auto_create: bool = True
    # Read by docker-entrypoint.sh (``alembic upgrade head`` before starting the API).
    migrate_on_start: bool = False

    # ------------------------------------------------------------------ auth
    auth_mode: Literal["oidc", "dev"] = "dev"
    # Browser-facing issuer (the ``iss`` claim), e.g. http://localhost:8080/realms/cctv
    oidc_issuer: str | None = None
    # In-cluster JWKS URL, e.g. http://keycloak:8080/realms/cctv/protocol/openid-connect/certs
    oidc_jwks_url: str | None = None
    oidc_audience: str | None = None
    oidc_client_id: str | None = "cctv-web"
    oidc_jwks_cache_seconds: int = 600
    oidc_leeway_seconds: int = 30
    # HS256 key for dev-mode tokens; derived from CCTV_SECRET_KEY when unset.
    dev_jwt_secret: SecretStr | None = None
    dev_token_ttl_seconds: int = 12 * 3600
    bootstrap_admin_email: str | None = None
    bootstrap_org_name: str = "My Organization"

    # ------------------------------------------------------------------ NATS
    # Empty = NATS disabled (API still serves; edge commands answer 503 edge_unavailable).
    nats_url: str | None = None
    nats_user: str | None = None
    nats_password: SecretStr | None = None
    nats_token: SecretStr | None = None
    nats_connect_timeout_seconds: float = 3.0
    edge_command_timeout_seconds: float = 8.0
    discover_extra_timeout_seconds: float = 5.0
    snapshot_cache_seconds: float = 10.0
    config_changed_debounce_seconds: float = 2.0
    edge_offline_after_seconds: int = 90
    live_state_max_age_seconds: int = 30
    live_renew_seconds: float = 10.0

    # ------------------------------------------------------------------ storage
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = str(BACKEND_ROOT / "data" / "media")
    s3_endpoint_url: str | None = Field(default=None, validation_alias=AliasChoices("CCTV_S3_ENDPOINT", "CCTV_S3_ENDPOINT_URL"))
    s3_access_key: str | None = None
    s3_secret_key: SecretStr | None = None
    s3_bucket: str = "cctv-media"
    s3_region: str = "us-east-1"
    s3_create_bucket: bool = True
    media_token_ttl_seconds: int = 900
    plan_url_ttl_seconds: int = 3600
    max_clip_bytes: int = 50 * 1024 * 1024
    max_snapshot_bytes: int = 5 * 1024 * 1024
    max_plan_bytes: int = 10 * 1024 * 1024

    # ------------------------------------------------------------------ analytics
    analytics_backend: Literal["sql", "clickhouse"] = "sql"
    # e.g. http://clickhouse:8123 (https -> TLS); overrides host/port/secure when set.
    clickhouse_url: str | None = None
    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "default"
    clickhouse_password: SecretStr | None = None
    clickhouse_database: str = "cctv"
    clickhouse_secure: bool = False
    clickhouse_apply_ddl: bool = True

    # ------------------------------------------------------------------ workers
    run_workers_in_api: bool = False
    worker_ingest_batch: int = 100
    worker_ingest_max_deliver: int = 10
    dispatcher_poll_seconds: float = 1.0
    summary_check_minutes: int = 15
    stale_edge_check_seconds: int = 60

    # ------------------------------------------------------------------ alert channels
    telegram_bot_token: SecretStr | None = None
    telegram_api_base: str = "https://api.telegram.org"
    whatsapp_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_template_name: str = "cctv_alert"
    whatsapp_api_base: str = "https://graph.facebook.com/v21.0"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "cctv-alerts@localhost"
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    webhook_signing_secret: SecretStr | None = Field(default=None, validation_alias=AliasChoices("CCTV_WEBHOOK_SECRET", "CCTV_WEBHOOK_SIGNING_SECRET"))
    alert_max_attempts: int = 5
    alert_rate_limit_per_minute: int = 20
    alert_http_timeout_seconds: float = 10.0

    # ------------------------------------------------------------------ LLM (Gemini via LiteLLM)
    gemini_api_key: SecretStr | None = None
    llm_model_summary: str = "gemini/gemini-3.5-flash-lite"
    llm_model_rules: str = "gemini/gemini-3.8-flash"
    llm_model_chat: str = "gemini/gemini-3.8-flash"
    llm_model_fallback: str = "gemini/gemini-2.5-flash"
    llm_timeout_seconds: float = 30.0
    llm_num_retries: int = 2
    llm_rpm: int = 10
    llm_daily_request_budget: int = 500
    llm_cache_ttl_seconds: int = 6 * 3600
    llm_user_rate_per_minute: int = 20

    # ------------------------------------------------------------------ features / demo
    feature_outside_food: bool = False
    demo_edge_token_kemang: SecretStr = SecretStr("cctv_edge_demokmg0_kemang-dev-only-change-me")
    demo_edge_token_senopati: SecretStr = SecretStr("cctv_edge_demosnp0_senopati-dev-only-change-me")

    @field_validator("log_level")
    @classmethod
    def _log_level(cls, v: str | None) -> str | None:
        return normalize_level(v)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                return json.loads(text)
            return [o.strip() for o in text.split(",") if o.strip()]
        return v

    @field_validator(
        "nats_url",
        "oidc_issuer",
        "oidc_jwks_url",
        "oidc_audience",
        "bootstrap_admin_email",
        "clickhouse_url",
        "s3_endpoint_url",
        "smtp_host",
        "whatsapp_phone_number_id",
        "telegram_bot_token",
        "whatsapp_token",
        "gemini_api_key",
        "webhook_signing_secret",
        "dev_jwt_secret",
        "smtp_password",
        "s3_secret_key",
        "clickhouse_password",
        "nats_password",
        "nats_token",
        mode="before",
    )
    @classmethod
    def _empty_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, v: str) -> str:
        """Accept plain driver URLs (postgresql://, postgres://, sqlite:///) and use the async drivers."""
        for plain, driver in (
            ("postgres://", "postgresql+asyncpg://"),
            ("postgresql://", "postgresql+asyncpg://"),
            ("sqlite://", "sqlite+aiosqlite://"),
        ):
            if v.startswith(plain):
                return driver + v[len(plain) :]
        return v

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if self.auth_mode == "oidc" and not (self.oidc_issuer and self.oidc_jwks_url):
            raise ValueError("CCTV_AUTH_MODE=oidc requires CCTV_OIDC_ISSUER and CCTV_OIDC_JWKS_URL")
        if self.clickhouse_url:
            url = self.clickhouse_url if "://" in self.clickhouse_url else f"http://{self.clickhouse_url}"
            parts = urlsplit(url)
            explicit = self.model_fields_set
            self.clickhouse_secure = parts.scheme == "https"
            self.clickhouse_host = parts.hostname or self.clickhouse_host
            self.clickhouse_port = parts.port or (8443 if self.clickhouse_secure else 8123)
            if parts.username and "clickhouse_user" not in explicit:
                self.clickhouse_user = unquote(parts.username)
            if parts.password and "clickhouse_password" not in explicit:
                self.clickhouse_password = SecretStr(unquote(parts.password))
            if parts.path.strip("/") and "clickhouse_database" not in explicit:
                self.clickhouse_database = parts.path.strip("/")
        return self

    # ------------------------------------------------------------------ derived values
    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def logging_level(self) -> str:
        return self.log_level or default_level(self.env)

    @property
    def logging_json(self) -> bool:
        return self.is_production if self.log_json is None else self.log_json

    def derive_key(self, purpose: str) -> bytes:
        """Independent 32-byte keys per purpose, derived from the master secret."""
        return hashlib.sha256(f"cctv:{purpose}:".encode() + self.secret_key.get_secret_value().encode()).digest()

    def production_problems(self) -> list[str]:
        """Settings that must never reach production."""
        problems: list[str] = []
        if not self.is_production:
            return problems
        if self.auth_mode == "dev":
            problems.append("CCTV_AUTH_MODE=dev is not allowed when CCTV_ENV=production")
        if "dev-only" in self.secret_key.get_secret_value() or len(self.secret_key.get_secret_value()) < 32:
            problems.append("CCTV_SECRET_KEY must be set to a random value of at least 32 characters")
        return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
