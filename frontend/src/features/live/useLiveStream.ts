/**
 * `useLiveStream(cameraId, { paused, fps, width, onFrame })` — one live-view WebSocket per
 * caller (see {@link LiveStreamController}). React only re-renders on status transitions and for
 * the once-per-second stats; frames go straight to `onFrame` (the callee owns `frame.image`).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLatest } from '@/lib/hooks';
import { EMPTY_STATS, LiveStreamController, type LiveFrame, type LiveStreamStats } from './LiveStreamController';
import { IDLE_SNAPSHOT, type LiveStreamSnapshot } from './liveStream';

export interface UseLiveStreamOptions {
  /** Close the socket (tab hidden); reconnects when it turns false again. */
  paused: boolean;
  fps: number;
  width: number;
  /** Receives every decoded frame. The callee must `close()` `frame.image` when done with it. */
  onFrame: (frame: LiveFrame) => void;
}

export interface UseLiveStreamResult {
  status: LiveStreamSnapshot;
  stats: LiveStreamStats;
  /** Reconnect now (manual retry). */
  retry: () => void;
}

const STATS_INTERVAL_MS = 1000;

function sameStats(a: LiveStreamStats, b: LiveStreamStats): boolean {
  const fps = (v: number | null) => (v === null ? null : Math.round(v * 10));
  return (
    fps(a.fps) === fps(b.fps) &&
    a.lastFrameTs === b.lastFrameTs &&
    a.people?.employee === b.people?.employee &&
    a.people?.customer === b.people?.customer &&
    a.people?.unknown === b.people?.unknown
  );
}

/** Pass `cameraId = null` (e.g. a disabled camera) to keep the stream idle. */
export function useLiveStream(cameraId: string | null, { paused, fps, width, onFrame }: UseLiveStreamOptions): UseLiveStreamResult {
  const [status, setStatus] = useState<LiveStreamSnapshot>(IDLE_SNAPSHOT);
  const [stats, setStats] = useState<LiveStreamStats>(EMPTY_STATS);
  const controllerRef = useRef<LiveStreamController | null>(null);
  const onFrameRef = useLatest(onFrame);
  const settingsRef = useLatest({ fps, width });
  const pausedRef = useLatest(paused);

  useEffect(() => {
    if (!cameraId) return undefined;
    const controller = new LiveStreamController(cameraId, {
      onState: setStatus,
      onFrame: (frame) => onFrameRef.current(frame),
    });
    controllerRef.current = controller;
    controller.setSettings(settingsRef.current);
    if (pausedRef.current) controller.pause();
    else controller.start();
    return () => {
      controller.dispose();
      if (controllerRef.current === controller) controllerRef.current = null;
    };
  }, [cameraId, onFrameRef, settingsRef, pausedRef]);

  useEffect(() => {
    controllerRef.current?.setSettings({ fps, width });
  }, [fps, width]);

  useEffect(() => {
    const controller = controllerRef.current;
    if (!controller) return;
    if (paused) controller.pause();
    else controller.start();
  }, [paused]);

  const active = cameraId !== null && status.phase !== 'idle';
  useEffect(() => {
    if (!active) return undefined;
    const update = () => {
      const controller = controllerRef.current;
      if (!controller) return;
      const next = controller.getStats(Date.now());
      setStats((prev) => (sameStats(prev, next) ? prev : next));
    };
    update();
    const id = window.setInterval(update, STATS_INTERVAL_MS);
    return () => window.clearInterval(id);
  }, [active, cameraId]);

  const retry = useCallback(() => controllerRef.current?.retry(), []);

  return { status: cameraId ? status : IDLE_SNAPSHOT, stats: cameraId ? stats : EMPTY_STATS, retry };
}
