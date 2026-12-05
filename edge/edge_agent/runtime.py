"""Edge runtime: the main loop that ties the pipeline together (architecture 3.1).

Per tick (at the fastest camera's analysis fps; each camera is sampled at its own
``analysis_fps``, stale frames are skipped):

    privacy mask -> batched detection (all due cameras) -> per-camera tracking -> batched pose
    -> rate-limited role evidence -> phone scoring -> activity -> zones / lines -> ring buffer

then store-level aggregation: crossing de-duplication and counting, and once per second the
1 Hz block – visible-people de-duplication on the floor, occupancy, queues, density, bottlenecks,
employee assignment and coverage, heatmaps, tables, activity segments, metric sampling and the
**rules engine** (events + media). Live state goes out every 5 s (ephemeral), health every 30 s
and immediately when a camera changes status; rollups, heatmaps, visits, segments, crossings and
table sessions are flushed in batches.

The pipeline is synchronous and deterministic: :meth:`Runtime.tick` can be stepped with a
:class:`~edge_agent.clock.ManualClock` in tests and in ``simulate``. :meth:`Runtime.run` drives it
from asyncio, executing ticks in a single worker thread so the event loop stays responsive for
the uplink, commands and the local HTTP server. Commands that touch pipeline state are queued
with :meth:`Runtime.submit` and executed at the start of the next tick.

Load shedding: when ticks overrun their budget for more than 10 s the analysis fps of all
cameras is lowered proportionally (never below 2 fps) and recovers when there is headroom; the
achieved fps is reported per camera.
"""

from __future__ import annotations

import asyncio
import logging
import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import time as dtime
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from cctv_contracts.config import CameraConfig, EdgeConfig, EdgeSettings, ZoneConfig
from cctv_contracts.enums import (
    ActivityState,
    CameraHealthFlag,
    CameraStatus,
    Direction,
    OccupancyMode,
    PersonRole,
    ZoneType,
)
from cctv_contracts.log_throttle import ThrottledLogger
from cctv_contracts.messages import (
    ActivitySegment,
    CameraHealth,
    CrossingsMessage,
    DeviceHealth,
    HealthMessage,
    HeatmapMessage,
    LineCrossing,
    LiveFrameMeta,
    LiveStateMessage,
    LiveTrack,
    LiveZoneState,
    MetricName,
    MetricsMessage,
    PositionsMessage,
    SegmentsMessage,
    TableSession,
    TablesMessage,
    TwinPosition,
    VisitsMessage,
    ZoneVisit,
)
from cctv_contracts.schedule import DEFAULT_TIMEZONE, to_local, windows_active

from . import __version__
from .analytics.assignment import (
    WORK_ZONE_TYPES,
    AssignmentManager,
    ShiftIndex,
    coverage_pct,
)
from .analytics.density import (
    BottleneckDetector,
    FloorSample,
    zone_area_m2,
    zone_floor_polygon,
)
from .analytics.heatmap import HeatmapAccumulator
from .analytics.lines import CrossingDeduplicator, CrossingEvent
from .analytics.occupancy import (
    OccupancyTracker,
    PersonCluster,
    VisiblePerson,
    ZoneCount,
    capacity_pct,
    merge_visible,
)
from .analytics.queue import QueueEstimator
from .analytics.rollup import RollupAggregator
from .analytics.segments import SegmentBuilder, SegmentRecord
from .analytics.tables import TableSessionRecord, TableTracker
from .analytics.zones import VisitRecord
from .camera_runtime import CameraRuntime, PersonState
from .clock import Clock, to_datetime
from .events.manager import EventManager
from .health.system import SystemMonitor
from .ingest.source import FrameSource, OpenCVSource, SimSource
from .live.relay import LiveRelay
from .media.blur import create_face_detector
from .perception.activity import create_activity_classifier
from .perception.detector import Detector, TimedDetector, create_detector
from .perception.objects import OutsideFoodDetector, PackagingCatalog
from .perception.pose import PoseEstimator, create_pose
from .perception.reid import MIN_EMBEDDINGS, ReIDGallery, create_embedder
from .perception.role import RoleBackend, create_role_backend
from .perception.types import Frame
from .rules.engine import (
    CameraSubject,
    RuleInputs,
    RulesEngine,
    StoreSubject,
    TrackSubject,
    ZoneSubject,
    dedupe_track_subjects,
)
from .rules.evaluators import create_evaluator
from .settings import Settings
from .sink import MessageSink

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

LIVE_STATE_SECONDS = 5.0
HEALTH_SECONDS = 30.0
BATCH_FLUSH_SECONDS = 15.0
MAX_BATCH = 5000
OVERRUN_SHED_SECONDS = 10.0
MIN_SHED_FPS = 2.0
ZONE_MEMBER_FRESH = 2.0
STAFF_OCCLUSION_HOLD = 180.0  # an employee hidden behind people in a work zone still counts


@dataclass
class TickStats:
    t: float
    frames: int = 0
    detections: int = 0
    duration: float = 0.0
    second_tick: bool = False


@dataclass
class _ZoneSnapshot:
    zone: ZoneConfig
    count: ZoneCount
    occupancy_pct: float | None = None
    density: float | None = None
    queue_length: int | None = None
    queue_wait: float | None = None
    queue_throughput: float | None = None
    bottleneck: bool | None = None
    required: int = 0
    coverage: float | None = None
    camera_online: bool = True
    staff: int = 0  # employees counted for coverage/rules (includes the occlusion hold)


@dataclass
class _StoreSnapshot:
    t: float = 0.0
    clusters: list[PersonCluster] = field(default_factory=list)
    zones: dict[UUID, _ZoneSnapshot] = field(default_factory=dict)
    employees: int = 0
    customers: int = 0
    coverage: float | None = None
    tables_occupied: int | None = None
    best_camera: UUID | None = None


