/**
 * Page smoke tests: every feature page renders inside the app providers for an owner, with a mocked
 * API (a store with one camera and zone, a dashboard, empty lists; unknown paths answer 404), without
 * throwing or logging errors.
 */
import { act, screen, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  Camera,
  CustomerReport,
  DwellZone,
  HealthOverview,
  HeatmapResponse,
  ManualCount,
  OccupancyResponse,
  PeakDaysResponse,
  Permission,
  PilotKpis,
  QueuesResponse,
  RetentionSettings,
  Store,
  StoreDashboard,
  TablesResponse,
  TrafficResponse,
  Zone,
} from '@/api/types';
import AuditLogPage from '@/features/admin/AuditLogPage';
import ChannelsPage from '@/features/admin/ChannelsPage';
import DatasetPage from '@/features/admin/DatasetPage';
import HealthPage from '@/features/admin/HealthPage';
import OrganizationPage from '@/features/admin/OrganizationPage';
import RetentionPage from '@/features/admin/RetentionPage';
import StoresPage from '@/features/admin/StoresPage';
import UsersPage from '@/features/admin/UsersPage';
import CameraDetailPage from '@/features/cameras/CameraDetailPage';
import CamerasPage from '@/features/cameras/CamerasPage';
import AskStorePage from '@/features/chat/AskStorePage';
import DashboardPage from '@/features/dashboard/DashboardPage';
import EventsPage from '@/features/events/EventsPage';
import LiveViewPage from '@/features/live/LiveViewPage';
import ComparisonPage from '@/features/reports/ComparisonPage';
import CustomerReportPage from '@/features/reports/CustomerReportPage';
import PilotKpisPage from '@/features/reports/PilotKpisPage';
import SummariesPage from '@/features/reports/SummariesPage';
import WorkforceReportPage from '@/features/reports/WorkforceReportPage';
import RuleEditorPage from '@/features/rules/RuleEditorPage';
import RulesPage from '@/features/rules/RulesPage';
import ShiftsPage from '@/features/shifts/ShiftsPage';
import ZonesPage from '@/features/zones/ZonesPage';
import i18n from '@/i18n';
import { CATALOG } from '@/test/fixtures';
import { makeMe, mockFetch, renderWithProviders, STORE_KEMANG } from '@/test/render';

const OWNER: Permission[] = [
  'org.manage',
  'users.manage',
  'stores.manage',
  'cameras.manage',
  'zones.manage',
  'shifts.manage',
  'rules.manage',
  'notifications.manage',
  'live.view',
  'events.view',
  'events.manage',
  'clips.view',
  'clips.export',
  'reports.workforce',
  'reports.workforce_individual',
  'reports.customer',
  'reports.comparison',
  'ai.chat',
  'audit.view',
  'retention.manage',
  'health.view',
  'dataset.manage',
];
const T0 = '2026-10-05T02:00:00Z';

const CAMERA: Camera = {
  id: 'cam-1',
  store_id: STORE_KEMANG.id,
  floor_id: null,
  name: 'Bar',
  stream_url_masked: 'rtsp://***@10.0.0.10/stream1',
  enabled: true,
  analysis_fps: 5,
  ptz: false,
  onvif_xaddr: null,
  status: 'online',
  input_fps: 15,
  analysis_fps_actual: 5,
  width: 1920,
  height: 1080,
  codec: 'h264',
  last_frame_at: T0,
  health_flags: [],
  privacy_masks: [],
  calibration: null,
  overlaps_with: [],
  created_at: T0,
  updated_at: T0,
};

const ZONE: Zone = {
  id: 'zone-1',
  store_id: STORE_KEMANG.id,
  camera_id: CAMERA.id,
  name: 'Bar',
  type: 'work',
  version: 2,
  points: [
    [0.1, 0.1],
    [0.5, 0.1],
    [0.5, 0.5],
    [0.1, 0.5],
  ],
  in_side: 'right',
  counting_group: null,
  capacity: 4,
  role: 'barista',
  is_table: false,
  seats: null,
  phone_exempt: false,
  color: '#10b981',
  floor_points: null,
  area_m2: null,
  active: true,
  created_at: T0,
  updated_at: T0,
};

