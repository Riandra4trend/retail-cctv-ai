"""Per-camera pipeline state: source, privacy mask, tracker, zones, lines, ring buffer, health.

The runtime drives every camera through two phases per analysed frame so that the expensive
models can be batched across cameras:

1. :meth:`CameraRuntime.track` – privacy-filter detections, (PTZ) motion compensation, ByteTrack.
2. :meth:`CameraRuntime.analyze` – with pose keypoints and role evidence computed in batch:
   floor projection and speed, object association, zone membership, line crossings, phone use,
   activity, ring buffer, health statistics, re-ID embeddings and the live/snapshot frame.
"""

from __future__ import annotations

import logging
import math
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import numpy as np
from cctv_contracts.config import CameraConfig, EdgeSettings, ZoneConfig
from cctv_contracts.enums import ActivityState, PersonRole, ZoneType
from cctv_contracts.log_throttle import ThrottledLogger

from .analytics.lines import LineCounter
from .analytics.zones import ZoneEngine
from .health.camera import CameraHealthMonitor
from .ingest.source import FrameSource
from .media.blur import head_box
from .media.privacy import PrivacyMasker
from .media.ring_buffer import RingBuffer
from .perception.activity import ActivityContext, ActivityTracker, select_primary
from .perception.activity_features import FrameObservation
from .perception.detector import split_detections
from .perception.objects import OutsideFoodTracker, PersonObjects, associate_objects
from .perception.phone import (
    PhoneEpisodeTracker,
    PhoneObservation,
    polygons_for_test,
    score_phone,
)
from .perception.reid import ColorHistogramEmbedder
from .perception.role import RoleFusion
from .perception.tracker import ByteTracker, CameraMotionCompensator, TrackOutput
from .perception.types import Box, Detection, Frame

if TYPE_CHECKING:
    from .runtime import Runtime

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

_APPEARANCE = ColorHistogramEmbedder(parts=2)  # clothing colours for the tracker's appearance gate
SPEED_EMA = 0.5
ENDED_ROLE_TTL = 60.0
VISIBLE_SECONDS = 1.5


@dataclass
class PersonState:
    track_id: str
    camera_id: UUID
    first_seen: float
    last_seen: float
    box: Box
    first_box: Box
    det_score: float = 0.0
    foot: tuple[float, float] = (0.0, 0.0)
    floor: tuple[float, float] | None = None
    speed_mps: float | None = None
    speed_hps: float = 0.0
    keypoints: np.ndarray | None = None
    role: RoleFusion = field(default_factory=RoleFusion)
    activity: ActivityTracker = field(default_factory=ActivityTracker)
    phone: PhoneEpisodeTracker = field(default_factory=PhoneEpisodeTracker)
    phone_obs: PhoneObservation = field(default_factory=PhoneObservation)
    zones: frozenset[UUID] = frozenset()
    zone_types: frozenset[ZoneType] = frozenset()
    person_id: str | None = None
    reid_embs: list[np.ndarray] = field(default_factory=list)
    next_reid_t: float = 0.0
    outside_food: OutsideFoodTracker = field(default_factory=OutsideFoodTracker)
    objects: PersonObjects = field(default_factory=PersonObjects)
    assigned_zone: UUID | None = None
    outside_assigned: bool | None = None
    in_break: bool = False
    # When this track was first labelled an employee (after an ID swap a track that started on a
    # customer becomes the employee's continuation; inheritance uses this, not first_seen).
    employee_since: float | None = None
    updated: bool = False
    _prev_t: float | None = None
    _prev_floor: tuple[float, float] | None = None
    _prev_foot: tuple[float, float] | None = None

    @property
    def assignment_key(self) -> str:
        return self.person_id or f"{self.camera_id}:{self.track_id}"

    @property
    def state(self) -> ActivityState:
        return self.activity.state


@dataclass(slots=True)
class LatestFrame:
    """Most recent analysed frame of a camera (snapshot command, live view, LAN MJPEG)."""

    ts: float
    seq: int
    image: np.ndarray  # privacy-masked
    raw: np.ndarray | None  # unmasked original (only kept when the camera has masks)
    heads: list[Box]
    overlay: list[dict]  # per track: id, box, role, state, phone, outside


