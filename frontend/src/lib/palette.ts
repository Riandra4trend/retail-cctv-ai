/**
 * Colour roles for charts and overlays. Chart colours are CSS custom properties (defined in
 * `styles/tokens.css` for light and dark themes) so charts follow the theme automatically.
 * Categorical slots are assigned in a fixed order and never cycled; status colours are reserved
 * for state and always paired with an icon or text label.
 */
import type { ActivityState, PersonRole, Severity } from '@/contracts';

/** Categorical series slots 1..8 (fixed order, validated for colour-vision deficiencies). */
export const SERIES = [
  'var(--series-1)',
  'var(--series-2)',
  'var(--series-3)',
  'var(--series-4)',
  'var(--series-5)',
  'var(--series-6)',
  'var(--series-7)',
  'var(--series-8)',
] as const;

export const CHART = {
  grid: 'var(--chart-grid)',
  axis: 'var(--chart-axis)',
  text: 'var(--chart-text)',
  surface: 'var(--surface)',
  /** Single-series default (sequential blue). */
  primary: 'var(--series-1)',
  muted: 'var(--chart-muted)',
} as const;

/**
 * Employee activity states map to the 8 categorical slots in a fixed order; customer-only
 * states reuse slots in a separate context (never shown together with employee states).
 */
export const STATE_COLORS: Record<ActivityState, string> = {
  working: 'var(--series-3)',
  walking: 'var(--series-1)',
  standing: 'var(--series-7)',
  sitting: 'var(--series-5)',
  idle: 'var(--series-4)',
  eating: 'var(--series-6)',
  using_phone: 'var(--series-2)',
  outside_zone: 'var(--series-8)',
  queueing: 'var(--series-4)',
  drinking: 'var(--series-6)',
  carrying_food: 'var(--series-5)',
  carrying_drink: 'var(--series-7)',
  unknown: 'var(--chart-muted)',
};

/** Order used for stacked workforce charts and legends. */
export const EMPLOYEE_STATE_ORDER: readonly ActivityState[] = [
  'working',
  'walking',
  'standing',
  'sitting',
  'idle',
  'eating',
  'using_phone',
  'outside_zone',
  'unknown',
];

/** Live overlay box colours by role (paired with a text label on every box). */
export const ROLE_COLORS: Record<PersonRole, string> = {
  employee: '#1baf7a',
  customer: '#3987e5',
  unknown: '#9a988f',
};

export const SEVERITY_TONE: Record<Severity, 'critical' | 'serious' | 'warning' | 'info'> = {
  critical: 'critical',
  high: 'serious',
  medium: 'warning',
  low: 'info',
};

/** Sequential heat scale (light -> dark blue -> orange -> red), stops for canvas gradients. */
export const HEAT_STOPS: readonly [number, string][] = [
  [0, 'rgba(57, 135, 229, 0)'],
  [0.15, 'rgba(57, 135, 229, 0.55)'],
  [0.4, 'rgba(27, 175, 122, 0.75)'],
  [0.65, 'rgba(237, 161, 0, 0.85)'],
  [0.85, 'rgba(235, 104, 52, 0.9)'],
  [1, 'rgba(208, 59, 59, 0.95)'],
];

/** Interpolates the heat scale at t in [0, 1] and returns [r, g, b, a(0..1)]. */
export function heatColor(t: number): [number, number, number, number] {
  const x = Math.min(1, Math.max(0, t));
  const parse = (c: string) => c.match(/[\d.]+/g)!.map(Number) as [number, number, number, number];
  for (let i = 1; i < HEAT_STOPS.length; i += 1) {
    const [p1, c1] = HEAT_STOPS[i - 1]!;
    const [p2, c2] = HEAT_STOPS[i]!;
    if (x <= p2) {
      const f = (x - p1) / (p2 - p1 || 1);
      const a = parse(c1);
      const b = parse(c2);
      return [0, 1, 2, 3].map((k) => a[k]! + (b[k]! - a[k]!) * f) as [number, number, number, number];
    }
  }
  return parse(HEAT_STOPS[HEAT_STOPS.length - 1]![1]);
}

/** Readable text colour (#000/#fff) on top of a hex background. */
export function contrastText(hex: string): string {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return '#ffffff';
  const n = parseInt(m[1]!, 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  const lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  return lum > 0.6 ? '#0b0b0b' : '#ffffff';
}

/** Default zone colours by type (zones carry their own `color`; these seed new zones). */
export const ZONE_TYPE_COLORS: Record<string, string> = {
  work: '#10b981',
  counter: '#14b8a6',
  queue: '#f59e0b',
  seating: '#8b5cf6',
  entrance_line: '#0ea5e9',
  staff_only: '#ef4444',
  restricted: '#dc2626',
  break_room: '#64748b',
  device: '#6366f1',
};
