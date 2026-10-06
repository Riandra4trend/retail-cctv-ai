/**
 * SVG editor for normalized polygons and directional lines, overlaid on a camera snapshot.
 * Used by the zone editor (CV-FR-10/13) and the privacy-mask editor (CV-FR-03).
 *
 * Mouse / touch / pen (pointer events):
 * - draw polygon: click to add points; click the first point, double-click or press Enter to
 *   finish; Backspace removes the last point; Esc cancels.
 * - draw line: click point A then point B. The arrow shows the "in" side.
 * - select: click a shape to select it; drag a vertex to move it; drag an edge midpoint handle
 *   to insert a vertex; Alt-click (or select + Delete) removes a vertex; drag the shape to move it.
 * Keyboard (editor focused): arrows nudge the selected vertex (or the whole shape), Shift for
 * larger steps; [ and ] cycle vertices; Delete removes the selected vertex; Esc deselects.
 */
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import type { Point } from '@/contracts';
import { MAX_POLYGON_POINTS } from '@/contracts';
import { clamp01, lineNormal, midpoint, polygonCentroid, removeVertex, replaceVertex, translateWithinFrame } from '@/lib/geometry';
import { useElementSize } from '@/lib/hooks';

export interface EditorShape {
  id: string;
  kind: 'polygon' | 'line';
  /** normalized [0, 1] */
  points: Point[];
  color: string;
  label?: string;
  sublabel?: string;
  /** Lines: side considered "in" (as seen walking from A to B). */
  inSide?: 'left' | 'right';
  /** Not selectable or editable (e.g. reference geometry). */
  locked?: boolean;
  dashed?: boolean;
  /** Visual error state (e.g. failed client validation). */
  invalid?: boolean;
}

export type EditorMode = 'select' | 'draw-polygon' | 'draw-line';

export interface ShapeEditorProps {
  shapes: EditorShape[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  /** Geometry edits of an existing shape (called during drags, batched per animation frame). */
  onChange: (id: string, points: Point[]) => void;
  /** Called once a drag/nudge gesture ends (e.g. to validate or mark dirty). */
  onChangeEnd?: (id: string) => void;
  mode: EditorMode;
  onModeChange: (mode: EditorMode) => void;
  onCreate: (kind: 'polygon' | 'line', points: Point[]) => void;
  /** Accessible name of the editor. */
  label: string;
  disabled?: boolean;
  minPolygonPoints?: number;
  maxPolygonPoints?: number;
}

type Drag =
  | { kind: 'vertex'; id: string; index: number; pointerId: number }
  | { kind: 'shape'; id: string; start: Point; origin: Point[]; pointerId: number };

const CLOSE_RADIUS_PX = 10;
const DUPLICATE_RADIUS_PX = 4;

export function ShapeEditor({
  shapes,
  selectedId,
  onSelect,
  onChange,
  onChangeEnd,
  mode,
  onModeChange,
  onCreate,
  label,
  disabled,
  minPolygonPoints = 3,
  maxPolygonPoints = MAX_POLYGON_POINTS,
}: ShapeEditorProps) {
  const { t } = useTranslation();
  const helpId = useId();
  const [wrapRef, size] = useElementSize<HTMLDivElement>();
  const svgRef = useRef<SVGSVGElement>(null);
  const [draft, setDraft] = useState<Point[]>([]);
  const [hover, setHover] = useState<Point | null>(null);
  const [activeVertex, setActiveVertex] = useState<number | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const dragRef = useRef<Drag | null>(null);
  const pendingRef = useRef<{ id: string; points: Point[] } | null>(null);
  const rafRef = useRef<number | null>(null);

  const W = Math.max(1, size.width);
  const H = Math.max(1, size.height);
  const px = useCallback((p: Point): [number, number] => [p[0] * W, p[1] * H], [W, H]);
  const selected = shapes.find((s) => s.id === selectedId) ?? null;
  const editable = Boolean(selected && !selected.locked && !disabled);

  useEffect(() => {
    setDraft([]);
    setHover(null);
  }, [mode]);

  useEffect(() => setActiveVertex(null), [selectedId]);

  useEffect(
    () => () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
    },
    [],
  );