const STORE: Store = {
  id: STORE_KEMANG.id,
  org_id: 'org-1',
  region_id: 'region-jkt',
  name: STORE_KEMANG.name,
  code: STORE_KEMANG.code,
  address: 'Jl. Kemang Raya 1',
  timezone: 'Asia/Jakarta',
  opening_hours: [{ days: [0, 1, 2, 3, 4, 5, 6], start: '07:00', end: '22:00' }],
  capacity: 40,
  occupancy_mode: 'hybrid',
  day_reset_time: '04:00',
  staff_roles: [],
  edge_status: 'online',
  camera_count: 1,
  created_at: T0,
};

const RETENTION: RetentionSettings = {
  raw_video_days: 14,
  event_clips_days: 90,
  structured_events_days: 365,
  analytics_days: 730,
  audit_log_days: 365,
  dataset_days: 365,
};

const HEALTH: HealthOverview = {
  stores: [
    {
      store_id: STORE_KEMANG.id,
      store_name: STORE_KEMANG.name,
      edge: null,
      cameras: { total: 1, online: 1, degraded: 0, offline: 0 },
      outbox_depth: 0,
      outbox_oldest_age_seconds: null,
      last_seen_at: T0,
    },
  ],
  alert_latency_p95_ms: 4200,
  ingest_lag_seconds: 2,
};

function dashboard(): StoreDashboard {
  return {
    store_id: STORE_KEMANG.id,
    as_of: new Date().toISOString(),
    edge_online: true,
    occupancy: { current: 12, capacity: 40, pct: 30, peak_today: 20, peak_today_at: T0 },
    entries_today: 120,
    exits_today: 108,
    employees_present: 4,
    customers_present: 8,
    queues: [{ zone_id: 'zone-q', zone_name: 'Kasir', length: 3, wait_seconds: 95 }],
    open_alerts: { total: 2, by_severity: { high: 1, medium: 1 } },
    staff_coverage_pct: 85,
    zones: [{ zone_id: ZONE.id, zone_name: ZONE.name, type: 'work', occupancy: 2, employees: 2, customers: 0, capacity: 4, pct: 50 }],
    cameras: { total: 1, online: 1, degraded: 0, offline: 0 },
    traffic_last_hours: [
      { ts: T0, entries: 10, exits: 8 },
      { ts: '2026-10-05T03:00:00Z', entries: 14, exits: 9 },
    ],
  };
}

const DWELL: DwellZone[] = [{ zone_id: ZONE.id, zone_name: 'Bar', zone_type: 'work', visits: 40, median_seconds: 300, p90_seconds: 900, avg_seconds: 420 }];

const CUSTOMER_REPORT: CustomerReport = {
  store_id: STORE_KEMANG.id,
  from: '2026-09-28T17:00:00Z',
  to: '2026-10-05T17:00:00Z',
  totals: { entries: 840, exits: 830, avg_daily_entries: 120, median_dwell_seconds: 1500 },
  traffic_by_hour: [
    { hour: 8, avg_entries: 12, total_entries: 84 },
    { hour: 9, avg_entries: 20, total_entries: 140 },
  ],
  dwell: DWELL,
  peak_days: [{ date: '2026-10-04', weekday: 6, entries: 160 }],
  floors: [{ floor_id: 'floor-1', name: 'Ground floor' }],
};

const TRAFFIC: TrafficResponse = {
  bucket: '1h',
  series: [{ store_id: STORE_KEMANG.id, points: [{ ts: T0, entries: 10, exits: 8, employee_entries: 1, employee_exits: 0 }] }],
  totals: [{ store_id: STORE_KEMANG.id, entries: 10, exits: 8 }],
};

const OCCUPANCY: OccupancyResponse = { points: [{ ts: T0, avg: 10, max: 14 }], peak: { value: 14, ts: T0 }, capacity: 40 };

const HEATMAP: HeatmapResponse = {
  space: 'floor',
  floor_id: 'floor-1',
  camera_id: null,
  cell_size: 0.5,
  grid_w: 4,
  grid_h: 3,
  cells: [
    { ix: 1, iy: 1, value: 120, avg_speed: 0.4 },
    { ix: 2, iy: 1, value: 60, avg_speed: null },
  ],
  max_value: 120,
  total_person_seconds: 180,
  plan_url: null,
  width_m: 2,
  height_m: 1.5,
};

const QUEUES: QueuesResponse = {
  zones: [{ zone_id: 'zone-q', zone_name: 'Kasir', points: [{ ts: T0, avg_length: 2.5, max_length: 4, avg_wait_seconds: 80 }] }],
};