class Runtime:
    def __init__(
        self,
        settings: Settings,
        clock: Clock,
        sink: MessageSink,
        *,
        detector: Detector | None = None,
        pose: PoseEstimator | None = None,
        role_backend: RoleBackend | None = None,
        source_factory: Callable[[CameraConfig], FrameSource] | None = None,
        inline_media: bool = False,
        outbox_stats: Callable[[], tuple[int, float, int]] | None = None,
        config_error: Callable[[], str | None] | None = None,
        system_monitor: bool = True,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.sink = sink
        self.data_dir = Path(settings.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.detector = TimedDetector(detector or create_detector(settings))
        self.pose = pose or create_pose(settings)
        self.role_backend = role_backend or create_role_backend(settings)
        self.activity_classifier = create_activity_classifier(settings)
        self.embedder = create_embedder(settings)
        self.face_detector = create_face_detector(settings)
        self.evaluator = create_evaluator(settings.rule_evaluator)
        self.engine = RulesEngine(self.evaluator)
        self._source_factory = source_factory
        self.outbox_stats = outbox_stats
        self.config_error_fn = config_error
        self.system = SystemMonitor(self.data_dir) if system_monitor else None
        self.config: EdgeConfig | None = None
        self.cameras: dict[UUID, CameraRuntime] = {}
        self.sim_world: Any = None
        self.shifts = ShiftIndex([])
        self.zones: dict[UUID, ZoneConfig] = {}
        self.occupancy = OccupancyTracker(DEFAULT_TIMEZONE, dtime(4, 0), OccupancyMode.HYBRID, None)
        self.queues: dict[UUID, QueueEstimator] = {}
        self.tables: dict[UUID, TableTracker] = {}
        self.heatmap = HeatmapAccumulator(900, 0.5, (64, 36))
        self.bottleneck = BottleneckDetector()
        self.assignment = AssignmentManager()
        self.segments = SegmentBuilder()
        self.rollup = RollupAggregator(60)
        self.dedup = CrossingDeduplicator()
        self.gallery = ReIDGallery(DEFAULT_TIMEZONE)
        self.outside_food = OutsideFoodDetector(None)
        self.live = LiveRelay("00000000-0000-0000-0000-000000000000", None, max_cameras=settings.live_max_cameras)
        self.events = EventManager(
            store_id=UUID(int=0),
            device_id=settings.device_id,
            sink=sink,
            data_dir=self.data_dir,
            ring_lookup=self._ring_of,
            fps_lookup=self._fps_of,
            settings=lambda: self.edge_settings,
            face_detector=self.face_detector,
            inline_media=inline_media,
        )
        self.snapshot = _StoreSnapshot()
        self._visits: list[ZoneVisit] = []
        self._segments: list[ActivitySegment] = []
        self._crossings: list[LineCrossing] = []
        self._tables: list[TableSession] = []
        self._control: queue.Queue[tuple[Callable[[], Any], Future[Any]]] = queue.Queue()
        self._started_wall = time.monotonic()
        self._last_second: int | None = None
        self._next_live_state = 0.0
        self._next_health = 0.0
        self._next_batch_flush = 0.0
        self._next_positions = 0.0
        self._camera_status: dict[UUID, CameraStatus] = {}
        self._camera_health: dict[UUID, CameraHealth] = {}
        self._frame_log: deque[tuple[float, int]] = deque()
        self._overrun_since: float | None = None
        self._headroom_since: float | None = None
        self.fps_scale = 1.0
        self._last_tick_t: float | None = None
        self._lock = threading.RLock()
        self._closed = False
        self.ticks = 0
        self.errors = 0
        self.last_tick_wall: float | None = None
        self._catalog_url: str | None = None
        self._running = False
        self._staff_memory: dict[UUID, tuple[float, int]] = {}

    # ------------------------------------------------------------------ helpers

    @property
    def edge_settings(self) -> EdgeSettings:
        return self.config.settings if self.config is not None else EdgeSettings()

    @property
    def store_id(self) -> UUID:
        return self.config.store.id if self.config is not None else UUID(int=0)

    def _ring_of(self, camera_id: UUID) -> Any:
        cam = self.cameras.get(camera_id)
        return cam.ring if cam else None

    def _fps_of(self, camera_id: UUID) -> float:
        cam = self.cameras.get(camera_id)
        return cam.effective_fps(self.fps_scale) if cam else 5.0

    def _envelope(self) -> dict[str, Any]:
        return {"store_id": self.store_id, "device_id": self.settings.device_id}

    def submit(self, fn: Callable[[], Any]) -> Future[Any]:
        """Run ``fn`` in the pipeline thread at the start of the next tick.

        When the asyncio driver is not running (tests, ``simulate``) the call is executed
        immediately in the caller's thread, which is then the pipeline thread.
        """
        fut: Future[Any] = Future()
        if not self._running:
            try:
                fut.set_result(fn())
            except Exception as exc:
                fut.set_exception(exc)
            return fut
        self._control.put((fn, fut))
        return fut

    def process_control(self) -> None:
        while True:
            try:
                fn, fut = self._control.get_nowait()
            except queue.Empty:
                return
            if fut.set_running_or_notify_cancel():
                try:
                    fut.set_result(fn())
                except Exception as exc:
                    fut.set_exception(exc)

    def tick_interval(self) -> float:
        fps = [c.effective_fps(self.fps_scale) for c in self.cameras.values() if c.cfg.enabled]
        rate = max(fps) if fps else 1.0
        if self.settings.pipeline_max_fps:
            rate = min(rate, self.settings.pipeline_max_fps)
        return 1.0 / max(rate, 0.5)

    # ------------------------------------------------------------------ sources

    def _make_source(self, cfg: CameraConfig) -> FrameSource:
        if self._source_factory is not None:
            return self._source_factory(cfg)
        if cfg.stream_url.lower().startswith("sim://"):
            if self.sim_world is None:
                from .sim.world import SimWorld

                self.sim_world = SimWorld(
                    self.clock.time(),
                    seed=self.settings.sim_seed,
                    traffic=self.settings.sim_traffic,
                    anomaly_rate=self.settings.sim_anomaly_rate,
                )
            return SimSource(cfg.id, cfg.stream_url, world=self.sim_world, clock=self.clock, width=self.settings.sim_render_width)
        return OpenCVSource(cfg.id, cfg.stream_url, clock=self.clock)

    # ------------------------------------------------------------------ configuration

    def apply_config(self, cfg: EdgeConfig) -> None:
        """Install or hot-reload a configuration (must run in the pipeline thread)."""
        with self._lock:
            t = self.clock.time()
            old = self.config
            first = old is None
            self.config = cfg
            s = cfg.settings
            store = cfg.store
            self.occupancy.configure(store.timezone, store.day_reset_time, store.occupancy_mode, store.capacity)
            self.gallery.tz = store.timezone
            self.gallery.day_reset = store.day_reset_time
            self.live.store_id = str(store.id)
            self.events.store_id = store.id
            self._flush_heatmap(self.heatmap.configure(s.heatmap_bucket_seconds, s.heatmap_cell_m, tuple(s.heatmap_image_grid), t))
            self._emit_rollups(self.rollup.configure(s.metrics_bucket_seconds, t))
            # Cameras
            new_cams = {c.id: c for c in cfg.cameras}
            for cid in list(self.cameras):
                if cid not in new_cams:
                    self._remove_camera(cid, t)
            for cid, ccfg in new_cams.items():
                cam = self.cameras.get(cid)
                if cam is None:
                    self._add_camera(ccfg)
                elif cam.cfg.stream_url != ccfg.stream_url or cam.cfg.enabled != ccfg.enabled:
                    self._remove_camera(cid, t)
                    self._add_camera(ccfg)
                else:
                    cam.update_config(ccfg)
                self.cameras[cid].ring.resize(s.clip_pre_seconds)
                self.cameras[cid].zone_engine.set_params(s.visit_merge_gap_seconds, s.min_visit_seconds)
            # Zones (unchanged id+version keep their state)
            self.zones = {z.id: z for z in cfg.zones}
            for cam in self.cameras.values():
                for v in cam.set_zones(cfg.zones, t):
                    self._add_visit(v)
            self._rebuild_zone_analytics(cfg, t)
            # Shifts
            self.shifts = ShiftIndex(cfg.shifts)
            local = to_local(to_datetime(t), store.timezone)
            self.assignment.drop_inactive(self._active_work_zones(local))
            # Rules
            for ev in self.engine.update_rules(cfg.rules, t):
                self.events.handle(ev, t)
            # Packaging catalogue (P2)
            if cfg.packaging_catalog_url != self._catalog_url:
                self._catalog_url = cfg.packaging_catalog_url
                self._load_catalog_async(cfg.packaging_catalog_url)
            if first:
                log.info("configuration installed", extra={"config_version": cfg.version, "cameras": len(cfg.cameras), "zones": len(cfg.zones), "rules": len(cfg.rules)})
            else:
                log.info("configuration reloaded", extra={"config_version": cfg.version})
            self._next_health = 0.0  # report the new config version promptly

    def _add_camera(self, ccfg: CameraConfig) -> None:
        cam = CameraRuntime(ccfg, self._make_source(ccfg), self)
        self.cameras[ccfg.id] = cam
        cam.set_zones(list(self.zones.values()), self.clock.time())
        if ccfg.enabled:
            cam.start()

    def _remove_camera(self, cid: UUID, t: float) -> None:
        cam = self.cameras.pop(cid, None)
        if cam is None:
            return
        for tid in list(cam.persons):
            self.end_track(cam, tid, t)
        for v in cam.zone_engine.close_all(t):
            self._add_visit(v)
        for lc in cam.lines.values():
            for ev in lc.flush_all(t, cam.role_of):
                self._count_crossing(ev, t)
        cam.stop()
        self._camera_status.pop(cid, None)

    def _rebuild_zone_analytics(self, cfg: EdgeConfig, t: float) -> None:
        queue_ids = {z.id for z in cfg.zones if z.type is ZoneType.QUEUE}
        for zid in list(self.queues):
            if zid not in queue_ids:
                del self.queues[zid]
        for zid in queue_ids:
            self.queues.setdefault(zid, QueueEstimator())
        table_zones = {z.id: z for z in cfg.zones if z.is_table}
        for zid, tr in list(self.tables.items()):
            z = table_zones.get(zid)
            if z is None or z.version != tr.zone_version:
                rec = tr.close(t)
                if rec:
                    self._add_table(rec)
                del self.tables[zid]
        for zid, z in table_zones.items():
            if zid not in self.tables:
                self.tables[zid] = TableTracker(z.id, z.version, z.camera_id)
        keep = set()
        for z in cfg.zones:
            if z.type.is_line:
                for m in (MetricName.ENTRIES, MetricName.EXITS, MetricName.EMPLOYEE_ENTRIES, MetricName.EMPLOYEE_EXITS):
                    self.rollup.register_counter(m, z.camera_id, z.id, z.version)
                    keep.add((m, z.camera_id, z.id, z.version))
        for m in (MetricName.ENTRIES, MetricName.EXITS, MetricName.EMPLOYEE_ENTRIES, MetricName.EMPLOYEE_EXITS):
            self.rollup.register_counter(m)
            keep.add((m, None, None, None))
        self.rollup.unregister_counters(keep)

    def _load_catalog_async(self, url: str | None) -> None:
        if not url:
            self.outside_food = OutsideFoodDetector(None)
            return

        def worker() -> None:
            import httpx

            path = self.data_dir / "packaging_catalog.npz"
            try:
                full = url if url.startswith(("http://", "https://")) else f"{self.settings.backend_url}{url}"
                headers = {"Authorization": f"Bearer {self.settings.secret('token')}"} if self.settings.secret("token") else {}
                with httpx.Client(timeout=30.0) as client:
                    resp = client.get(full, headers=headers)
                    resp.raise_for_status()
                    path.write_bytes(resp.content)
            except Exception as exc:
                log.warning("packaging catalog download failed (%s); using the cached copy if any", exc)
            try:
                if path.exists():
                    catalog = PackagingCatalog.load(path)
                    embed_fn = getattr(self.role_backend, "embed_boxes", None)
                    self.submit(lambda: setattr(self, "outside_food", OutsideFoodDetector(catalog, embed_fn)))
                    log.info("packaging catalog loaded", extra={"items": int(catalog.embeddings.shape[0])})
            except Exception as exc:
                log.warning("packaging catalog unusable: %s", exc)

        threading.Thread(target=worker, name="catalog", daemon=True).start()

    # ------------------------------------------------------------------ track lifecycle

    def end_track(self, cam: CameraRuntime, tid: str, t: float) -> None:
        ps = cam.persons.pop(tid, None)
        cam.zone_engine.track_lost(tid, t)
        for lc in cam.lines.values():
            lc.track_ended(tid, t)
        if ps is None:
            return
        cam.remember_ended(ps, t)
        rec = self.segments.close_track(tid, t)
        if rec:
            self._add_segment(rec)
        ps.phone.end()
        if self.edge_settings.reid_enabled:
            self.gallery.track_ended(tid, t)
        if not ps.person_id:
            if ps.role.role is PersonRole.EMPLOYEE:
                self.assignment.park(ps.assignment_key, str(cam.cfg.id), ps.foot, ps.floor, ps.last_seen)
            else:
                self.assignment.remove(ps.assignment_key)

    def observe_reid(self, cam: CameraRuntime, ps: PersonState, image: np.ndarray) -> None:
        emb = self.embedder.embed(image, ps.box)
        if emb is None:
            return
        s = self.edge_settings
        if ps.person_id is None:
            ps.reid_embs.append(emb)
            if len(ps.reid_embs) >= MIN_EMBEDDINGS:
                mean = np.mean(np.stack(ps.reid_embs), axis=0)
                old_key = ps.assignment_key
                ps.person_id = self.gallery.assign(
                    ps.track_id, str(cam.cfg.id), mean, ps.last_seen, similarity=s.reid_similarity, window_seconds=s.reid_window_seconds
                )
                ps.reid_embs.clear()
                self.assignment.rekey(old_key, ps.assignment_key)
        else:
            self.gallery.update(ps.track_id, emb, ps.last_seen)

    # ------------------------------------------------------------------ tick

    def tick(self, now: float | None = None) -> TickStats:
        t = self.clock.time() if now is None else float(now)
        wall0 = time.perf_counter()
        stats = TickStats(t=t)
        self.process_control()
        if self.config is None or self._closed:
            return stats
        if self._last_tick_t is not None and t < self._last_tick_t:
            log.warning("clock went backwards by %.1f s", self._last_tick_t - t)
        self._last_tick_t = t
        try:
            self._process_frames(t, stats)
            self._collect_crossings(t)
            sec = int(math.floor(t))
            if sec != self._last_second:
                self._last_second = sec
                stats.second_tick = True
                self._second_tick(t)
            self._periodic(t)
        except Exception:
            self.errors += 1
            _throttled_logger.exception("pipeline tick failed")
        stats.duration = time.perf_counter() - wall0
        self._load_shedding(t, stats.duration)
        self.ticks += 1
        self.last_tick_wall = time.monotonic()
        return stats

    def _process_frames(self, t: float, stats: TickStats) -> None:
        due: list[tuple[CameraRuntime, Frame, np.ndarray | None]] = []
        for cam in self.cameras.values():
            if not cam.cfg.enabled or not cam.started:
                continue
            interval = 1.0 / cam.effective_fps(self.fps_scale)
            if t + 1e-6 < cam.next_due:
                continue
            cam.next_due = cam.next_due + interval if cam.next_due + interval > t else t + interval
            try:
                f = cam.source.latest()
            except Exception as exc:
                _throttled_logger.warning("source read failed: %s", exc, key=f"source:{cam.cfg.id}", extra={"camera_id": str(cam.cfg.id)})
                continue
            if f is None or f.seq == cam.last_seq:
                continue
            cam.last_seq = f.seq
            raw = None
            if cam.masker.enabled:
                raw = f.image
                masked = cam.masker.apply(f.image.copy())
            else:
                masked = f.image
            due.append((cam, Frame(cam.cfg.id, f.seq, f.ts, masked, f.meta), raw))
        if not due:
            return
        try:
            dets_all = self.detector.detect([fr for _c, fr, _r in due])
        except Exception:
            self.errors += 1
            _throttled_logger.exception("detector failed; skipping this tick's frames")
            return
        stats.frames = len(due)
        self._frame_log.append((t, len(due)))
        tracked: list[tuple[CameraRuntime, Frame, np.ndarray | None, list[Any]]] = []
        for (cam, fr, raw), dets in zip(due, dets_all, strict=True):
            stats.detections += len(dets)
            updated = cam.track(fr, dets, fr.ts)
            tracked.append((cam, fr, raw, updated))
        # Batched pose across cameras.
        requests = [(fr, [tr.box for tr in updated]) for _cam, fr, _raw, updated in tracked]
        try:
            kps_all = self.pose.estimate(requests)
        except Exception:
            _throttled_logger.exception("pose estimation failed")
            kps_all = [[None] * len(r[1]) for r in requests]
        # Rate-limited role evidence, batched.
        role_req: list[tuple[Frame, list[Any]]] = []
        role_ids: list[list[str]] = []
        for cam, fr, _raw, updated in tracked:
            ids = []
            boxes = []
            for tr in updated:
                ps = cam.persons[tr.track_id]
                # Crops shared with another person mix two people's clothes: skip them.
                if ps.role.needs_evidence() and not _overlapped(tr.box, [o.box for o in updated if o is not tr]):
                    ids.append(tr.track_id)
                    boxes.append(tr.box)
            role_req.append((fr, boxes))
            role_ids.append(ids)
        try:
            ev_all = self.role_backend.evidence(role_req) if any(role_ids) else [[] for _ in role_req]
        except Exception:
            _throttled_logger.exception("role classifier failed")
            ev_all = [[None] * len(b) for _f, b in role_req]
        for (cam, fr, raw, updated), kps, ids, evs in zip(tracked, kps_all, role_ids, ev_all, strict=True):
            keypoints = {tr.track_id: k for tr, k in zip(updated, kps, strict=True)}
            evidence = dict(zip(ids, evs, strict=True))
            cam.analyze(fr, raw, fr.ts, updated, keypoints, evidence)
            self._publish_live(cam, t)

    # ------------------------------------------------------------------ crossings

    def _collect_crossings(self, t: float) -> None:
        s = self.edge_settings
        overlaps = {c.id: set(c.overlaps_with) for c in (self.config.cameras if self.config else [])}
        for cam in self.cameras.values():
            for lc in cam.lines.values():
                for ev in lc.collect(t, cam.role_of):
                    ev = self.dedup.process(ev, window_seconds=s.crossing_dedup_window_seconds, distance_m=s.crossing_dedup_distance_m, overlaps=overlaps)
                    self._count_crossing(ev, t)

    def _count_crossing(self, ev: CrossingEvent, t: float) -> None:
        self._crossings.append(
            LineCrossing(
                line_id=ev.line_id,
                zone_version=ev.zone_version,
                camera_id=ev.camera_id,
                counting_group=ev.counting_group,
                direction=ev.direction,
                ts=to_datetime(ev.ts),
                track_id=ev.track_id,
                person_id=ev.person_id,
                role=ev.role,
                duplicate_of=ev.duplicate_of,
            )
        )
        if ev.duplicate_of:
            return
        self.occupancy.on_crossing(ev.ts, ev.direction, ev.role)
        employee = ev.role is PersonRole.EMPLOYEE
        if ev.direction is Direction.IN:
            metric = MetricName.EMPLOYEE_ENTRIES if employee else MetricName.ENTRIES
        else:
            metric = MetricName.EMPLOYEE_EXITS if employee else MetricName.EXITS
        self.rollup.count(ev.ts, metric, ev.camera_id, ev.line_id, ev.zone_version, now=t)
        self.rollup.count(ev.ts, metric, now=t)

    # ------------------------------------------------------------------ 1 Hz

    def _active_work_zones(self, local: Any) -> set[UUID]:
        work = {zid for zid, z in self.zones.items() if z.type in WORK_ZONE_TYPES}
        return self.shifts.active_zone_ids(local) & work

    def _camera_online(self, cam: CameraRuntime) -> bool:
        st = self._camera_status.get(cam.cfg.id)
        return cam.started and cam.cfg.enabled and st not in (CameraStatus.OFFLINE, CameraStatus.DISABLED)

    def _second_tick(self, t: float) -> None:
        cfg = self.config
        assert cfg is not None
        s = cfg.settings
        store = cfg.store
        local = to_local(to_datetime(t), store.timezone)
        if s.reid_enabled and self.gallery.maybe_purge(t):
            log.info("re-ID gallery purged (new day)")
        is_open = not store.opening_hours or windows_active(store.opening_hours, local)
        floor_dims = {f.id: (f.width_m, f.height_m) for f in store.floors}
        snap = _StoreSnapshot(t=t)

        # Visible people (unique across cameras).
        vis: list[VisiblePerson] = []
        per_camera_people: dict[UUID, int] = {}
        for cam in self.cameras.values():
            area_zone_ids = {z.id for z in cam.zone_engine.zones if z.type is not ZoneType.DEVICE}
            people = cam.visible_persons(t)
            per_camera_people[cam.cfg.id] = len(people)
            for ps in people:
                vis.append(
                    VisiblePerson(
                        camera_id=cam.cfg.id,
                        track_id=ps.track_id,
                        role=ps.role.role,
                        floor_id=cam.cfg.floor_id,
                        floor=ps.floor if cam.homography is not None else None,
                        in_zone=bool(ps.zones & area_zone_ids),
                        person_id=ps.person_id,
                        speed=ps.speed_mps,
                    )
                )
        snap.clusters = merge_visible(vis, floor_dims)
        snap.employees = sum(1 for c in snap.clusters if c.role is PersonRole.EMPLOYEE)
        snap.customers = len(snap.clusters) - snap.employees
        snap.best_camera = max(per_camera_people, key=lambda k: per_camera_people[k]) if per_camera_people else None
        self.occupancy.update(t, len(snap.clusters), is_open, snap.employees)

        # Visits finished this second (queue exits feed the throughput estimate).
        for cam in self.cameras.values():
            for v in cam.zone_engine.drain(t):
                self._add_visit(v)

        # Employee assignment.
        active = self._active_work_zones(local)
        employees: dict[str, set[UUID]] = {}
        emp_states: list[PersonState] = []
        for cam in self.cameras.values():
            for ps in cam.persons.values():
                if ps.role.role is PersonRole.EMPLOYEE:
                    if ps.employee_since is None:
                        ps.employee_since = t
                    if self.assignment.assigned_zone(ps.assignment_key) is None:
                        self.assignment.inherit(
                            ps.assignment_key, str(cam.cfg.id), ps.foot, ps.floor, t, born=max(ps.first_seen, ps.employee_since)
                        )
                    work = {z for z in ps.zones if z in self.zones and self.zones[z].type in WORK_ZONE_TYPES}
                    if t - ps.last_seen <= ZONE_MEMBER_FRESH:
                        employees.setdefault(ps.assignment_key, set()).update(work)
                    emp_states.append(ps)
        self.assignment.update(t, 1.0, employees, active, assign_seconds=s.employee_assignment_seconds, reassign_seconds=s.employee_reassignment_seconds)
        for ps in emp_states:
            z = self.assignment.assigned_zone(ps.assignment_key)
            ps.assigned_zone = z
            ps.in_break = bool(z and self.shifts.zone_in_break(z, local))
            ps.outside_assigned = self.assignment.outside(ps.assignment_key, ps.zones, ps.in_break)
        for cam in self.cameras.values():
            for ps in cam.persons.values():
                if ps.role.role is not PersonRole.EMPLOYEE:
                    ps.assigned_zone = None
                    ps.outside_assigned = None
                    ps.in_break = False

        # Zones: counts, density, queues, coverage, tables.
        if s.bottleneck_detection:
            samples = [FloorSample(c.floor_id, c.x, c.y, c.speed) for c in snap.clusters if c.has_floor and c.floor_id is not None]
            self.bottleneck.update(t, samples, density_threshold=s.bottleneck_density, speed_threshold=s.bottleneck_speed_mps, persist_seconds=s.bottleneck_seconds)
        else:
            self.bottleneck.reset()
        req_total = 0
        staff_total = 0
        tables_occupied = 0
        for cam in self.cameras.values():
            online = self._camera_online(cam)
            for z in cam.zone_engine.zones:
                members = cam.zone_engine.members(z.id)
                zc = ZoneCount()
                for tid in members:
                    ps = cam.persons.get(tid)
                    if ps is not None and t - ps.last_seen <= ZONE_MEMBER_FRESH:
                        zc.add(ps.role.role)
                zs = _ZoneSnapshot(zone=z, count=zc, camera_online=online)
                zs.occupancy_pct = capacity_pct(zc.total, z.capacity)
                area = zone_area_m2(z, cam.homography)
                zs.density = (zc.total / area) if area else None
                if z.type is ZoneType.QUEUE and z.id in self.queues:
                    length, wait, thr = self.queues[z.id].update(t, zc.non_employees)
                    zs.queue_length, zs.queue_wait, zs.queue_throughput = length, wait, thr
                if s.bottleneck_detection:
                    zs.bottleneck = self.bottleneck.in_polygon(cam.cfg.floor_id, zone_floor_polygon(z, cam.homography))
                zs.staff = zc.employees
                if z.type in WORK_ZONE_TYPES:
                    zs.staff = self._held_staff(cam, z, zc.employees, t)
                    zs.required = self.shifts.required_staff(z.id, local)
                    zs.coverage = coverage_pct(zs.staff, zs.required)
                    if zs.required > 0:
                        req_total += zs.required
                        staff_total += min(zs.staff, zs.required)
                if z.is_table and z.id in self.tables and s.table_tracking:
                    rec = self.tables[z.id].update(t, zc.non_employees, s.table_occupied_after_seconds, s.table_vacant_after_seconds)
                    if rec:
                        self._add_table(rec)
                    tables_occupied += 1 if self.tables[z.id].occupied else 0
                snap.zones[z.id] = zs
        snap.coverage = (100.0 * staff_total / req_total) if req_total else None
        snap.tables_occupied = tables_occupied if (self.tables and s.table_tracking) else None
        self.snapshot = snap

        # Heatmaps: person-seconds per cell (dt = 1 s per second tick). Floor grids use the
        # de-duplicated floor positions; uncalibrated cameras get an image-space grid of every
        # visible track (a movement map, not an occupancy count).
        for c in snap.clusters:
            if c.has_floor and c.floor_id is not None and c.floor_id in floor_dims:
                self.heatmap.add_floor(t, c.floor_id, floor_dims[c.floor_id], c.x, c.y, c.role, 1.0, c.speed)
        for cam in self.cameras.values():
            if cam.homography is None:
                for ps in cam.visible_persons(t):
                    self.heatmap.add_image(t, cam.cfg.id, ps.foot[0], ps.foot[1], ps.role.role, 1.0)

        # Activity segments.
        for cam in self.cameras.values():
            for ps in cam.persons.values():
                if t - ps.last_seen > ZONE_MEMBER_FRESH:
                    continue
                zone_id = self._primary_zone(ps.zones)
                shift = self.shifts.shift_for_zone(ps.assigned_zone, local) if ps.assigned_zone else None
                for rec in self.segments.update(
                    t, ps.track_id, cam.cfg.id, ps.role.role, ps.person_id, ps.state, ps.activity.confidence or 0.5,
                    zone_id, ps.assigned_zone, (ps.assigned_zone in ps.zones) if ps.assigned_zone else None, shift.id if shift else None,
                ):
                    self._add_segment(rec)

        # Rules and events.
        inputs = self._rule_inputs(t, snap)
        for ev in self.engine.tick(inputs):
            self.events.handle(ev, t)
        self.events.tick(t)

        # Metric sampling (1 Hz).
        self._sample_metrics(t, snap)

    def _held_staff(self, cam: CameraRuntime, zone: ZoneConfig, seen: int, t: float) -> int:
        """Employees in a work zone, holding the last count while the zone is occluded.

        From a camera behind the customers, a long queue can hide the cashier for minutes. When
        nobody is visible in the zone but other people cover its image region, the last seen
        staff count is kept for up to :data:`STAFF_OCCLUSION_HOLD` seconds (blind-spot hold).
        """
        if seen > 0:
            self._staff_memory[zone.id] = (t, seen)
            return seen
        mem = self._staff_memory.get(zone.id)
        if mem is None or t - mem[0] > STAFF_OCCLUSION_HOLD:
            return 0
        xs = [p[0] for p in zone.points]
        ys = [p[1] for p in zone.points]
        zb = (min(xs), min(ys), max(xs), max(ys))
        for ps in cam.visible_persons(t):
            b = ps.box
            iw = min(b[2], zb[2]) - max(b[0], zb[0])
            ih = min(b[3], zb[3]) - max(b[1], zb[1])
            if iw > 0 and ih > 0 and iw * ih >= 0.15 * max((zb[2] - zb[0]) * (zb[3] - zb[1]), 1e-9):
                return mem[1]
        return 0

    def _primary_zone(self, zone_ids: Iterable[UUID]) -> UUID | None:
        order = (ZoneType.WORK, ZoneType.COUNTER, ZoneType.QUEUE, ZoneType.STAFF_ONLY, ZoneType.RESTRICTED, ZoneType.BREAK_ROOM, ZoneType.SEATING)
        best: tuple[int, str, UUID] | None = None
        for zid in zone_ids:
            z = self.zones.get(zid)
            if z is None or z.type is ZoneType.DEVICE:
                continue
            rank = order.index(z.type) if z.type in order else len(order)
            key = (rank, z.name, zid)
            if best is None or key < best:
                best = key
        return best[2] if best else None

    def _rule_inputs(self, t: float, snap: _StoreSnapshot) -> RuleInputs:
        cfg = self.config
        assert cfg is not None
        s = cfg.settings
        tracks: list[TrackSubject] = []
        for cam in self.cameras.values():
            for ps in cam.persons.values():
                tracks.append(
                    TrackSubject(
                        track_id=ps.track_id,
                        camera_id=cam.cfg.id,
                        role=ps.role.role,
                        role_confidence=ps.role.confidence,
                        person_id=ps.person_id,
                        zone_ids=ps.zones,
                        assigned_zone_id=ps.assigned_zone,
                        in_break=ps.in_break,
                        outside_assigned_zone=ps.outside_assigned,
                        phone_active=ps.phone.active,
                        phone_confidence=ps.phone.mean_score,
                        activity_state=ps.state,
                        activity_confidence=ps.activity.confidence,
                        outside_food=ps.outside_food.flag if (s.outside_food_enabled and self.outside_food.available) else None,
                        bbox=ps.box,
                        detection_confidence=ps.det_score or 0.5,
                        continuity_key=self.assignment.identity(ps.assignment_key) if ps.role.role is PersonRole.EMPLOYEE else None,
                    )
                )
        tracks = dedupe_track_subjects(tracks)
        zones = [
            ZoneSubject(
                zone=zs.zone,
                occupancy=zs.count.total,
                employees=zs.staff,
                customers=zs.count.non_employees,
                occupancy_pct=zs.occupancy_pct,
                density=zs.density,
                queue_length=zs.queue_length,
                queue_wait_seconds=zs.queue_wait,
                bottleneck=zs.bottleneck,
                camera_online=zs.camera_online,
                required_staff=zs.required or None,
                coverage_pct=zs.coverage,
            )
            for zs in snap.zones.values()
        ]
        online = [self._camera_online(c) for c in self.cameras.values() if c.cfg.enabled]
        store = StoreSubject(
            occupancy=self.occupancy.occupancy,
            occupancy_pct=self.occupancy.occupancy_pct,
            capacity=cfg.store.capacity,
            employees=snap.employees,
            customers=snap.customers,
            bottleneck=self.bottleneck.any() if s.bottleneck_detection else None,
            best_camera_id=snap.best_camera,
            cameras_online_fraction=(sum(online) / len(online)) if online else 0.0,
        )
        cams = []
        for cam in self.cameras.values():
            if not cam.cfg.enabled:
                continue
            st = self._camera_status.get(cam.cfg.id, CameraStatus.UNKNOWN)
            flags = cam.health.flags
            cams.append(
                CameraSubject(
                    camera_id=cam.cfg.id,
                    name=cam.cfg.name,
                    offline=st is CameraStatus.OFFLINE,
                    blocked=CameraHealthFlag.BLOCKED in flags,
                    moved=CameraHealthFlag.MOVED in flags,
                    low_light=CameraHealthFlag.LOW_LIGHT in flags,
                )
            )
        return RuleInputs(
            t=t,
            store=cfg.store,
            settings=s,
            shifts=self.shifts,
            store_subject=store,
            tracks=tracks,
            zones=zones,
            cameras=cams,
            zone_configs=self.zones,
            camera_names={c.id: c.name for c in cfg.cameras},
        )

    def _sample_metrics(self, t: float, snap: _StoreSnapshot) -> None:
        r = self.rollup
        for zs in snap.zones.values():
            z = zs.zone
            if not zs.camera_online:
                continue
            key = (z.camera_id, z.id, z.version)
            r.sample(t, MetricName.OCCUPANCY, zs.count.total, *key)
            r.sample(t, MetricName.EMPLOYEES, zs.count.employees, *key)
            r.sample(t, MetricName.CUSTOMERS, zs.count.non_employees, *key)
            r.sample(t, MetricName.OCCUPANCY_PCT, zs.occupancy_pct, *key)
            r.sample(t, MetricName.DENSITY, zs.density, *key)
            if zs.queue_length is not None:
                r.sample(t, MetricName.QUEUE_LENGTH, zs.queue_length, *key)
                r.sample(t, MetricName.QUEUE_WAIT_SECONDS, zs.queue_wait, *key)
                r.sample(t, MetricName.QUEUE_THROUGHPUT, zs.queue_throughput, *key)
            if zs.coverage is not None:
                r.sample(t, MetricName.STAFF_COVERAGE_PCT, zs.coverage, *key)
        r.sample(t, MetricName.STORE_OCCUPANCY, self.occupancy.occupancy)
        r.sample(t, MetricName.OCCUPANCY, len(snap.clusters))
        r.sample(t, MetricName.EMPLOYEES, snap.employees)
        r.sample(t, MetricName.CUSTOMERS, snap.customers)
        r.sample(t, MetricName.OCCUPANCY_PCT, self.occupancy.occupancy_pct)
        r.sample(t, MetricName.STAFF_COVERAGE_PCT, snap.coverage)
        if snap.tables_occupied is not None:
            r.sample(t, MetricName.TABLES_OCCUPIED, snap.tables_occupied)

    # ------------------------------------------------------------------ periodic output

    def _periodic(self, t: float) -> None:
        s = self.edge_settings
        for cid in self.live.expire(t):
            log.debug("live session for %s expired", cid)
        if t >= self._next_live_state:
            self._next_live_state = t + LIVE_STATE_SECONDS
            self.sink.emit(self.build_live_state(t))
        if s.send_positions and t >= self._next_positions:
            self._next_positions = t + 1.0 / max(0.1, s.positions_hz)
            self._emit_positions(t)
        statuses = self._evaluate_cameras(t)
        changed = any(self._camera_status.get(cid) != st for cid, st in statuses.items())
        self._camera_status.update(statuses)
        if t >= self._next_health or changed:
            self._next_health = t + HEALTH_SECONDS
            self.sink.emit(self.build_health(t))
        self._emit_rollups(self.rollup.flush(t))
        self._flush_heatmap(self.heatmap.flush_if_due(t))
        if t >= self._next_batch_flush or len(self._visits) + len(self._segments) + len(self._crossings) + len(self._tables) > MAX_BATCH:
            self._next_batch_flush = t + BATCH_FLUSH_SECONDS
            self.flush_batches()

    def _evaluate_cameras(self, t: float) -> dict[UUID, CameraStatus]:
        out: dict[UUID, CameraStatus] = {}
        for cam in self.cameras.values():
            info = cam.source.info()
            h = cam.health.evaluate(t, info, cam.achieved_fps(t), enabled=cam.cfg.enabled)
            self._camera_health[cam.cfg.id] = h
            out[cam.cfg.id] = h.status
        return out

    def flush_batches(self) -> None:
        env = self._envelope()
        for chunk in _chunks(self._visits, 20_000):
            self.sink.emit(VisitsMessage(**env, visits=chunk))
        for chunk in _chunks(self._segments, 20_000):
            self.sink.emit(SegmentsMessage(**env, segments=chunk))
        for chunk in _chunks(self._crossings, 20_000):
            self.sink.emit(CrossingsMessage(**env, crossings=chunk))
        for chunk in _chunks(self._tables, 20_000):
            self.sink.emit(TablesMessage(**env, sessions=chunk))
        self._visits, self._segments, self._crossings, self._tables = [], [], [], []

    def _emit_rollups(self, buckets: list[tuple[int, list[Any]]]) -> None:
        env = self._envelope()
        for size, points in buckets:
            for chunk in _chunks(points, 20_000):
                self.sink.emit(MetricsMessage(**env, bucket_seconds=size, points=chunk))

    def _flush_heatmap(self, grids: list[Any]) -> None:
        env = self._envelope()
        for chunk in _chunks(grids, 500):
            self.sink.emit(HeatmapMessage(**env, grids=chunk))

    def _add_visit(self, v: VisitRecord) -> None:
        z = self.zones.get(v.zone_id)
        if z is not None and z.type is ZoneType.QUEUE and v.role is not PersonRole.EMPLOYEE and v.zone_id in self.queues:
            self.queues[v.zone_id].on_exit(v.exited_at, v.duration)
        self._visits.append(
            ZoneVisit(
                zone_id=v.zone_id,
                zone_version=v.zone_version,
                camera_id=v.camera_id,
                track_id=v.track_id,
                person_id=v.person_id,
                role=v.role,
                entered_at=to_datetime(v.entered_at),
                exited_at=to_datetime(v.exited_at),
                duration_seconds=round(v.duration, 3),
            )
        )

    def _add_segment(self, r: SegmentRecord) -> None:
        if r.ended_at <= r.started_at:
            return
        self._segments.append(
            ActivitySegment(
                track_id=r.track_id,
                person_id=r.person_id,
                camera_id=r.camera_id,
                role=r.role,
                state=r.state,
                started_at=to_datetime(r.started_at),
                ended_at=to_datetime(r.ended_at),
                confidence=round(r.confidence, 3),
                zone_id=r.zone_id,
                assigned_zone_id=r.assigned_zone_id,
                in_assigned_zone=r.in_assigned_zone,
                shift_id=r.shift_id,
            )
        )

    def _add_table(self, r: TableSessionRecord) -> None:
        self._tables.append(
            TableSession(
                zone_id=r.zone_id,
                zone_version=r.zone_version,
                camera_id=r.camera_id,
                occupied_at=to_datetime(r.occupied_at),
                vacated_at=to_datetime(r.vacated_at),
                duration_seconds=round(r.duration, 3),
                max_people=r.max_people,
            )
        )

    # ------------------------------------------------------------------ live / state messages

    def build_live_state(self, t: float) -> LiveStateMessage:
        snap = self.snapshot
        zones = []
        for zs in snap.zones.values():
            zones.append(
                LiveZoneState(
                    zone_id=zs.zone.id,
                    occupancy=zs.count.total,
                    employees=zs.count.employees,
                    customers=zs.count.non_employees,
                    occupancy_pct=None if zs.occupancy_pct is None else round(zs.occupancy_pct, 1),
                    density=None if zs.density is None else round(zs.density, 3),
                    queue_length=zs.queue_length,
                    queue_wait_seconds=None if zs.queue_wait is None else round(zs.queue_wait, 1),
                    staff_count=zs.staff if zs.zone.type in WORK_ZONE_TYPES else None,
                    required_staff=zs.required if zs.zone.type in WORK_ZONE_TYPES else None,
                    staff_coverage_pct=None if zs.coverage is None else round(zs.coverage, 1),
                )
            )
        enabled = [c for c in self.cameras.values() if c.cfg.enabled]
        online = sum(1 for c in enabled if self._camera_online(c))
        occ = self.occupancy
        return LiveStateMessage(
            **self._envelope(),
            ts=to_datetime(t),
            occupancy=occ.occupancy,
            occupancy_pct=None if occ.occupancy_pct is None else round(occ.occupancy_pct, 1),
            peak_today=occ.peak,
            peak_today_at=to_datetime(occ.peak_at) if occ.peak_at is not None else None,
            entries_today=occ.entries,
            exits_today=occ.exits,
            employees_present=snap.employees,
            customers_present=snap.customers,
            staff_coverage_pct=None if snap.coverage is None else round(snap.coverage, 1),
            tables_occupied=snap.tables_occupied,
            zones=zones,
            cameras_online=online,
            cameras_total=len(enabled),
        )

    def _emit_positions(self, t: float) -> None:
        positions = []
        for c in self.snapshot.clusters:
            if c.has_floor and c.floor_id is not None:
                m = c.members[0]
                cam = self.cameras.get(m.camera_id)
                ps = cam.persons.get(m.track_id) if cam else None
                positions.append(
                    TwinPosition(
                        person_key=c.key,
                        role=c.role,
                        floor_id=c.floor_id,
                        x=round(c.x, 3),
                        y=round(c.y, 3),
                        state=ps.state if ps is not None else ActivityState.UNKNOWN,
                    )
                )
        self.sink.emit(PositionsMessage(**self._envelope(), ts=to_datetime(t), positions=positions[:5000]))

    def build_health(self, t: float) -> HealthMessage:
        depth, oldest, dropped = self.outbox_stats() if self.outbox_stats else (0, 0.0, 0)
        p50, p95 = self.detector.percentiles()
        sysm = self.system.sample() if self.system else None
        window = [n for ts, n in self._frame_log if ts >= t - 10.0]
        while self._frame_log and self._frame_log[0][0] < t - 60.0:
            self._frame_log.popleft()
        device = DeviceHealth(
            version=__version__,
            config_version=self.config.version if self.config else None,
            uptime_seconds=round(time.monotonic() - self._started_wall, 1),
            cpu_pct=sysm.cpu_pct if sysm else None,
            mem_pct=sysm.mem_pct if sysm else None,
            disk_free_gb=sysm.disk_free_gb if sysm else None,
            gpu_util_pct=sysm.gpu_util_pct if sysm else None,
            gpu_mem_pct=sysm.gpu_mem_pct if sysm else None,
            gpu_temp_c=sysm.gpu_temp_c if sysm else None,
            pipeline_fps=round(sum(window) / 10.0, 2) if window else 0.0,
            inference_ms_p50=None if p50 is None else round(p50, 2),
            inference_ms_p95=None if p95 is None else round(p95, 2),
            outbox_depth=depth,
            outbox_oldest_age_seconds=round(oldest, 1),
            outbox_dropped=dropped,
            config_error=(self.config_error_fn() if self.config_error_fn else None),
        )
        cams = [self._camera_health[c] for c in self.cameras if c in self._camera_health]
        return HealthMessage(**self._envelope(), device=device, cameras=cams)

    def _publish_live(self, cam: CameraRuntime, t: float) -> None:
        if not self.live.is_live(cam.cfg.id) or cam.latest is None:
            return
        s = self.edge_settings
        lf = cam.latest
        zone_counts: dict[str, int] = {}
        for z in cam.zone_engine.zones:
            zone_counts[str(z.id)] = sum(1 for tid in cam.zone_engine.members(z.id) if tid in cam.persons and t - cam.persons[tid].last_seen <= ZONE_MEMBER_FRESH)
        tracks = [
            LiveTrack(
                track_id=o["track_id"],
                bbox=list(o["box"]),
                role=o["role"],
                role_confidence=round(float(o["role_confidence"]), 3),
                state=o["state"],
                phone=bool(o["phone"]),
                zone_ids=list(o["zones"]),
                outside_assigned_zone=o["outside"],
            )
            for o in lf.overlay
        ]
        h, w = lf.image.shape[:2]
        meta = LiveFrameMeta(camera_id=cam.cfg.id, ts=to_datetime(lf.ts), width=w, height=h, seq=lf.seq, tracks=tracks, zone_counts=zone_counts)
        self.live.publish(cam.cfg.id, t, lf.image, meta, lf.heads, blur=s.live_face_blur, global_max_fps=s.live_max_fps)

    # ------------------------------------------------------------------ load shedding

    def _load_shedding(self, t: float, duration: float) -> None:
        budget = self.tick_interval()
        if duration > budget:
            self._headroom_since = None
            if self._overrun_since is None:
                self._overrun_since = t
            elif t - self._overrun_since >= OVERRUN_SHED_SECONDS:
                new_scale = max(0.1, self.fps_scale * min(0.9, budget / max(duration, 1e-6)))
                max_fps = max((c.cfg.analysis_fps for c in self.cameras.values()), default=5.0)
                new_scale = max(new_scale, MIN_SHED_FPS / max(max_fps, MIN_SHED_FPS))
                if new_scale < self.fps_scale - 1e-3:
                    log.warning("pipeline overloaded: lowering analysis fps to %.0f %%", new_scale * 100)
                    self.fps_scale = new_scale
                self._overrun_since = t
        else:
            self._overrun_since = None
            if self.fps_scale < 1.0 and duration < 0.5 * budget:
                if self._headroom_since is None:
                    self._headroom_since = t
                elif t - self._headroom_since >= 30.0:
                    self.fps_scale = min(1.0, self.fps_scale * 1.1)
                    self._headroom_since = t
            else:
                self._headroom_since = None

    # ------------------------------------------------------------------ queries for commands / server

    def latest_frame(self, camera_id: UUID) -> Any:
        cam = self.cameras.get(camera_id)
        return cam.latest if cam else None

    def camera_health(self) -> list[CameraHealth]:
        return list(self._camera_health.values())

    def label_correction(self, camera_id: UUID, track_id: str, role: PersonRole) -> bool:
        cam = self.cameras.get(camera_id)
        if cam is None:
            return False
        ps = cam.persons.get(track_id)
        if ps is None:
            return False
        ps.role.set_manual(role)
        log.info("manual role correction applied", extra={"camera_id": str(camera_id), "track_id": track_id, "role": role.value})
        return True

    def reset_camera_reference(self, camera_id: UUID) -> bool:
        cam = self.cameras.get(camera_id)
        if cam is None:
            return False
        cam.health.reset_reference()
        return True

    def status(self) -> dict[str, Any]:
        t = self.clock.time()
        return {
            "version": __version__,
            "device_id": self.settings.device_id,
            "store_id": str(self.store_id),
            "config_version": self.config.version if self.config else None,
            "ticks": self.ticks,
            "errors": self.errors,
            "fps_scale": round(self.fps_scale, 3),
            "occupancy": self.occupancy.occupancy,
            "entries_today": self.occupancy.entries,
            "exits_today": self.occupancy.exits,
            "open_events": len(self.events.open_events()),
            "cameras": [
                {
                    "camera_id": str(c.cfg.id),
                    "name": c.cfg.name,
                    "status": self._camera_status.get(c.cfg.id, CameraStatus.UNKNOWN).value,
                    "tracks": len(c.persons),
                    "achieved_fps": c.achieved_fps(t),
                    "live": self.live.is_live(c.cfg.id),
                }
                for c in self.cameras.values()
            ],
        }

    # ------------------------------------------------------------------ shutdown

    def shutdown(self, reason: str = "edge_shutdown") -> None:
        """Flush open segments, visits, crossings and rollups; close open events."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            t = self.clock.time()
            try:
                if self.config is not None:
                    for ev in self.engine.close_all(t, reason):
                        self.events.handle(ev, t)
                    self.events.shutdown(t)
                    for cam in list(self.cameras.values()):
                        for lc in cam.lines.values():
                            for ev in lc.flush_all(t, cam.role_of):
                                self._count_crossing(ev, t)
                        for v in cam.zone_engine.close_all(t):
                            self._add_visit(v)
                    for rec in self.segments.close_all(t):
                        self._add_segment(rec)
                    for tr in self.tables.values():
                        rec = tr.close(t)
                        if rec:
                            self._add_table(rec)
                    self.flush_batches()
                    self._emit_rollups(self.rollup.flush_all(t))
                    self._flush_heatmap(self.heatmap.flush_all(t))
                    self.sink.emit(self.build_health(t))
            except Exception:
                log.exception("error while flushing on shutdown")
            finally:
                for cam in self.cameras.values():
                    cam.stop()
            log.info("pipeline stopped", extra={"reason": reason})

    # ------------------------------------------------------------------ asyncio driver

    async def run(self, stop: asyncio.Event) -> None:
        """Drive :meth:`tick` until ``stop`` is set (ticks run in one worker thread)."""
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")
        self._running = True
        try:
            while not stop.is_set():
                start = self.clock.time()
                await loop.run_in_executor(executor, self.tick, start)
                delay = start + self.tick_interval() - self.clock.time()
                if delay > 0:
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=self.clock.to_wall(delay))
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0)
        finally:
            await loop.run_in_executor(executor, self.shutdown, "edge_shutdown")
            self._running = False
            self.process_control()  # fail nothing silently: run what was queued at shutdown
            executor.shutdown(wait=False)


def _overlapped(box: Any, others: list[Any], limit: float = 0.25) -> bool:
    """True when more than ``limit`` of ``box`` is covered by any other person box."""
    area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-9)
    for o in others:
        iw = min(box[2], o[2]) - max(box[0], o[0])
        ih = min(box[3], o[3]) - max(box[1], o[1])
        if iw > 0 and ih > 0 and iw * ih / area > limit:
            return True
    return False


def _chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