class CameraRuntime:
    def __init__(self, cfg: CameraConfig, source: FrameSource, rt: Runtime) -> None:
        self.cfg = cfg
        self.source = source
        self.rt = rt
        self.masker = PrivacyMasker(cfg.privacy_masks)
        self.tracker = self._new_tracker(rt.edge_settings)
        self.cmc = CameraMotionCompensator() if cfg.ptz else None
        self.homography = np.asarray(cfg.homography, dtype=float) if cfg.homography else None
        self._h_tuple = _h_tuple(self.homography)
        self.zone_engine = ZoneEngine(
            cfg.id, [], merge_gap=rt.edge_settings.visit_merge_gap_seconds, min_visit=rt.edge_settings.min_visit_seconds
        )
        self.lines: dict[UUID, LineCounter] = {}
        self.device_polys: list[np.ndarray] = []
        self.ring = RingBuffer(rt.edge_settings.clip_pre_seconds)
        refs: Path | None = rt.data_dir / "references" if rt.data_dir else None
        self.health = CameraHealthMonitor(cfg.id, refs, cfg.analysis_fps)
        self.persons: dict[str, PersonState] = {}
        self._ended_roles: dict[str, tuple[float, PersonRole, str | None]] = {}
        self.last_seq = -1
        self.next_due = 0.0
        self.frame_times: deque[float] = deque()
        self.latest: LatestFrame | None = None
        self.frame_size: tuple[int, int] = (1280, 720)
        self.started = False
        self._dets_cache: list[Detection] = []
        self._objects_cache: list[Detection] = []

    # ------------------------------------------------------------------ lifecycle

    @staticmethod
    def _new_tracker(settings: EdgeSettings) -> ByteTracker:
        return ByteTracker("", high_thresh=settings.detection_confidence)

    def start(self) -> None:
        if not self.started:
            self.tracker.camera_key = str(self.cfg.id)[:8]
            self.source.start()
            self.started = True

    def stop(self) -> None:
        if self.started:
            self.source.stop()
            self.started = False

    @property
    def aspect(self) -> float:
        return self.frame_size[0] / max(1, self.frame_size[1])

    def effective_fps(self, scale: float) -> float:
        fps = self.cfg.analysis_fps
        return fps if fps <= 2.0 else max(2.0, fps * scale)

    def achieved_fps(self, t: float, window: float = 10.0) -> float | None:
        while self.frame_times and self.frame_times[0] < t - window:
            self.frame_times.popleft()
        if not self.frame_times:
            return 0.0 if self.started else None
        span = min(window, max(1e-6, t - self.frame_times[0]))
        if span < 2.0:
            return None  # not enough history yet
        return len(self.frame_times) / span

    def update_config(self, cfg: CameraConfig) -> None:
        """Apply non-disruptive camera changes (masks, calibration, PTZ, overlaps, fps)."""
        if cfg.privacy_masks != self.cfg.privacy_masks:
            self.masker = PrivacyMasker(cfg.privacy_masks)
        if cfg.homography != self.cfg.homography:
            self.homography = np.asarray(cfg.homography, dtype=float) if cfg.homography else None
            self._h_tuple = _h_tuple(self.homography)
            for lc in self.lines.values():
                lc.homography = self.homography
        if cfg.ptz != self.cfg.ptz:
            self.cmc = CameraMotionCompensator() if cfg.ptz else None
        self.health.analysis_fps = cfg.analysis_fps
        self.cfg = cfg

    def set_zones(self, zones: Sequence[ZoneConfig], t: float) -> list:
        """Install this camera's zones; unchanged zones keep membership state."""
        mine = [z for z in zones if z.camera_id == self.cfg.id]
        closed = self.zone_engine.set_zones(mine, t)
        new_lines: dict[UUID, LineCounter] = {}
        for z in mine:
            if not z.type.is_line:
                continue
            old = self.lines.get(z.id)
            if old is not None and old.zone.version == z.version and old.zone.points == z.points and old.zone.in_side == z.in_side:
                old.zone = z  # metadata only (name, counting group)
                new_lines[z.id] = old
            else:
                new_lines[z.id] = LineCounter(z, self.homography)
        self.lines = new_lines
        self.device_polys = polygons_for_test([z.points for z in mine if z.type is ZoneType.DEVICE])
        return closed

    # ------------------------------------------------------------------ roles

    def role_of(self, tid: str) -> tuple[PersonRole, str | None]:
        ps = self.persons.get(tid)
        if ps is not None:
            return ps.role.role, ps.person_id
        ended = self._ended_roles.get(tid)
        if ended is not None:
            return ended[1], ended[2]
        return PersonRole.UNKNOWN, None

    def remember_ended(self, ps: PersonState, t: float) -> None:
        self._ended_roles[ps.track_id] = (t, ps.role.role, ps.person_id)
        if len(self._ended_roles) > 256:
            for k, v in list(self._ended_roles.items()):
                if t - v[0] > ENDED_ROLE_TTL:
                    del self._ended_roles[k]

    # ------------------------------------------------------------------ phase 1

    def track(self, frame: Frame, dets: list[Detection], t: float) -> list[TrackOutput]:
        """Tracking; returns the tracks matched in this frame. Ended tracks are finalized."""
        settings = self.rt.edge_settings
        h, w = frame.image.shape[:2]
        self.frame_size = (w, h)
        dets = self.masker.filter_detections(dets, w, h)
        split = split_detections(dets, settings)
        self._dets_cache = split.person_dets
        self._objects_cache = split.objects
        self.tracker.high_thresh = settings.detection_confidence
        if self.cmc is not None:
            m = self.cmc.estimate(frame.image)
            if m is not None:
                self.tracker.apply_affine(m)
        person_dets = split.person_dets
        image = frame.image

        def appearance(j: int) -> np.ndarray | None:
            return _APPEARANCE.embed(image, person_dets[j].box)

        res = self.tracker.update(split.persons, t, aspect=w / max(1, h), appearance=appearance)
        for tid in res.removed:
            self.rt.end_track(self, tid, t)
        updated: list[TrackOutput] = []
        live_ids = set()
        for tr in res.tracks:
            live_ids.add(tr.track_id)
            ps = self.persons.get(tr.track_id)
            if ps is None:
                ps = self.persons[tr.track_id] = PersonState(
                    track_id=tr.track_id,
                    camera_id=self.cfg.id,
                    first_seen=tr.first_t,
                    last_seen=t,
                    box=tr.box,
                    first_box=tr.first_box,
                )
            ps.updated = tr.updated
            if tr.updated:
                ps.box = tr.box
                ps.det_score = tr.score
                ps.last_seen = t
                updated.append(tr)
        # Tracks the tracker no longer reports at all (defensive: e.g. tracker reset).
        for tid in [k for k in self.persons if k not in live_ids]:
            self.rt.end_track(self, tid, t)
        return updated

    # ------------------------------------------------------------------ phase 2

    def analyze(
        self,
        frame: Frame,
        raw: np.ndarray | None,
        t: float,
        updated: list[TrackOutput],
        keypoints: dict[str, np.ndarray | None],
        role_evidence: dict[str, float | None],
    ) -> None:
        rt = self.rt
        settings = rt.edge_settings
        aspect = self.aspect
        feet: dict[str, tuple[float, float]] = {}
        new_tracks: set[str] = set()
        for tr in updated:
            ps = self.persons[tr.track_id]
            ps.keypoints = keypoints.get(tr.track_id)
            foot = tr.foot
            feet[tr.track_id] = foot
            if ps._prev_t is None:
                new_tracks.add(tr.track_id)
            self._update_motion(ps, foot, t, aspect)
        # Zones (foot point with hysteresis) and per-track memberships.
        roles = {tid: self.role_of(tid) for tid in feet}
        self.zone_engine.update(t, feet, roles)
        memberships = self.zone_engine.all_memberships()
        zcfg = {z.id: z for z in self.zone_engine.zones}
        for tid, ps in self.persons.items():
            zs = frozenset(memberships.get(tid, ()))
            ps.zones = zs
            ps.zone_types = frozenset(zcfg[z].type for z in zs if z in zcfg)
        # Role evidence (computed in batch by the runtime for tracks that needed it).
        for tid, ev in role_evidence.items():
            ps = self.persons.get(tid)
            if ps is not None:
                ps.role.observe(ev, ps.zone_types, settings)
        # Lines.
        for tr in updated:
            first_foot = ((tr.first_box[0] + tr.first_box[2]) / 2.0, tr.first_box[3]) if tr.track_id in new_tracks else None
            for lc in self.lines.values():
                lc.update(t, tr.track_id, feet[tr.track_id], first_foot)
        # Objects, phone use, outside food, activity.
        person_boxes = {tr.track_id: (tr.box, self.persons[tr.track_id].keypoints) for tr in updated}
        assoc = associate_objects(person_boxes, self._objects_cache, aspect)
        phones = [d for d in self._objects_cache if d.cls == "phone"]
        exempt_zones = {z.id for z in self.zone_engine.zones if z.phone_exempt}
        for tr in updated:
            ps = self.persons[tr.track_id]
            ps.objects = assoc.get(tr.track_id, PersonObjects())
            exempt = bool(ps.zones & exempt_zones)
            ps.phone_obs = score_phone(tr.box, ps.keypoints, phones, aspect=aspect, device_polygons=self.device_polys, exempt=exempt)
            ps.phone.update(t, ps.phone_obs, settings.phone_gap_tolerance_seconds)
            if settings.outside_food_enabled and rt.outside_food.available and ps.role.role is PersonRole.CUSTOMER and ps.objects.items:
                sims = rt.outside_food.similarities(frame.image, ps.objects.items)
                ps.outside_food.update(sims)
            obs = FrameObservation(
                t=t,
                box=tr.box,
                keypoints=ps.keypoints,
                speed_mps=ps.speed_mps,
                speed_hps=ps.speed_hps,
                object_dist=dict(ps.objects.dist),
                zone_types=ps.zone_types,
                phone_score=ps.phone_obs.score,
                frame_aspect=aspect,
            )
            ps.activity.add(obs)
        for ps in self.persons.values():
            if not ps.updated:
                ps.phone.check_timeout(t, settings.phone_gap_tolerance_seconds)
        self._classify_activity(t, [self.persons[tr.track_id] for tr in updated])
        # Re-ID embeddings (rate limited, until the person has an id).
        if settings.reid_enabled:
            for tr in updated:
                ps = self.persons[tr.track_id]
                if t >= ps.next_reid_t:
                    ps.next_reid_t = t + 1.0
                    rt.observe_reid(self, ps, frame.image)
        # Ring buffer, latest frame, health, live.
        heads = self._head_boxes(updated, aspect)
        persons_list = [(tr.track_id, tr.box) for tr in updated]
        try:
            self.ring.append(t, frame.image, persons_list, heads)
        except ValueError as exc:
            _throttled_logger.warning("ring buffer append failed: %s", exc, key=f"ring:{self.cfg.id}", extra={"camera_id": str(self.cfg.id)})
        overlay = [
            {
                "track_id": tid,
                "box": ps.box,
                "role": ps.role.role,
                "role_confidence": ps.role.confidence,
                "state": ps.state,
                "phone": ps.phone.active,
                "zones": sorted(ps.zones, key=str),
                "outside": ps.outside_assigned,
            }
            for tid, ps in self.persons.items()
            if ps.updated
        ]
        self.latest = LatestFrame(t, frame.seq, frame.image, raw, heads, overlay)
        self.health.observe(t, frame.image, [b for _tid, b in persons_list])
        self.frame_times.append(t)

    def _update_motion(self, ps: PersonState, foot: tuple[float, float], t: float, aspect: float) -> None:
        floor = project_fast(self._h_tuple, foot) if self._h_tuple is not None else None
        if ps._prev_t is not None:
            dt = t - ps._prev_t
            if dt > 1e-3:
                h = max(ps.box[3] - ps.box[1], 1e-3)
                if ps._prev_foot is not None:
                    d_img = math.hypot((foot[0] - ps._prev_foot[0]) * aspect, foot[1] - ps._prev_foot[1]) / h
                    inst_h = min(10.0, d_img / dt)
                    ps.speed_hps = SPEED_EMA * inst_h + (1 - SPEED_EMA) * ps.speed_hps
                if floor is not None and ps._prev_floor is not None:
                    inst = min(10.0, math.hypot(floor[0] - ps._prev_floor[0], floor[1] - ps._prev_floor[1]) / dt)
                    ps.speed_mps = inst if ps.speed_mps is None else SPEED_EMA * inst + (1 - SPEED_EMA) * ps.speed_mps
                elif floor is None:
                    ps.speed_mps = None
        ps.foot = foot
        ps.floor = floor
        ps._prev_foot = foot
        ps._prev_floor = floor
        ps._prev_t = t

    def _classify_activity(self, t: float, people: list[PersonState]) -> None:
        if not people:
            return
        rt = self.rt
        settings = rt.edge_settings
        ctxs = []
        for ps in people:
            in_assigned = None
            if ps.role.role is PersonRole.EMPLOYEE and ps.assigned_zone is not None:
                in_assigned = ps.assigned_zone in ps.zones
            ctxs.append(
                ActivityContext(
                    role=ps.role.role,
                    in_assigned_zone=in_assigned,
                    outside_assigned_zone=ps.outside_assigned,
                    phone_active=ps.phone.active,
                    walking_speed_mps=settings.walking_speed_mps,
                    hand_to_mouth_recent=ps.activity.hand_to_mouth_recent,
                    p1_enabled=settings.p1_activity_states,
                )
            )
        clf = rt.activity_classifier
        if hasattr(clf, "classify_batch"):
            cand_list = clf.classify_batch([list(ps.activity.history) for ps in people], ctxs)  # type: ignore[attr-defined]
        else:
            cand_list = [clf.classify(list(ps.activity.history), c) for ps, c in zip(people, ctxs, strict=True)]
        for ps, cands, ctx in zip(people, cand_list, ctxs, strict=True):
            state, conf = select_primary(cands, ctx.role, ps.outside_assigned, settings.p1_activity_states)
            ps.activity.raw_state, ps.activity.raw_conf = state, conf
            ps.activity.smoother.update(t, state, conf, settings.activity_min_persist_seconds)

    def _head_boxes(self, updated: list[TrackOutput], aspect: float) -> list[Box]:
        """Head boxes for every person in the frame – tracked or not (over-blur)."""
        heads: list[Box] = []
        for tr in updated:
            heads.append(head_box(tr.box, self.persons[tr.track_id].keypoints, aspect))
        # Lost-but-alive tracks (occluded this frame) and raw detections without a track.
        for ps in self.persons.values():
            if not ps.updated:
                heads.append(head_box(ps.box, None, aspect))
        # Raw detections not matched to a track this frame (exact det boxes of matched tracks
        # are known, so no IoU computation is needed).
        matched = {tuple(round(v, 6) for v in tr.det_box) for tr in updated}
        for d in self._dets_cache:
            if d.score >= 0.2 and tuple(round(v, 6) for v in d.box) not in matched:
                heads.append(head_box(d.box, None, aspect))
        return heads

    def visible_persons(self, t: float) -> list[PersonState]:
        return [ps for ps in self.persons.values() if t - ps.last_seen <= VISIBLE_SECONDS]


def _h_tuple(h: np.ndarray | None) -> tuple[float, ...] | None:
    return None if h is None else tuple(float(v) for v in np.asarray(h, dtype=float).reshape(-1))


def project_fast(h: tuple[float, ...], pt: tuple[float, float]) -> tuple[float, float] | None:
    """Scalar homography projection (same convention as ``apply_homography``: ``w <= eps`` -> None)."""
    x, y = pt
    w = h[6] * x + h[7] * y + h[8]
    if w <= 1e-9:
        return None
    u = (h[0] * x + h[1] * y + h[2]) / w
    v = (h[3] * x + h[4] * y + h[5]) / w
    if not (math.isfinite(u) and math.isfinite(v)):
        return None
    return (u, v)


def zone_lookup(zones: Sequence[ZoneConfig]) -> dict[UUID, ZoneConfig]:
    return {z.id: z for z in zones}


RoleLookup = Callable[[str], tuple[PersonRole, str | None]]