const PEAK_DAYS: PeakDaysResponse = {
  days: [{ date: '2026-10-04', weekday: 6, entries: 160 }],
  weekday_avg: [{ weekday: 6, avg_entries: 150 }],
  peak_hours: [{ weekday: 6, hour: 10, avg_entries: 25 }],
};

const TABLES: TablesResponse = {
  tables: [{ zone_id: 'zone-t', zone_name: 'Meja 1', sessions: 30, avg_session_seconds: 2400, occupancy_pct: 45, turnover_per_day: 4.3 }],
};

const KPIS: PilotKpis = {
  alert_precision: 0.88,
  alert_latency_p95_ms: 4200,
  entry_count_error_pct: 3.2,
  queue_wait_change_pct: -12,
  events_total: 120,
  events_reviewed: 100,
};

const MANUAL_COUNT: ManualCount = {
  id: 'mc-1',
  store_id: STORE_KEMANG.id,
  date: '2026-10-04',
  entries: 150,
  auto_entries: 146,
  error_pct: -2.7,
  note: 'Morning count at the door',
  created_by: 'Owner',
};

const EMPTY_PAGE = { items: [], next_cursor: null };

/** More specific paths first: the mock picks the first key the request path ends with. */
function api() {
  const store = `/stores/${STORE_KEMANG.id}`;
  return mockFetch({
    '/rules/catalog': CATALOG,
    '/rules': [],
    [`${store}/dashboard`]: dashboard(),
    [`${store}/floors`]: [],
    [`${store}/edge-devices`]: [],
    [`${store}/manual-counts`]: [MANUAL_COUNT],
    [store]: STORE,
    '/stores': [STORE],
    '/regions': [],
    '/health/cameras': [],
    [`/cameras/${CAMERA.id}`]: CAMERA,
    '/cameras': [CAMERA],
    [`/zones/${ZONE.id}/versions`]: [],
    '/zones': [ZONE],
    '/zone-templates': [],
    '/shifts': [],
    '/events': EMPTY_PAGE,
    '/notification-channels': [],
    '/users': [],
    '/audit-logs': EMPTY_PAGE,
    '/retention': RETENTION,
    '/org': makeMe().org,
    '/health/overview': HEALTH,
    '/dataset/items': EMPTY_PAGE,
    '/reports/customer': CUSTOMER_REPORT,
    '/analytics/traffic': TRAFFIC,
    '/analytics/occupancy': OCCUPANCY,
    '/analytics/dwell': { zones: DWELL },
    '/analytics/heatmap': HEATMAP,
    '/analytics/queues': QUEUES,
    '/analytics/peak-days': PEAK_DAYS,
    '/analytics/tables': TABLES,
    '/analytics/kpis': KPIS,
  });
}

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = 0;
  binaryType = 'blob';
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {}
  send() {}
  close() {
    this.readyState = 3;
  }
}

class FakeResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

/** Lets React commit the renders that follow the last response. */
async function settle() {
  await act(async () => {
    await new Promise((resolve) => window.setTimeout(resolve, 30));
  });
}

/** An untranslated key such as `zones.editor.title` rendered as text. */
const RAW_KEY = /\b[a-z]+\.[a-z]+\.[a-zA-Z_.]+\b/;
const TEXT_ATTRIBUTES = ['aria-label', 'placeholder', 'title', 'alt'];

/** Rendered strings (text nodes and accessible attributes) that look like translation keys. */
function untranslated(): string[] {
  const found: string[] = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent ?? '';
    if (RAW_KEY.test(text)) found.push(text);
  }
  for (const el of Array.from(document.body.querySelectorAll('*'))) {
    for (const attr of TEXT_ATTRIBUTES) {
      const value = el.getAttribute(attr);
      if (value && RAW_KEY.test(value)) found.push(`${attr}=${value}`);
    }
  }
  return found;
}

interface PageCase {
  name: string;
  path: string;
  url: string;
  element: ReactElement;
  /** Text that only appears once the mocked data rendered (per language when translated). */
  text?: string | Record<'en' | 'id', string>;
}

