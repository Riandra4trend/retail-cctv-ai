/**
 * SVG overlay for placing and adjusting numbered calibration points on a stage (the camera
 * snapshot or the floor plan). Positions are normalized [0, 1] stage coordinates. Place it as a
 * child of `MediaStage`.
 *
 * Mouse / touch / pen: click empty space to place a point; drag a point to move it.
 * Keyboard (stage focused): [ and ] select the previous / next pair, arrow keys nudge the selected
 * point (Shift for bigger steps), Delete removes the selected pair, Esc clears the selection.
 */
import { useEffect, useRef, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import type { Point } from '@/contracts';
import { useElementSize, useLatest } from '@/lib/hooks';

export interface StagePoint {
  id: number;
  /** Number shown in the marker (1-based pair number). */
  number: number;
  /** Normalized stage position; values outside [0, 1] are drawn on the edge. */
  at: Point;
  /** Waiting for its counterpart on the other stage. */
  pending?: boolean;
  /** Large reprojection error (also shown as text in the pairs table). */
  warn?: boolean;
}

export interface PointStageProps {
  points: StagePoint[];
  selectedId: number | null;
  onSelect: (id: number | null) => void;
  onSelectNext: (delta: 1 | -1) => void;
  onAdd: (at: Point) => void;
  onMove: (id: number, at: Point) => void;
  onDelete: (id: number) => void;
  /** Accessible name of the stage. */
  label: string;
  describedBy?: string;
  disabled?: boolean;
  /** Extra layers drawn under the points, in pixels of the stage. */
  underlay?: (size: { width: number; height: number }) => ReactNode;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const NUDGE = 0.002;
const NUDGE_LARGE = 0.01;

export function PointStage({
  points,
  selectedId,
  onSelect,
  onSelectNext,
  onAdd,
  onMove,
  onDelete,
  label,
  describedBy,
  disabled,
  underlay,
}: PointStageProps) {
  const [wrapRef, size] = useElementSize<HTMLDivElement>();
  const svgRef = useRef<SVGSVGElement>(null);
  const dragRef = useRef<{ id: number; pointerId: number } | null>(null);
  const pendingRef = useRef<{ id: number; at: Point } | null>(null);
  const rafRef = useRef<number | null>(null);
  const onMoveRef = useLatest(onMove);

  useEffect(
    () => () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
    },
    [],
  );

  const W = Math.max(1, size.width);
  const H = Math.max(1, size.height);

  const toStage = (e: { clientX: number; clientY: number }): Point => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return [0, 0];
    return [clamp01((e.clientX - rect.left) / rect.width), clamp01((e.clientY - rect.top) / rect.height)];
  };

  const flush = () => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    const pending = pendingRef.current;
    pendingRef.current = null;
    if (pending) onMoveRef.current(pending.id, pending.at);
  };

  const onBackgroundDown = (e: PointerEvent<SVGSVGElement>) => {
    if (disabled || e.button !== 0) return;
    e.preventDefault();
    svgRef.current?.focus({ preventScroll: true });
    onAdd(toStage(e));
  };

  const onPointDown = (e: PointerEvent<SVGGElement>, id: number) => {
    if (disabled || e.button !== 0) return;
    e.stopPropagation();
    e.preventDefault();
    svgRef.current?.focus({ preventScroll: true });
    onSelect(id);
    dragRef.current = { id, pointerId: e.pointerId };
    svgRef.current?.setPointerCapture(e.pointerId);
  };

  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    pendingRef.current = { id: drag.id, at: toStage(e) };
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      const pending = pendingRef.current;
      pendingRef.current = null;
      if (pending) onMoveRef.current(pending.id, pending.at);
    });
  };

  const onPointerUp = (e: PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    dragRef.current = null;
    if (svgRef.current?.hasPointerCapture(e.pointerId)) svgRef.current.releasePointerCapture(e.pointerId);
    flush();
  };

  const onKeyDown = (e: KeyboardEvent<SVGSVGElement>) => {
    if (disabled) return;
    if (e.key === '[' || e.key === ']') {
      e.preventDefault();
      onSelectNext(e.key === ']' ? 1 : -1);
      return;
    }
    if (selectedId === null) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      onSelect(null);
      return;
    }
    if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      onDelete(selectedId);
      return;
    }
    const selected = points.find((p) => p.id === selectedId);
    if (!selected) return;
    const step = e.shiftKey ? NUDGE_LARGE : NUDGE;
    const delta: Record<string, Point> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const d = delta[e.key];
    if (!d) return;
    e.preventDefault();
    const base: Point = [clamp01(selected.at[0]), clamp01(selected.at[1])];
    onMove(selected.id, [clamp01(base[0] + d[0]), clamp01(base[1] + d[1])]);
  };

  // Draw the selected point last so it is on top.
  const ordered = [...points.filter((p) => p.id !== selectedId), ...points.filter((p) => p.id === selectedId)];

  return (
    <div ref={wrapRef} className="cameras-point-stage">
      {size.width > 0 ? (
        <svg
          ref={svgRef}
          width={W}
          height={H}
          viewBox={`0 0 ${W} ${H}`}
          className={['cameras-point-stage__svg', disabled && 'is-disabled'].filter(Boolean).join(' ')}
          tabIndex={disabled ? -1 : 0}
          role="application"
          aria-label={label}
          aria-describedby={describedBy}
          onPointerDown={onBackgroundDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onKeyDown={onKeyDown}
        >
          {underlay ? <g pointerEvents="none">{underlay({ width: W, height: H })}</g> : null}
          {ordered.map((p) => {
            const outside = p.at[0] < 0 || p.at[0] > 1 || p.at[1] < 0 || p.at[1] > 1;
            const x = clamp01(p.at[0]) * W;
            const y = clamp01(p.at[1]) * H;
            const selected = p.id === selectedId;
            const className = [
              'cameras-point',
              selected && 'is-selected',
              p.pending && 'is-pending',
              p.warn && 'is-warn',
              outside && 'is-outside',
            ]
              .filter(Boolean)
              .join(' ');
            return (
              <g key={p.id} className={className} transform={`translate(${x} ${y})`} onPointerDown={(e) => onPointDown(e, p.id)}>
                <circle r={16} className="cameras-point__hit" />
                {selected ? <circle r={15} className="cameras-point__ring" /> : null}
                <circle r={selected ? 11 : 9.5} className="cameras-point__dot" />
                <text className="cameras-point__label" textAnchor="middle" dominantBaseline="central">
                  {p.number}
                </text>
              </g>
            );
          })}
        </svg>
      ) : null}
    </div>
  );
}
