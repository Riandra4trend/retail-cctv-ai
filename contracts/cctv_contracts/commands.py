"""Request/reply commands the cloud sends to an edge box over core NATS
(subject ``cctv.cmd.<store_id>``). The edge sits behind NAT, so everything the cloud needs from
the store LAN (ONVIF discovery, probing an RTSP URL, a snapshot for the zone editor, live view)
goes through this channel on the edge's outbound NATS connection.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from .enums import PersonRole
from .messages import UTCDatetime, utcnow


class CommandType(StrEnum):
    PING = "ping"
    CONFIG_CHANGED = "config_changed"  # edge re-fetches GET /api/v1/edge/config
    LIVE_START = "live_start"  # start/renew publishing live frames for a camera
    LIVE_STOP = "live_stop"
    DISCOVER_ONVIF = "discover_onvif"  # WS-Discovery on the store LAN (CV-FR-01)
    PROBE_CAMERA = "probe_camera"  # open a stream URL and report fps / resolution
    SNAPSHOT = "snapshot"  # one JPEG for the zone editor / calibration
    LABEL_CORRECTION = "label_correction"  # manager corrected employee/customer (CV-FR-21)
    RESET_CAMERA_REFERENCE = "reset_camera_reference"  # accept the current view as reference


class CommandErrorCode(StrEnum):
    """Why a command failed (``CommandReply.code``). The cloud turns the code into user-facing text."""

    INVALID_JSON = "invalid_json"
    INVALID_PAYLOAD = "invalid_payload"
    UNSUPPORTED_COMMAND = "unsupported_command"
    UNKNOWN_CAMERA = "unknown_camera"
    CAMERA_OFFLINE = "camera_offline"
    LIVE_LIMIT = "live_limit"
    SNAPSHOT_FAILED = "snapshot_failed"
    TIMEOUT = "timeout"
    INTERNAL_ERROR = "internal_error"


class EdgeCommand(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: CommandType
    request_id: UUID = Field(default_factory=uuid4)
    issued_at: UTCDatetime = Field(default_factory=utcnow)
    payload: dict[str, Any] = Field(default_factory=dict)


class CommandReply(BaseModel):
    """A failed command (``ok=false``) carries a :class:`CommandErrorCode` value in ``code`` and a
    technical, already scrubbed ``error`` for the cloud's logs; ``error`` is never shown to users.
    ``code`` stays a plain string so a newer agent's code never fails an older cloud's parsing, and
    agents older than the field send no code at all.
    """

    model_config = ConfigDict(extra="ignore")

    request_id: UUID
    ok: bool
    code: str | None = None
    error: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class ConfigChangedPayload(BaseModel):
    version: str


class LiveStartPayload(BaseModel):
    camera_id: UUID
    max_fps: float = Field(default=5.0, ge=0.5, le=15.0)
    width: int = Field(default=960, ge=160, le=1920)
    ttl_seconds: float = Field(default=20.0, ge=5.0, le=120.0)


class LiveStopPayload(BaseModel):
    camera_id: UUID


class DiscoverPayload(BaseModel):
    timeout_seconds: float = Field(default=4.0, ge=1.0, le=30.0)
    username: str | None = None
    password: str | None = None


class DiscoveredCamera(BaseModel):
    address: str  # IP address
    xaddr: str | None = None  # ONVIF device service URL
    manufacturer: str | None = None
    model: str | None = None
    name: str | None = None
    hardware: str | None = None
    stream_urls: list[str] = Field(default_factory=list)  # RTSP URIs per media profile
    requires_auth: bool = False


class DiscoverResult(BaseModel):
    cameras: list[DiscoveredCamera] = Field(default_factory=list)


class ProbeCameraPayload(BaseModel):
    url: str = Field(min_length=6, max_length=2048)
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=60.0)


class ProbeResult(BaseModel):
    ok: bool
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    codec: str | None = None
    error: str | None = None
    snapshot_jpeg_b64: str | None = None


class SnapshotPayload(BaseModel):
    camera_id: UUID
    width: int = Field(default=1280, ge=160, le=3840)
    # Privacy masks are applied by default. Unmasked frames are only for the mask editor and
    # require the cameras.manage permission (audited by the backend).
    apply_masks: bool = True


class SnapshotResult(BaseModel):
    camera_id: UUID
    taken_at: datetime
    width: int
    height: int
    jpeg_b64: str


class LabelCorrectionPayload(BaseModel):
    camera_id: UUID
    track_id: str
    role: PersonRole


class CameraRefPayload(BaseModel):
    camera_id: UUID