const PAGES: PageCase[] = [
  { name: 'dashboard', path: '/dashboard', url: '/dashboard', element: <DashboardPage />, text: 'Kasir' },
  { name: 'live view', path: '/live', url: '/live', element: <LiveViewPage /> },
  { name: 'events', path: '/events', url: '/events?status=new', element: <EventsPage /> },
  { name: 'cameras', path: '/cameras', url: '/cameras', element: <CamerasPage /> },
  { name: 'camera overview', path: '/cameras/:cameraId', url: '/cameras/cam-1', element: <CameraDetailPage />, text: 'rtsp://***@10.0.0.10/stream1' },
  { name: 'camera privacy masks', path: '/cameras/:cameraId', url: '/cameras/cam-1?tab=privacy', element: <CameraDetailPage /> },
  { name: 'camera calibration', path: '/cameras/:cameraId', url: '/cameras/cam-1?tab=calibration', element: <CameraDetailPage /> },
  { name: 'camera health', path: '/cameras/:cameraId', url: '/cameras/cam-1?tab=health', element: <CameraDetailPage /> },
  { name: 'zones', path: '/zones', url: '/zones', element: <ZonesPage />, text: 'Bar' },
  { name: 'shifts', path: '/shifts', url: '/shifts', element: <ShiftsPage /> },
  { name: 'rules', path: '/rules', url: '/rules', element: <RulesPage /> },
  { name: 'new rule', path: '/rules/new', url: '/rules/new', element: <RuleEditorPage /> },
  { name: 'rule from template', path: '/rules/new', url: '/rules/new?template=employee_phone_use', element: <RuleEditorPage /> },
  { name: 'workforce report', path: '/reports/workforce', url: '/reports/workforce', element: <WorkforceReportPage /> },
  { name: 'customer report', path: '/reports/customer', url: '/reports/customer', element: <CustomerReportPage />, text: 'Meja 1' },
  { name: 'comparison', path: '/reports/comparison', url: '/reports/comparison', element: <ComparisonPage /> },
  { name: 'summaries', path: '/reports/summaries', url: '/reports/summaries', element: <SummariesPage /> },
  { name: 'pilot KPIs', path: '/reports/kpis', url: '/reports/kpis', element: <PilotKpisPage />, text: 'Morning count at the door' },
  { name: 'ask the store', path: '/ask', url: '/ask', element: <AskStorePage /> },
  { name: 'users', path: '/admin/users', url: '/admin/users', element: <UsersPage /> },
  { name: 'audit log', path: '/admin/audit', url: '/admin/audit', element: <AuditLogPage /> },
  { name: 'retention', path: '/admin/retention', url: '/admin/retention', element: <RetentionPage />, text: { en: 'Raw video (on the edge box)', id: 'Video mentah (di perangkat edge)' } },
  { name: 'organization', path: '/admin/organization', url: '/admin/organization', element: <OrganizationPage /> },
  { name: 'channels', path: '/admin/channels', url: '/admin/channels', element: <ChannelsPage /> },
  { name: 'stores', path: '/admin/stores', url: '/admin/stores', element: <StoresPage />, text: 'JKT-KMG' },
  { name: 'system health', path: '/admin/health', url: '/admin/health', element: <HealthPage />, text: 'Kopi Senja - Kemang' },
  { name: 'dataset', path: '/admin/dataset', url: '/admin/dataset', element: <DatasetPage /> },
];

describe.each(['en', 'id'] as const)('feature pages (%s)', (lang) => {
  const me = makeMe({ orgPermissions: OWNER, storePermissions: { [STORE_KEMANG.id]: OWNER }, locale: lang });
  let errors: unknown[][];
  const onWindowError = (event: ErrorEvent) => {
    errors.push([event.error ?? event.message]);
  };

  beforeEach(async () => {
    errors = [];
    vi.spyOn(console, 'error').mockImplementation((...args: unknown[]) => {
      errors.push(args);
    });
    vi.stubGlobal('fetch', api());
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    window.addEventListener('error', onWindowError);
    window.localStorage.clear();
    await i18n.changeLanguage(lang);
  });

  afterEach(() => {
    window.removeEventListener('error', onWindowError);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it.each(PAGES)('$name renders without errors', async ({ path, url, element, text }) => {
    const { queryClient } = renderWithProviders(
      <Routes>
        <Route path={path} element={element} />
      </Routes>,
      { me, route: url },
    );
    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument();
    const marker = typeof text === 'string' ? text : text?.[lang];
    if (marker) expect((await screen.findAllByText(marker)).length).toBeGreaterThan(0);
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    await settle();
    expect(document.documentElement.lang).toBe(lang);
    expect(untranslated()).toEqual([]);
    expect(errors).toEqual([]);
  });
});
