"""Shared fixtures and builders for the edge agent tests."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cctv_contracts.config import CameraConfig, EdgeSettings, ShiftConfig, StoreConfig, ZoneConfig
from cctv_contracts.rules import RuleDefinition
from cctv_contracts.schedule import get_zone

from edge_agent.settings import Settings

# 2026-10-05 is a Monday.
JKT = get_zone("Asia/Jakarta")


def utc(h: int, m: int = 0, s: float = 0.0, day: int = 5) -> float:
    return datetime(2026, 10, day, h, m, tzinfo=UTC).timestamp() + s


def jkt(h: int, m: int = 0, s: float = 0.0, day: int = 5) -> float:
    """Epoch seconds of a store-local (Asia/Jakarta) time on 2026-10-<day>."""
    return datetime(2026, 10, day, h, m, tzinfo=JKT).timestamp() + s


def rect(x1: float, y1: float, x2: float, y2: float) -> list[tuple[float, float]]:
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def make_zone(camera_id: uuid.UUID, type: str, points: list[tuple[float, float]], **kw: Any) -> ZoneConfig:
    data: dict[str, Any] = {"id": uuid.uuid4(), "version": 1, "camera_id": camera_id, "name": kw.pop("name", type), "type": type, "points": points}
    data.update(kw)
    return ZoneConfig(**data)


def make_camera(**kw: Any) -> CameraConfig:
    data: dict[str, Any] = {"id": uuid.uuid4(), "name": "cam", "stream_url": "sim://cam_bar"}
    data.update(kw)
    return CameraConfig(**data)


def make_store(**kw: Any) -> StoreConfig:
    data: dict[str, Any] = {"id": uuid.uuid4(), "org_id": uuid.uuid4(), "name": "Store", "timezone": "Asia/Jakarta"}
    data.update(kw)
    return StoreConfig(**data)


def make_shift(zone_ids: list[uuid.UUID], start: str = "07:00", end: str = "15:00", **kw: Any) -> ShiftConfig:
    data: dict[str, Any] = {"id": uuid.uuid4(), "name": "Shift", "role": "barista", "zone_ids": zone_ids, "start": start, "end": end}
    data.update(kw)
    return ShiftConfig(**data)


def make_rule(**kw: Any) -> RuleDefinition:
    data: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": "rule",
        "subject": "person",
        "metric": "phone_use",
        "operator": "==",
        "threshold": True,
        "duration_seconds": 0,
        "grace_seconds": 0,
        "cooldown_seconds": 0,
    }
    data.update(kw)
    return RuleDefinition(**data)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never inherit EDGE_* variables from the developer's shell."""
    for key in list(os.environ):
        if key.upper().startswith("EDGE_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def edge_settings() -> EdgeSettings:
    return EdgeSettings()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        models_dir=tmp_path / "models",
        detector="sim",
        pose="sim",
        role="color",
        sim_render_width=320,
        transport="http",
        _env_file=None,  # type: ignore[call-arg]
    )
