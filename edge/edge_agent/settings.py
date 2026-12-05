"""Process settings from the environment (prefix ``EDGE_``).

Everything that is *store specific* (cameras, zones, rules, thresholds) comes from the cloud
config document (:class:`cctv_contracts.config.EdgeConfig`). These settings only describe the
box itself: identity, credentials, model files and runtime knobs. See ``edge/README.md`` for
the full list with examples.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from cctv_contracts.logs import default_level, normalize_level
from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class UniformColor(BaseModel):
    """One uniform colour as an OpenCV HSV range (H 0-179, S/V 0-255).

    ``lower.h > upper.h`` wraps around the hue circle (useful for red uniforms).
    """

    name: str = "uniform"
    lower: tuple[int, int, int]
    upper: tuple[int, int, int]

    @field_validator("lower", "upper")
    @classmethod
    def _range(cls, v: tuple[int, int, int]) -> tuple[int, int, int]:
        h, s, val = v
        if not (0 <= h <= 179 and 0 <= s <= 255 and 0 <= val <= 255):
            raise ValueError("HSV values must be H 0-179, S 0-255, V 0-255")
        return v


# Demo uniform: dark green shirt (#1f5f3f, HSV ~ (75, 172, 95)) with an apron.
DEFAULT_UNIFORM_COLORS: list[UniformColor] = [
    UniformColor(name="dark green", lower=(62, 90, 35), upper=(90, 255, 170)),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EDGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # Deployment environment (the container images set production): it picks the default log level.
    env: Literal["development", "test", "staging", "production"] = "development"

    # Identity & cloud
    device_id: str = Field(default="edge-dev", min_length=1, max_length=128)
    token: SecretStr | None = None  # edge device token (Bearer) for /api/v1/edge/*
    backend_url: str = "http://localhost:8000"
    nats_url: str | None = None  # e.g. nats://nats:4222 (commands, live view, JetStream ingest)
    nats_user: str | None = None
    nats_password: SecretStr | None = None
    nats_token: SecretStr | None = None
    nats_creds: str | None = None  # path to a .creds file (JWT + nkey)
    transport: Literal["nats", "http"] = "nats"

    # Local state
    data_dir: Path = Path("data")
    models_dir: Path = Path("models")
    # Optional local config document (JSON EdgeConfig) used when no backend token is set.
    config_file: Path | None = None
    # Build the demo store config locally (``kemang`` / ``senopati``) when there is no backend.
    demo_store: str | None = None

    # Perception backends
    detector: Literal["sim", "onnx", "rfdetr"] = "sim"
    detector_model: str | None = None
    detector_size: int = Field(default=560, ge=128, le=2048)
    pose: Literal["sim", "onnx", "mediapipe", "none"] = "sim"
    pose_model: str | None = None
    role: Literal["siglip", "onnx", "color", "none"] = "color"
    role_model: str | None = None
    role_head: str | None = None
    uniform_colors: list[UniformColor] = Field(default_factory=lambda: list(DEFAULT_UNIFORM_COLORS))
    activity_model: str | None = None
    reid_model: str | None = None
    face_model: str | None = None
    rule_evaluator: Literal["native", "zen"] = "native"

    # Local HTTP (health, metrics, LAN MJPEG)
    http_port: int = Field(default=8090, ge=0, le=65535)
    local_token: SecretStr | None = None  # protects /live/<camera>; MJPEG disabled when unset
    # EDGE_LOG_LEVEL or LOG_LEVEL (stdlib or pino names); unset: info in production, debug elsewhere.
    log_level: str | None = Field(default=None, validation_alias=AliasChoices("EDGE_LOG_LEVEL", "LOG_LEVEL"))

    # Loops
    config_poll_seconds: float = Field(default=30.0, ge=1.0, le=3600.0)
    pipeline_max_fps: float | None = Field(default=None, gt=0.0, le=60.0)
    live_max_cameras: int = Field(default=8, ge=1, le=64)

    # Simulator (sim:// sources and ``simulate``)
    sim_speed: float = Field(default=1.0, ge=0.0, le=10_000.0)
    sim_seed: int = 42
    sim_traffic: float = Field(default=1.0, ge=0.0, le=20.0)
    sim_anomaly_rate: float = Field(default=1.0, ge=0.0, le=50.0)
    sim_render_width: int = Field(default=1280, ge=160, le=3840)

    @field_validator("log_level")
    @classmethod
    def _level(cls, v: str | None) -> str | None:
        return normalize_level(v)

    @field_validator("backend_url")
    @classmethod
    def _backend(cls, v: str) -> str:
        return v.rstrip("/")

    @model_validator(mode="after")
    def _transport(self) -> Settings:
        if self.transport == "nats" and not self.nats_url:
            # Without a NATS server the only possible uplink is HTTPS.
            self.transport = "http"
        return self

    # ------------------------------------------------------------------ helpers

    @property
    def logging_level(self) -> str:
        return self.log_level or default_level(self.env)

    def secret(self, name: str) -> str | None:
        value = getattr(self, name)
        if isinstance(value, SecretStr):
            return value.get_secret_value() or None
        return value

    def secrets(self) -> list[str]:
        """All secret values (registered with the log scrubber)."""
        out: list[str] = []
        for name in ("token", "nats_password", "nats_token", "local_token"):
            v = self.secret(name)
            if v:
                out.append(v)
        return out

    def model_path(self, explicit: str | None, default_name: str) -> Path:
        """Resolve a model file: explicit setting, otherwise ``<models_dir>/<default_name>``."""
        if explicit:
            return Path(explicit)
        return self.models_dir / default_name

    @property
    def has_backend(self) -> bool:
        return bool(self.secret("token")) and bool(self.backend_url)


def load_settings(**overrides: object) -> Settings:
    """Read settings from the environment; keyword overrides win (used by tests and the CLI)."""
    return Settings(**overrides)  # type: ignore[arg-type]
