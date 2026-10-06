"""Event lifecycle and media (CV-FR-83).

On a rule firing the manager

1. emits ``EventMessage(action=opened)`` with a new ``event_id`` (uuid4) right away – the alert
   path never waits for media;
2. writes the blurred **snapshot** (ring-buffer frame nearest to the trigger, subject box and
   label drawn) to ``DATA_DIR/media/<event_id>/snapshot.jpg`` and queues its upload;
3. collects the **clip** frames: the pre-roll is copied from the ring buffer at trigger time and
   post-roll frames are appended as they arrive; after ``clip_post_seconds`` the clip is encoded
   in a worker thread (blurred, constant fps), written next to the snapshot and its upload is
   queued;
4. emits ``updated`` with ``clip_status`` / ``snapshot_status`` = ``ready`` or ``failed`` (with
   ``attributes.media_error``);
5. emits ``closed`` (``ended_at``, ``duration_seconds``) when the episode ends – deferred until the
   media is settled (bounded by :data:`CLOSE_WAIT_SECONDS`) so ``closed`` is always the last
   message of an event.

Store-subject events use the camera with the most people for media; ``camera_offline`` events
have no media (status ``none``).
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from cctv_contracts.config import EdgeSettings
from cctv_contracts.enums import MediaStatus
from cctv_contracts.messages import EventAction, EventMessage, EventPayload
from cctv_contracts.rules import RuleMetric

from ..clock import to_datetime
from ..media.blur import FaceDetector
from ..media.clips import ClipEncoderChain, EncodedMedia, write_clip, write_snapshot
from ..media.ring_buffer import BufferedFrame, RingBuffer
from ..outbox.store import MediaFile
from ..rules.engine import RuleEvent
from ..sink import MessageSink

log = logging.getLogger(__name__)

CLOSE_WAIT_SECONDS = 120.0
MAX_CONCURRENT_CAPTURES = 24
NO_MEDIA_METRICS = frozenset({RuleMetric.CAMERA_OFFLINE})


@dataclass
class _Capture:
    camera_id: UUID
    t0: float
    t1: float
    fps: float
    frames: list[BufferedFrame] = field(default_factory=list)
    last_ts: float = float("-inf")
    future: Future[EncodedMedia] | None = None


@dataclass
class _Event:
    event_id: UUID
    rule_event: RuleEvent
    camera_id: UUID | None
    clip_status: MediaStatus
    snapshot_status: MediaStatus
    media_errors: list[str] = field(default_factory=list)
    capture: _Capture | None = None
    pending_close: RuleEvent | None = None
    close_wait_started: float | None = None
    updated_sent: bool = False

    @property
    def media_settled(self) -> bool:
        return self.clip_status is not MediaStatus.PENDING and self.snapshot_status is not MediaStatus.PENDING


def _json_value(v: Any) -> bool | float | str | None:
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    return str(v)


def _threshold(v: Any) -> bool | float | str | list[str] | None:
    if isinstance(v, list):
        return [str(x) for x in v]
    return _json_value(v)


class EventManager:
    def __init__(
        self,
        *,
        store_id: UUID,
        device_id: str,
        sink: MessageSink,
        data_dir: Path,
        ring_lookup: Callable[[UUID], RingBuffer | None],
        fps_lookup: Callable[[UUID], float],
        settings: Callable[[], EdgeSettings],
        face_detector: FaceDetector | None = None,
        inline_media: bool = False,
    ) -> None:
        self.store_id = store_id
        self.device_id = device_id
        self.sink = sink
        self.media_dir = Path(data_dir) / "media"
        self.ring_lookup = ring_lookup
        self.fps_lookup = fps_lookup
        self.settings = settings
        self.face_detector = face_detector
        self.inline_media = inline_media
        self._chain = ClipEncoderChain()
        self._pool: ThreadPoolExecutor | None = None if inline_media else ThreadPoolExecutor(max_workers=1, thread_name_prefix="clip-encoder")
        self._events: dict[int, _Event] = {}  # rule-engine episode id -> event
        self.opened = 0
        self.closed = 0

    # ------------------------------------------------------------------ helpers

    def open_events(self) -> list[UUID]:
        return [e.event_id for e in self._events.values()]

    def _payload(self, e: _Event, action: EventAction, rev: RuleEvent | None = None) -> EventPayload:
        rev = rev or e.rule_event
        r = rev.rule
        ctx = rev.context
        attrs = {k: v for k, v in ctx.attributes.items() if v is not None}
        attrs["value"] = _json_value(attrs.get("value"))
        attrs["threshold"] = _threshold(attrs.get("threshold"))
        if r.template:
            attrs["template"] = r.template
        if e.media_errors:
            attrs["media_error"] = "; ".join(dict.fromkeys(e.media_errors))
        if rev.closed_reason:
            attrs["closed_reason"] = rev.closed_reason
        ended = rev.ended_at if action is EventAction.CLOSED else None
        return EventPayload(
            event_id=e.event_id,
            action=action,
            rule_id=r.id,
            rule_version=r.version,
            rule_name=r.name[:200],
            type=r.metric.value,
            severity=r.severity,
            subject=r.subject,
            camera_id=e.camera_id,
            zone_id=ctx.zone_id,
            zone_version=ctx.zone_version,
            track_id=ctx.track_id,
            person_id=ctx.person_id,
            subject_role=ctx.subject_role,
            started_at=to_datetime(rev.started_at),
            triggered_at=to_datetime(rev.triggered_at),
            ended_at=to_datetime(ended) if ended is not None else None,
            duration_seconds=round(max(0.0, ended - rev.started_at), 3) if ended is not None else None,
            confidence=round(min(1.0, max(0.0, ctx.confidence)), 4),
            value=_json_value(rev.value),
            threshold=_threshold(r.threshold),
            peak_value=rev.peak,
            bbox=list(ctx.bbox) if ctx.bbox else None,
            clip_status=e.clip_status,
            snapshot_status=e.snapshot_status,
            attributes=attrs,
        )

    def _message(self, e: _Event, action: EventAction, rev: RuleEvent | None = None) -> EventMessage:
        return EventMessage(store_id=self.store_id, device_id=self.device_id, event=self._payload(e, action, rev))

    # ------------------------------------------------------------------ rule events

    def handle(self, rev: RuleEvent, t: float) -> None:
        if rev.kind == "open":
            self._open(rev, t)
        else:
            self._close(rev, t)

    def _open(self, rev: RuleEvent, t: float) -> None:
        camera_id = rev.context.camera_id
        no_media = rev.rule.metric in NO_MEDIA_METRICS or camera_id is None
        e = _Event(
            event_id=uuid4(),
            rule_event=rev,
            camera_id=camera_id,
            clip_status=MediaStatus.NONE if no_media else MediaStatus.PENDING,
            snapshot_status=MediaStatus.NONE if no_media else MediaStatus.PENDING,
        )
        self._events[rev.episode] = e
        self.opened += 1
        self.sink.emit(self._message(e, EventAction.OPENED))
        if no_media:
            return
        assert camera_id is not None
        ring = self.ring_lookup(camera_id)
        if ring is None or len(ring) == 0:
            self._fail(e, "both", "no frames buffered for the camera")
            self._send_update(e)
            return
        settings = self.settings()
        frame = ring.nearest(rev.triggered_at)
        if frame is not None:
            self._snapshot(e, frame)
        active = sum(1 for ev in self._events.values() if ev.capture is not None)
        if active >= MAX_CONCURRENT_CAPTURES:
            self._fail(e, "clip", "too many concurrent clip captures")
        else:
            cap = _Capture(
                camera_id=camera_id,
                t0=rev.triggered_at - settings.clip_pre_seconds,
                t1=rev.triggered_at + settings.clip_post_seconds,
                fps=max(0.5, self.fps_lookup(camera_id)),
            )
            cap.frames = ring.between(cap.t0, cap.t1)
            if cap.frames:
                cap.last_ts = cap.frames[-1].ts
            e.capture = cap
        if e.media_settled:
            self._send_update(e)

    def _close(self, rev: RuleEvent, t: float) -> None:
        e = self._events.get(rev.episode)
        if e is None:
            return
        if e.media_settled:
            self._emit_close(e, rev)
        else:
            e.pending_close = rev
            e.close_wait_started = t

    def _emit_close(self, e: _Event, rev: RuleEvent) -> None:
        self._events.pop(rev.episode, None)
        self.closed += 1
        self.sink.emit(self._message(e, EventAction.CLOSED, rev))

    # ------------------------------------------------------------------ media

    def _fail(self, e: _Event, which: str, error: str) -> None:
        if which in ("clip", "both") and e.clip_status is MediaStatus.PENDING:
            e.clip_status = MediaStatus.FAILED
        if which in ("snapshot", "both") and e.snapshot_status is MediaStatus.PENDING:
            e.snapshot_status = MediaStatus.FAILED
        e.media_errors.append(error)
        log.warning("event media failed", extra={"event_id": str(e.event_id), "media": which, "error": error})

    def _snapshot(self, e: _Event, frame: BufferedFrame) -> None:
        rev = e.rule_event
        box = rev.context.bbox
        if rev.context.track_id:
            for tid, b in frame.persons:
                if tid == rev.context.track_id:
                    box = b
                    break
        label = rev.rule.name[:60]
        path = self.media_dir / str(e.event_id) / "snapshot.jpg"
        try:
            media = write_snapshot(frame, path, subject_box=box, label=label, face_detector=self.face_detector)
        except (OSError, ValueError) as exc:
            self._fail(e, "snapshot", f"snapshot: {exc}")
            return
        e.snapshot_status = MediaStatus.READY
        event_msg = self._message(e, EventAction.UPDATED)
        self.sink.emit_media(event_msg, [MediaFile("snapshot", str(media.path), media.content_type)])

    def _encode(self, cap: _Capture, base: Path) -> EncodedMedia:
        return write_clip(cap.frames, cap.t0, cap.t1, cap.fps, base, face_detector=self.face_detector, chain=self._chain)

    def _send_update(self, e: _Event) -> None:
        if e.updated_sent:
            return
        e.updated_sent = True
        self.sink.emit(self._message(e, EventAction.UPDATED))

    def tick(self, t: float) -> None:
        for e in list(self._events.values()):
            cap = e.capture
            if cap is not None and cap.future is None:
                ring = self.ring_lookup(cap.camera_id)
                if ring is not None:
                    for f in ring.after(cap.last_ts):
                        if f.ts <= cap.t1:
                            cap.frames.append(f)
                            cap.last_ts = f.ts
                if t >= cap.t1 or ring is None:
                    self._start_encode(e, cap)
            if cap is not None and cap.future is not None and cap.future.done():
                self._finish_encode(e, cap)
            if e.pending_close is not None:
                waited = t - (e.close_wait_started or t)
                if not e.media_settled and waited >= CLOSE_WAIT_SECONDS:
                    self._fail(e, "both", "media not ready before the event closed")
                    self._send_update(e)
                if e.media_settled:
                    self._emit_close(e, e.pending_close)

    def _start_encode(self, e: _Event, cap: _Capture) -> None:
        if not cap.frames:
            e.capture = None
            self._fail(e, "clip", "no frames in the clip window")
            self._send_update(e)
            return
        base = self.media_dir / str(e.event_id) / "clip"
        if self._pool is None:
            fut: Future[EncodedMedia] = Future()
            try:
                fut.set_result(self._encode(cap, base))
            except Exception as exc:  # report as a media failure, never crash the loop
                fut.set_exception(exc)
            cap.future = fut
        else:
            cap.future = self._pool.submit(self._encode, cap, base)

    def _finish_encode(self, e: _Event, cap: _Capture) -> None:
        assert cap.future is not None
        e.capture = None
        try:
            media = cap.future.result()
        except Exception as exc:
            self._fail(e, "clip", f"clip: {exc}")
            self._send_update(e)
            return
        e.clip_status = MediaStatus.READY
        event_msg = self._message(e, EventAction.UPDATED)
        self.sink.emit_media(event_msg, [MediaFile("clip", str(media.path), media.content_type)])
        self._send_update(e)

    # ------------------------------------------------------------------ shutdown

    def shutdown(self, t: float, wait_seconds: float = 15.0) -> None:
        """Encode what can be encoded quickly and close every pending close."""
        for e in list(self._events.values()):
            cap = e.capture
            if cap is not None and cap.future is None:
                cap.t1 = min(cap.t1, t)
                self._start_encode(e, cap)
        if self._pool is not None:
            for e in list(self._events.values()):
                if e.capture is not None and e.capture.future is not None:
                    try:
                        e.capture.future.result(timeout=wait_seconds)
                    except Exception:
                        log.debug("media of event %s not finished at shutdown", e.event_id, exc_info=True)
        for e in list(self._events.values()):
            if e.capture is not None and e.capture.future is not None and e.capture.future.done():
                self._finish_encode(e, e.capture)
            if not e.media_settled:
                self._fail(e, "both", "edge shut down before the media was ready")
                self._send_update(e)
            if e.pending_close is not None:
                self._emit_close(e, e.pending_close)
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def purge_media(self) -> int:
        """Remove empty media folders (files are deleted by the outbox after upload or drop)."""
        removed = 0
        if not self.media_dir.exists():
            return 0
        open_ids = {str(e.event_id) for e in self._events.values()}
        for d in self.media_dir.iterdir():
            try:
                if d.is_dir() and d.name not in open_ids and not any(d.iterdir()):
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed
