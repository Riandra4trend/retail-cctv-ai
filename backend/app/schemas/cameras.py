from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field, field_validator

from cctv_contracts.config import ALLOWED_STREAM_SCHEMES

from .common import ApiModel, ISODate

Point = tuple[float, float]
CameraStatusT = Literal["online", "degraded", "offline", "disabled", "unknown"]


def _check_url(v: str) -> str:
    v = v.strip()
    if not v.lower().startswith(ALLOWED_STREAM_SCHEMES):
        raise ValueError("stream URL must start with one of " + ", ".join(ALLOWED_STREAM_SCHEMES))
    return v


class CameraCreate(ApiModel):
    store_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    stream_url: str = Field(min_length=6, max_length=2048)
    floor_id: uuid.UUID | None = None
    enabled: bool = True
    analysis_fps: float = Field(default=5.0, ge=0.5, le=15)
    ptz: bool = False
    onvif_xaddr: str | None = Field(default=None, max_length=1024)

    @field_validator("stream_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _check_url(v)


class CameraUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    stream_url: str | None = Field(default=None, min_length=6, max_length=2048)
    floor_id: uuid.UUID | None = None
    enabled: bool | None = None
    analysis_fps: float | None = Field(default=None, ge=0.5, le=15)
    ptz: bool | None = None
    onvif_xaddr: str | None = Field(default=None, max_length=1024)
    overlaps_with: list[uuid.UUID] | None = None

    @field_validator("stream_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return _check_url(v) if v is not None else v


class CalibrationOut(ApiModel):
    floor_id: uuid.UUID
    image_points: list[Point]
    floor_points: list[Point]
    homography: list[list[float]]
    rmse_m: float
    point_errors_m: list[float]
    warnings: list[str]
    calibrated_at: ISODate | None = None
    calibrated_by: str | None = None


class CalibrationIn(ApiModel):
    floor_id: uuid.UUID
    image_points: list[Point] = Field(min_length=1, max_length=64)
    floor_points: list[Point] = Field(min_length=1, max_length=64)


class CameraOut(ApiModel):
    id: uuid.UUID
    store_id: uuid.UUID
    floor_id: uuid.UUID | None = None
    name: str
    stream_url_masked: str
    enabled: bool
    analysis_fps: float
    ptz: bool
    onvif_xaddr: str | None = None
    status: CameraStatusT
    input_fps: float | None = None
    analysis_fps_actual: float | None = None
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    last_frame_at: ISODate | None = None
    health_flags: list[Literal["blocked", "moved", "low_light", "low_fps"]]
    privacy_masks: list[list[Point]]
    calibration: CalibrationOut | None = None
    overlaps_with: list[uuid.UUID]
    created_at: ISODate
    updated_at: ISODate


class PrivacyMasksIn(ApiModel):
    masks: list[list[Point]] = Field(max_length=32)


class DiscoverIn(ApiModel):
    timeout_seconds: float | None = Field(default=None, ge=1.0, le=30.0)
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=200)


class ProbeIn(ApiModel):
    url: str = Field(min_length=6, max_length=2048)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _check_url(v)