  const emitChange = useCallback(
    (id: string, points: Point[]) => {
      pendingRef.current = { id, points };
      if (rafRef.current !== null) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = null;
        const p = pendingRef.current;
        pendingRef.current = null;
        if (p) onChange(p.id, p.points);
      });
    },
    [onChange],
  );

  const flushChange = useCallback(() => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    const p = pendingRef.current;
    pendingRef.current = null;
    if (p) onChange(p.id, p.points);
  }, [onChange]);

  const toNorm = (e: { clientX: number; clientY: number }): Point => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return [0, 0];
    return [clamp01((e.clientX - rect.left) / rect.width), clamp01((e.clientY - rect.top) / rect.height)];
  };

  const distPx = (a: Point, b: Point) => Math.hypot((a[0] - b[0]) * W, (a[1] - b[1]) * H);

  const finishPolygon = useCallback(
    (points: Point[]) => {
      if (points.length < minPolygonPoints) return;
      onCreate('polygon', points);
      setDraft([]);
      setAnnouncement(t('editor.announce.polygonDone', { count: points.length }));
      onModeChange('select');
    },
    [minPolygonPoints, onCreate, onModeChange, t],
  );

  // ------------------------------------------------------------------ pointer handlers
  const onBackgroundDown = (e: PointerEvent<SVGSVGElement>) => {
    if (disabled || e.button !== 0) return;
    const p = toNorm(e);
    if (mode === 'draw-polygon') {
      e.preventDefault();
      if (draft.length >= minPolygonPoints && distPx(p, draft[0]!) <= CLOSE_RADIUS_PX) {
        finishPolygon(draft);
        return;
      }
      const last = draft[draft.length - 1];
      if (last && distPx(p, last) <= DUPLICATE_RADIUS_PX) return; // double-click guard
      if (draft.length >= maxPolygonPoints) return;
      setDraft([...draft, p]);
      setAnnouncement(t('editor.announce.pointAdded', { count: draft.length + 1 }));
    } else if (mode === 'draw-line') {
      e.preventDefault();
      if (draft.length === 0) {
        setDraft([p]);
        setAnnouncement(t('editor.announce.lineStart'));
      } else if (distPx(p, draft[0]!) > DUPLICATE_RADIUS_PX) {
        onCreate('line', [draft[0]!, p]);
        setDraft([]);
        setAnnouncement(t('editor.announce.lineDone'));
        onModeChange('select');
      }
    } else {
      onSelect(null);
    }
  };

  const startVertexDrag = (e: PointerEvent, shape: EditorShape, index: number) => {
    e.stopPropagation();
    e.preventDefault();
    if (disabled || shape.locked || mode !== 'select') return;
    if (e.altKey && shape.kind === 'polygon') {
      if (shape.points.length > minPolygonPoints) {
        onChange(shape.id, removeVertex(shape.points, index, minPolygonPoints));
        onChangeEnd?.(shape.id);
        setActiveVertex(null);
        setAnnouncement(t('editor.announce.vertexRemoved'));
      }
      return;
    }
    setActiveVertex(index);
    dragRef.current = { kind: 'vertex', id: shape.id, index, pointerId: e.pointerId };
    svgRef.current?.setPointerCapture(e.pointerId);
  };

  const startInsertDrag = (e: PointerEvent, shape: EditorShape, afterIndex: number) => {
    e.stopPropagation();
    e.preventDefault();
    if (disabled || shape.locked || mode !== 'select' || shape.points.length >= maxPolygonPoints) return;
    const a = shape.points[afterIndex]!;
    const b = shape.points[(afterIndex + 1) % shape.points.length]!;
    const next = shape.points.slice();
    next.splice(afterIndex + 1, 0, midpoint(a, b));
    onChange(shape.id, next);
    setActiveVertex(afterIndex + 1);
    dragRef.current = { kind: 'vertex', id: shape.id, index: afterIndex + 1, pointerId: e.pointerId };
    svgRef.current?.setPointerCapture(e.pointerId);
    setAnnouncement(t('editor.announce.vertexAdded'));
  };

  const startShapeDrag = (e: PointerEvent, shape: EditorShape) => {
    if (mode !== 'select' || disabled || e.button !== 0) return;
    e.stopPropagation();
    if (shape.locked) return;
    onSelect(shape.id);
    dragRef.current = { kind: 'shape', id: shape.id, start: toNorm(e), origin: shape.points, pointerId: e.pointerId };
    svgRef.current?.setPointerCapture(e.pointerId);
  };

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (drag && drag.pointerId === e.pointerId) {
      const shape = shapes.find((s) => s.id === drag.id);
      if (!shape) return;
      const p = toNorm(e);
      if (drag.kind === 'vertex') emitChange(shape.id, replaceVertex(pendingRef.current?.id === shape.id ? pendingRef.current.points : shape.points, drag.index, p));
      else emitChange(shape.id, translateWithinFrame(drag.origin, p[0] - drag.start[0], p[1] - drag.start[1]));
      return;
    }
    if (mode !== 'select') setHover(toNorm(e));
  };

  const onUp = (e: PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    dragRef.current = null;
    if (svgRef.current?.hasPointerCapture(e.pointerId)) svgRef.current.releasePointerCapture(e.pointerId);
    flushChange();
    onChangeEnd?.(drag.id);
  };

  const onDoubleClick = () => {
    if (mode === 'draw-polygon' && draft.length >= minPolygonPoints) finishPolygon(draft);
  };

  // ------------------------------------------------------------------ keyboard
  const onKeyDown = (e: KeyboardEvent<SVGSVGElement>) => {
    if (disabled) return;
    if (mode === 'draw-polygon' || mode === 'draw-line') {
      if (e.key === 'Enter' && mode === 'draw-polygon') {
        e.preventDefault();
        finishPolygon(draft);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        if (draft.length > 0) setDraft([]);
        else onModeChange('select');
        setAnnouncement(t('editor.announce.cancelled'));
      } else if (e.key === 'Backspace' && draft.length > 0) {
        e.preventDefault();
        setDraft(draft.slice(0, -1));
      }
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      if (activeVertex !== null) setActiveVertex(null);
      else onSelect(null);
      return;
    }
    if (!selected || !editable) return;
    const n = selected.points.length;
    if (e.key === '[' || e.key === ']') {
      e.preventDefault();
      const cur = activeVertex ?? (e.key === ']' ? -1 : 0);
      const next = (cur + (e.key === ']' ? 1 : -1) + n) % n;
      setActiveVertex(next);
      setAnnouncement(t('editor.announce.vertexSelected', { index: next + 1, count: n }));
      return;
    }
    if ((e.key === 'Delete' || e.key === 'Backspace') && activeVertex !== null && selected.kind === 'polygon') {
      e.preventDefault();
      if (n > minPolygonPoints) {
        onChange(selected.id, removeVertex(selected.points, activeVertex, minPolygonPoints));
        onChangeEnd?.(selected.id);
        setActiveVertex(null);
        setAnnouncement(t('editor.announce.vertexRemoved'));
      }
      return;
    }
    const step = e.shiftKey ? 0.01 : 0.002;
    const delta: Record<string, Point> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const d = delta[e.key];
    if (!d) return;
    e.preventDefault();
    if (activeVertex !== null) {
      const v = selected.points[activeVertex]!;
      onChange(selected.id, replaceVertex(selected.points, activeVertex, [clamp01(v[0] + d[0]), clamp01(v[1] + d[1])]));
    } else {
      onChange(selected.id, translateWithinFrame(selected.points, d[0], d[1]));
    }
    onChangeEnd?.(selected.id);
  };

  // ------------------------------------------------------------------ rendering
  const ordered = useMemo(() => {
    const rest = shapes.filter((s) => s.id !== selectedId);
    return selected ? [...rest, selected] : rest;
  }, [shapes, selectedId, selected]);

  const help =
    mode === 'draw-polygon' ? t('editor.help.drawPolygon') : mode === 'draw-line' ? t('editor.help.drawLine') : t('editor.help.select');

  const closable = mode === 'draw-polygon' && draft.length >= minPolygonPoints && hover !== null && distPx(hover, draft[0]!) <= CLOSE_RADIUS_PX;

  return (
    <div ref={wrapRef} className="shape-editor">
      {size.width > 0 ? (
        <svg
          ref={svgRef}
          width={W}
          height={H}
          viewBox={`0 0 ${W} ${H}`}
          className={`shape-editor__svg shape-editor__svg--${mode}`}
          tabIndex={disabled ? -1 : 0}
          role="application"
          aria-label={label}
          aria-describedby={helpId}
          onPointerDown={onBackgroundDown}
          onPointerMove={onMove}
          onPointerUp={onUp}
          onPointerCancel={onUp}
          onPointerLeave={() => setHover(null)}
          onDoubleClick={onDoubleClick}
          onKeyDown={onKeyDown}
        >
          {ordered.map((shape) =>
            shape.kind === 'line' ? (
              <LineShape
                key={shape.id}
                shape={shape}
                px={px}
                selected={shape.id === selectedId}
                interactive={mode === 'select' && !disabled}
                inLabel={t('editor.inSide')}
                onBodyDown={startShapeDrag}
                onVertexDown={startVertexDrag}
                activeVertex={shape.id === selectedId ? activeVertex : null}
              />
            ) : (
              <PolygonShape
                key={shape.id}
                shape={shape}
                px={px}
                selected={shape.id === selectedId}
                interactive={mode === 'select' && !disabled}
                onBodyDown={startShapeDrag}
                onVertexDown={startVertexDrag}
                onMidpointDown={startInsertDrag}
                activeVertex={shape.id === selectedId ? activeVertex : null}
                canInsert={shape.points.length < maxPolygonPoints}
              />
            ),
          )}
          {draft.length > 0 ? (
            <g className="shape-editor__draft" pointerEvents="none">
              <polyline
                points={[...draft, ...(hover && !closable ? [hover] : closable ? [draft[0]!] : [])].map((p) => px(p).join(',')).join(' ')}
                fill={mode === 'draw-polygon' ? 'rgba(42,120,214,0.12)' : 'none'}
                stroke="var(--editor-draft)"
                strokeWidth={2}
                strokeDasharray="6 4"
              />
              {draft.map((p, i) => {
                const [x, y] = px(p);
                return <circle key={i} cx={x} cy={y} r={i === 0 && closable ? 8 : 5} className="shape-editor__draft-point" />;
              })}
            </g>
          ) : null}
        </svg>
      ) : null}
      <p id={helpId} className="sr-only">
        {help} {t('editor.help.keyboard')}
      </p>
      <div className="sr-only" role="status" aria-live="polite">
        {announcement}
      </div>
    </div>
  );
}

