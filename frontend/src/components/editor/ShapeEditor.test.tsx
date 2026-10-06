import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Point } from '@/contracts';
import i18n from '@/i18n';
import { ShapeEditor, type EditorMode, type EditorShape } from './ShapeEditor';

const W = 1000;
const H = 500;

beforeEach(async () => {
  await i18n.changeLanguage('en');
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    x: 0,
    y: 0,
    left: 0,
    top: 0,
    right: W,
    bottom: H,
    width: W,
    height: H,
    toJSON: () => ({}),
  } as DOMRect);
  Object.assign(Element.prototype, {
    setPointerCapture: vi.fn(),
    releasePointerCapture: vi.fn(),
    hasPointerCapture: vi.fn(() => false),
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

function Harness({
  initialMode = 'select',
  shapes = [],
  selectedId = null,
  onCreate,
  onChange,
}: {
  initialMode?: EditorMode;
  shapes?: EditorShape[];
  selectedId?: string | null;
  onCreate?: (kind: 'polygon' | 'line', points: Point[]) => void;
  onChange?: (id: string, points: Point[]) => void;
}) {
  const [mode, setMode] = useState<EditorMode>(initialMode);
  const [selected, setSelected] = useState<string | null>(selectedId);
  return (
    <div>
      <span data-testid="mode">{mode}</span>
      <ShapeEditor
        shapes={shapes}
        selectedId={selected}
        onSelect={setSelected}
        onChange={onChange ?? (() => undefined)}
        mode={mode}
        onModeChange={setMode}
        onCreate={onCreate ?? (() => undefined)}
        label="Zone editor"
      />
    </div>
  );
}

const click = (el: Element, x: number, y: number) => fireEvent.pointerDown(el, { clientX: x, clientY: y, button: 0, pointerId: 1 });

describe('ShapeEditor', () => {
  it('draws a polygon and finishes with Enter', () => {
    const onCreate = vi.fn();
    render(<Harness initialMode="draw-polygon" onCreate={onCreate} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    click(svg, 100, 100);
    click(svg, 400, 100);
    click(svg, 400, 300);
    fireEvent.keyDown(svg, { key: 'Enter' });
    expect(onCreate).toHaveBeenCalledWith('polygon', [
      [0.1, 0.2],
      [0.4, 0.2],
      [0.4, 0.6],
    ]);
    expect(screen.getByTestId('mode')).toHaveTextContent('select');
  });

  it('closes the polygon when the first point is clicked again', () => {
    const onCreate = vi.fn();
    render(<Harness initialMode="draw-polygon" onCreate={onCreate} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    click(svg, 100, 100);
    click(svg, 400, 100);
    click(svg, 400, 300);
    click(svg, 104, 103);
    expect(onCreate).toHaveBeenCalledTimes(1);
    expect(onCreate.mock.calls[0]![1]).toHaveLength(3);
  });

  it('ignores duplicate clicks (double-click) and does not finish with too few points', () => {
    const onCreate = vi.fn();
    render(<Harness initialMode="draw-polygon" onCreate={onCreate} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    click(svg, 100, 100);
    click(svg, 101, 101);
    click(svg, 400, 100);
    fireEvent.keyDown(svg, { key: 'Enter' });
    expect(onCreate).not.toHaveBeenCalled();
    fireEvent.keyDown(svg, { key: 'Escape' });
    fireEvent.keyDown(svg, { key: 'Escape' });
    expect(screen.getByTestId('mode')).toHaveTextContent('select');
  });

  it('draws a counting line with two clicks', () => {
    const onCreate = vi.fn();
    render(<Harness initialMode="draw-line" onCreate={onCreate} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    click(svg, 100, 250);
    click(svg, 900, 250);
    expect(onCreate).toHaveBeenCalledWith('line', [
      [0.1, 0.5],
      [0.9, 0.5],
    ]);
  });

  const square: EditorShape = {
    id: 'z1',
    kind: 'polygon',
    color: '#10b981',
    label: 'Bar',
    points: [
      [0.2, 0.2],
      [0.6, 0.2],
      [0.6, 0.6],
      [0.2, 0.6],
    ],
  };

  it('nudges the selected vertex with the keyboard', () => {
    const onChange = vi.fn();
    render(<Harness shapes={[square]} selectedId="z1" onChange={onChange} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    fireEvent.keyDown(svg, { key: ']' });
    fireEvent.keyDown(svg, { key: 'ArrowRight' });
    const [id, points] = onChange.mock.calls[0] as [string, Point[]];
    expect(id).toBe('z1');
    expect(points[0]![0]).toBeCloseTo(0.202);
    expect(points[0]![1]).toBeCloseTo(0.2);
    expect(points[1]).toEqual([0.6, 0.2]);
  });

  it('moves the whole shape when no vertex is selected (Shift = bigger step)', () => {
    const onChange = vi.fn();
    render(<Harness shapes={[square]} selectedId="z1" onChange={onChange} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    fireEvent.keyDown(svg, { key: 'ArrowDown', shiftKey: true });
    const points = onChange.mock.calls[0]![1] as Point[];
    points.forEach((p, i) => expect(p[1]).toBeCloseTo(square.points[i]![1] + 0.01));
  });

  it('deletes the selected vertex but keeps at least three', () => {
    const onChange = vi.fn();
    const { rerender } = render(<Harness shapes={[square]} selectedId="z1" onChange={onChange} />);
    const svg = screen.getByRole('application', { name: 'Zone editor' });
    fireEvent.keyDown(svg, { key: ']' });
    fireEvent.keyDown(svg, { key: 'Delete' });
    expect((onChange.mock.calls[0]![1] as Point[]).length).toBe(3);

    onChange.mockClear();
    const triangle: EditorShape = { ...square, id: 'z2', points: square.points.slice(0, 3) };
    rerender(<Harness shapes={[triangle]} selectedId="z2" onChange={onChange} />);
    fireEvent.keyDown(svg, { key: ']' });
    fireEvent.keyDown(svg, { key: 'Delete' });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('renders labels and the in-side arrow for lines', () => {
    const line: EditorShape = { id: 'l1', kind: 'line', color: '#0ea5e9', label: 'Main entrance', inSide: 'right', points: [[0.1, 0.5], [0.9, 0.5]] };
    render(<Harness shapes={[line, square]} />);
    expect(screen.getByText('Main entrance')).toBeInTheDocument();
    expect(screen.getByText('IN')).toBeInTheDocument();
    expect(screen.getByText('Bar')).toBeInTheDocument();
  });
});