interface ShapeRenderProps {
  shape: EditorShape;
  px: (p: Point) => [number, number];
  selected: boolean;
  interactive: boolean;
  activeVertex: number | null;
  onBodyDown: (e: PointerEvent, shape: EditorShape) => void;
  onVertexDown: (e: PointerEvent, shape: EditorShape, index: number) => void;
}

function ShapeLabel({ x, y, label, sublabel }: { x: number; y: number; label?: string; sublabel?: string }) {
  if (!label && !sublabel) return null;
  return (
    <text x={x} y={y} textAnchor="middle" dominantBaseline="middle" className="shape-editor__label" pointerEvents="none">
      {label}
      {sublabel ? (
        <tspan x={x} dy="1.25em" className="shape-editor__sublabel">
          {sublabel}
        </tspan>
      ) : null}
    </text>
  );
}

function PolygonShape({
  shape,
  px,
  selected,
  interactive,
  activeVertex,
  onBodyDown,
  onVertexDown,
  onMidpointDown,
  canInsert,
}: ShapeRenderProps & { onMidpointDown: (e: PointerEvent, shape: EditorShape, afterIndex: number) => void; canInsert: boolean }) {
  const pts = shape.points.map(px);
  if (pts.length < 2) return null;
  const centroid = shape.points.length >= 3 ? px(polygonCentroid(shape.points)) : pts[0]!;
  const color = shape.invalid ? 'var(--critical)' : shape.color;
  const showHandles = selected && interactive && !shape.locked;
  return (
    <g className={['shape-editor__shape', selected && 'is-selected', shape.locked && 'is-locked'].filter(Boolean).join(' ')}>
      <polygon
        points={pts.map((p) => p.join(',')).join(' ')}
        fill={color}
        fillOpacity={selected ? 0.3 : 0.16}
        stroke={color}
        strokeWidth={selected ? 2.5 : 2}
        strokeDasharray={shape.dashed ? '7 5' : undefined}
        strokeLinejoin="round"
        style={{ cursor: interactive && !shape.locked ? 'move' : 'default' }}
        pointerEvents={interactive && !shape.locked ? 'visiblePainted' : 'none'}
        onPointerDown={(e) => onBodyDown(e, shape)}
      />
      <ShapeLabel x={centroid[0]} y={centroid[1]} label={shape.label} sublabel={shape.sublabel} />
      {showHandles && canInsert
        ? pts.map((p, i) => {
            const q = pts[(i + 1) % pts.length]!;
            return (
              <circle
                key={`m${i}`}
                cx={(p[0] + q[0]) / 2}
                cy={(p[1] + q[1]) / 2}
                r={5}
                className="shape-editor__midpoint"
                style={{ stroke: color }}
                onPointerDown={(e) => onMidpointDown(e, shape, i)}
              />
            );
          })
        : null}
      {showHandles
        ? pts.map((p, i) => (
            <circle
              key={`v${i}`}
              cx={p[0]}
              cy={p[1]}
              r={activeVertex === i ? 8 : 6.5}
              className={['shape-editor__vertex', activeVertex === i && 'is-active'].filter(Boolean).join(' ')}
              style={{ stroke: color }}
              onPointerDown={(e) => onVertexDown(e, shape, i)}
            />
          ))
        : null}
    </g>
  );
}

function LineShape({
  shape,
  px,
  selected,
  interactive,
  activeVertex,
  onBodyDown,
  onVertexDown,
  inLabel,
}: ShapeRenderProps & { inLabel: string }) {
  if (shape.points.length < 2) return null;
  const a = px(shape.points[0]!);
  const b = px(shape.points[1]!);
  const color = shape.invalid ? 'var(--critical)' : shape.color;
  const m: [number, number] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  const n = lineNormal(a, b, shape.inSide ?? 'right');
  const arrowLen = 34;
  const tip: [number, number] = [m[0] + n[0] * arrowLen, m[1] + n[1] * arrowLen];
  const showHandles = selected && interactive && !shape.locked;
  return (
    <g className={['shape-editor__shape', selected && 'is-selected'].filter(Boolean).join(' ')}>
      <line x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} stroke={color} strokeWidth={selected ? 4 : 3} strokeLinecap="round" strokeDasharray={shape.dashed ? '7 5' : undefined} />
      <line
        x1={a[0]}
        y1={a[1]}
        x2={b[0]}
        y2={b[1]}
        stroke="transparent"
        strokeWidth={16}
        style={{ cursor: interactive && !shape.locked ? 'move' : 'default' }}
        pointerEvents={interactive && !shape.locked ? 'stroke' : 'none'}
        onPointerDown={(e) => onBodyDown(e, shape)}
      />
      <line x1={m[0]} y1={m[1]} x2={tip[0] - n[0] * 8} y2={tip[1] - n[1] * 8} stroke={color} strokeWidth={2.5} pointerEvents="none" />
      <polygon
        points={[tip, [tip[0] - n[0] * 11 - n[1] * 6, tip[1] - n[1] * 11 + n[0] * 6], [tip[0] - n[0] * 11 + n[1] * 6, tip[1] - n[1] * 11 - n[0] * 6]]
          .map((p) => p.join(','))
          .join(' ')}
        fill={color}
        pointerEvents="none"
      />
      <text x={tip[0] + n[0] * 12} y={tip[1] + n[1] * 12} textAnchor="middle" dominantBaseline="middle" className="shape-editor__label" pointerEvents="none">
        {inLabel}
      </text>
      <ShapeLabel x={m[0] - n[0] * 16} y={m[1] - n[1] * 16} label={shape.label} sublabel={shape.sublabel} />
      {[a, b].map((p, i) => (
        <g key={i}>
          <circle
            cx={p[0]}
            cy={p[1]}
            r={showHandles ? (activeVertex === i ? 8 : 6.5) : 4}
            className={showHandles ? ['shape-editor__vertex', activeVertex === i && 'is-active'].filter(Boolean).join(' ') : undefined}
            fill={showHandles ? undefined : color}
            style={showHandles ? { stroke: color } : undefined}
            pointerEvents={showHandles ? 'all' : 'none'}
            onPointerDown={(e) => onVertexDown(e, shape, i)}
          />
          <text x={p[0]} y={p[1] - 14} textAnchor="middle" className="shape-editor__label shape-editor__label--small" pointerEvents="none">
            {i === 0 ? 'A' : 'B'}
          </text>
        </g>
      ))}
    </g>
  );
}
