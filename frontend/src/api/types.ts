/**
 * Types for the REST & WebSocket API v1: the binding contract in `docs/api.md`.
 * Field names are kept exactly as specified; optional response fields are `T | null`.
 */
import type {
  ActivityState,
  AlertChannel,
  CameraHealthFlag,
  CameraStatus,
  DeviceHealth,
  DiscoveredCamera,
  EventStatus,
  MediaStatus,
  MetricSpecDict,
  OccupancyMode,
  Operator,
  ProbeResult,
  RuleSpec,
  RuleSubject,
  RuleTemplateDict,
  ScheduleMode,
  Severity,
  TimeWindow,
  ZoneType,
} from '@/contracts';

export type {
  ActivityState,
  AlertChannel,
  CameraHealthFlag,
  CameraStatus,
  DeviceHealth,
  DiscoveredCamera,
  EventStatus,
  MediaStatus,
  MetricSpecDict,
  OccupancyMode,
  ProbeResult,
  RuleSpec,
  RuleTemplateDict,
  Severity,
  TimeWindow,
  ZoneType,
};

export type UUID = string;
/** ISO-8601 UTC with `Z` */
export type ISODate = string;
/** `"HH:MM"` */
export type LocalTime = string;
/** `"YYYY-MM-DD"` */
export type LocalDate = string;
export type Locale = 'id' | 'en';

// ---------------------------------------------------------------------------------------------
// 0. Conventions
// ---------------------------------------------------------------------------------------------

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface ApiErrorBody {
  error: { code: string; message: string; details: unknown; request_id?: string | null };
}

/** `details` of a 422 `validation_error`. */
export interface ValidationIssue {
  loc: (string | number)[];
  msg: string;
}

export type Bucket = '15m' | '1h' | '1d';

export interface TimeRangeQuery {
  from?: ISODate;
  to?: ISODate;
}

export interface CursorQuery {
  limit?: number;
  cursor?: string | null;
}

// ---------------------------------------------------------------------------------------------
// 1. Roles and permissions
// ---------------------------------------------------------------------------------------------

export const ROLES = ['owner', 'area_manager', 'store_manager', 'hr_viewer', 'analyst', 'admin'] as const;
export type Role = (typeof ROLES)[number];

export const SCOPE_TYPES = ['org', 'region', 'store'] as const;
export type ScopeType = (typeof SCOPE_TYPES)[number];

export const PERMISSIONS = [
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
] as const;
export type Permission = (typeof PERMISSIONS)[number];

// ---------------------------------------------------------------------------------------------
// 2. Auth & identity
// ---------------------------------------------------------------------------------------------

export interface AuthConfig {
  mode: 'oidc' | 'dev';
  issuer: string | null;
  client_id: string | null;
  audience: string | null;
}

export interface DevLoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_in: number;
}

export interface User {
  id: UUID;
  email: string;
  name: string;
  locale: Locale;
  is_active: boolean;
  created_at: ISODate;
  last_login_at: ISODate | null;
}

export interface RoleAssignment {
  id: UUID;
  role: Role;
  scope_type: ScopeType;
  scope_id: UUID;
  scope_name: string;
}

export interface StoreSummary {
  id: UUID;
  name: string;
  code: string;
  region_id: UUID | null;
  timezone: string;
}

export interface Me {
  user: User;
  org: Organization;
  assignments: RoleAssignment[];
  /** permissions granted at org scope */
  org_permissions: Permission[];
  /** effective permissions per accessible store */
  store_permissions: Record<UUID, Permission[]>;
  /** accessible stores, sorted by name */
  stores: StoreSummary[];
}

export interface MeUpdate {
  name?: string;
  locale?: Locale;
}

// ---------------------------------------------------------------------------------------------
// 3. Organization, regions, stores, floors, edge devices
// ---------------------------------------------------------------------------------------------

export interface OrgSettings {
  hr_individual_reports: boolean;
  default_timezone: string;
  staff_roles: string[];
  gemini_enabled: boolean;
  /** informational; frames are never sent on any tier */
  gemini_paid_tier: boolean;
  summary_local_time: LocalTime;
  /** 0=Mon..6=Sun */
  weekly_summary_day: number;
}

export interface Organization {
  id: UUID;
  name: string;
  default_locale: Locale;
  settings: OrgSettings;
}

export interface OrgUpdate {
  name?: string;
  default_locale?: Locale;
  settings?: Partial<OrgSettings>;
}

export interface Region {
  id: UUID;
  name: string;
  store_count: number;
}

export type EdgeStatus = 'online' | 'offline' | 'never';

export interface Store {
  id: UUID;
  org_id: UUID;
  region_id: UUID | null;
  name: string;
  code: string;
  address: string | null;
  timezone: string;
  opening_hours: TimeWindow[];
  capacity: number | null;
  occupancy_mode: OccupancyMode;
  day_reset_time: LocalTime;
  /** empty = inherit org staff_roles */
  staff_roles: string[];
  edge_status: EdgeStatus;
  camera_count: number;
  created_at: ISODate;
}

export interface StoreCreate {
  name: string;
  code: string;
  region_id?: UUID | null;
  address?: string | null;
  timezone?: string;
  opening_hours?: TimeWindow[];
  capacity?: number | null;
  occupancy_mode?: OccupancyMode;
  day_reset_time?: LocalTime;
  staff_roles?: string[];
}
export type StoreUpdate = Partial<StoreCreate>;

export interface Floor {
  id: UUID;
  store_id: UUID;
  name: string;
  level: number;
  width_m: number;
  height_m: number;
  /** signed media URL (valid 1 h) or null if no plan uploaded */
  plan_url: string | null;
  plan_width_px: number | null;
  plan_height_px: number | null;
}

export interface FloorCreate {
  name: string;
  level?: number;
  width_m: number;
  height_m: number;
}
export type FloorUpdate = Partial<FloorCreate>;

export interface EdgeDevice {
  id: UUID;
  store_id: UUID;
  name: string;
  device_id: string;
  status: EdgeStatus;
  last_seen_at: ISODate | null;
  version: string | null;
  config_version: string | null;
  health: DeviceHealth | null;
  created_at: ISODate;
}

/** Returned once on create / rotate. */
export type EdgeDeviceWithToken = EdgeDevice & { token: string };

// ---------------------------------------------------------------------------------------------
// 4. Cameras
// ---------------------------------------------------------------------------------------------

export interface Calibration {
  floor_id: UUID;
  image_points: [number, number][];
  /** floor points in metres */
  floor_points: [number, number][];
  /** 3x3 normalized image -> floor metres */
  homography: number[][];
  rmse_m: number;
  point_errors_m: number[];
  warnings: string[];
  /** null for previews */
  calibrated_at: ISODate | null;
  calibrated_by: string | null;
}

export interface CalibrationInput {
  floor_id: UUID;
  image_points: [number, number][];
  floor_points: [number, number][];
}

export interface Camera {
  id: UUID;
  store_id: UUID;
  floor_id: UUID | null;
  name: string;
  /** credentials replaced by "***" */
  stream_url_masked: string;
  enabled: boolean;
  analysis_fps: number;
  ptz: boolean;
  onvif_xaddr: string | null;
  status: CameraStatus;
  input_fps: number | null;
  analysis_fps_actual: number | null;
  width: number | null;
  height: number | null;
  codec: string | null;
  last_frame_at: ISODate | null;
  health_flags: CameraHealthFlag[];
  /** normalized polygons */
  privacy_masks: [number, number][][];
  calibration: Calibration | null;
  overlaps_with: UUID[];
  created_at: ISODate;
  updated_at: ISODate;
}

export interface CameraCreate {
  store_id: UUID;
  name: string;
  stream_url: string;
  floor_id?: UUID | null;
  enabled?: boolean;
  analysis_fps?: number;
  ptz?: boolean;
  onvif_xaddr?: string | null;
}

export type CameraUpdate = Partial<Omit<CameraCreate, 'store_id'>> & { overlaps_with?: UUID[] };

export interface DiscoverRequest {
  timeout_seconds?: number;
  username?: string;
  password?: string;
}

export interface SnapshotQuery {
  masked?: boolean;
  width?: number;
}

// ---------------------------------------------------------------------------------------------
// 5. Zones and shifts
// ---------------------------------------------------------------------------------------------

export interface Zone {
  id: UUID;
  store_id: UUID;
  camera_id: UUID;
  name: string;
  type: ZoneType;
  version: number;
  /** polygon, or [A, B] for entrance_line (normalized) */
  points: [number, number][];
  in_side: 'left' | 'right';
  counting_group: string | null;
  capacity: number | null;
  role: string | null;
  is_table: boolean;
  seats: number | null;
  phone_exempt: boolean;
  /** "#RRGGBB" */
  color: string;
  floor_points: [number, number][] | null;
  area_m2: number | null;
  active: boolean;
  created_at: ISODate;
  updated_at: ISODate;
}

export interface ZoneCreate {
  camera_id: UUID;
  name: string;
  type: ZoneType;
  points: [number, number][];
  in_side?: 'left' | 'right';
  counting_group?: string | null;
  capacity?: number | null;
  role?: string | null;
  is_table?: boolean;
  seats?: number | null;
  phone_exempt?: boolean;
  color?: string;
}

/** Changing points/type/in_side creates a new version. */
export type ZoneUpdate = Partial<Omit<ZoneCreate, 'camera_id'>>;

export interface ZoneVersion {
  version: number;
  points: [number, number][];
  valid_from: ISODate;
  valid_to: ISODate | null;
  created_by: string | null;
}

export type ZoneTemplateItem = Omit<ZoneCreate, 'camera_id'>;

export interface ZoneTemplate {
  id: UUID;
  name: string;
  source_camera_id: UUID | null;
  zones: ZoneTemplateItem[];
  created_at: ISODate;
}

export interface ZonesQuery {
  store_id?: UUID;
  camera_id?: UUID;
  include_inactive?: boolean;
}

export interface ShiftBreak {
  start: LocalTime;
  end: LocalTime;
}

export interface Shift {
  id: UUID;
  store_id: UUID;
  name: string;
  role: string;
  zone_ids: UUID[];
  days: number[];
  start: LocalTime;
  end: LocalTime;
  breaks: ShiftBreak[];
  required_staff: number;
  active: boolean;
}

export type ShiftCreate = Omit<Shift, 'id' | 'active'> & { active?: boolean };
export type ShiftUpdate = Partial<ShiftCreate>;

// ---------------------------------------------------------------------------------------------
// 6. Rules
// ---------------------------------------------------------------------------------------------

export interface Rule extends RuleSpec {
  id: UUID;
  org_id: UUID;
  /** null = applies to all stores in scope.store_ids / org */
  store_id: UUID | null;
  version: number;
  created_at: ISODate;
  updated_at: ISODate;
  created_by: string | null;
  /** describe_rule() in the request locale */
  description_text: string;
  stats: { events_7d: number; precision_30d: number | null };
}

export interface RuleCatalog {
  subjects: RuleSubject[];
  operators: { value: Operator; label_en: string; label_id: string }[];
  metrics: MetricSpecDict[];
  templates: RuleTemplateDict[];
  channels: AlertChannel[];
  schedule_modes: ScheduleMode[];
  zone_types: ZoneType[];
  /** e.g. { outside_food: false } */
  feature_flags: Record<string, boolean>;
}

export type RuleCreate = RuleSpec & { store_id: UUID | null };
export type RuleUpdate = Partial<RuleSpec>;

export interface RuleValidateResponse {
  valid: boolean;
  errors: string[];
  description: string | null;
}

export interface RuleFromTextRequest {
  text: string;
  store_id: UUID;
  locale?: Locale;
}

export interface RuleFromTextResponse {
  rule: RuleSpec | null;
  description: string | null;
  source: 'gemini' | 'fallback';
  warnings: string[];
}

// ---------------------------------------------------------------------------------------------
// 7. Events, alerts, notifications
// ---------------------------------------------------------------------------------------------

export type SubjectRole = 'employee' | 'customer' | 'unknown';

export interface Event {
  id: UUID;
  store_id: UUID;
  store_name: string;
  camera_id: UUID | null;
  camera_name: string | null;
  zone_id: UUID | null;
  zone_name: string | null;
  zone_version: number | null;
  rule_id: UUID | null;
  rule_name: string | null;
  type: string;
  /** localized */
  title: string;
  severity: Severity;
  status: EventStatus;
  subject: string;
  subject_role: SubjectRole | null;
  track_id: string | null;
  person_id: string | null;
  started_at: ISODate;
  triggered_at: ISODate;
  ended_at: ISODate | null;
  duration_seconds: number | null;
  confidence: number;
  value: boolean | number | string | null;
  threshold: boolean | number | string | string[] | null;
  peak_value: number | null;
  bbox: [number, number, number, number] | null;
  clip_status: MediaStatus;
  snapshot_status: MediaStatus;
  attributes: Record<string, unknown>;
  received_at: ISODate;
  acknowledged_at: ISODate | null;
  acknowledged_by: string | null;
  resolved_at: ISODate | null;
  resolved_by: string | null;
  false_positive_reason: string | null;
  comment_count: number;
}

export interface EventComment {
  id: UUID;
  event_id: UUID;
  user_id: UUID;
  user_name: string;
  body: string;
  created_at: ISODate;
}

export interface EventHistoryItem {
  at: ISODate;
  user_name: string | null;
  from_status: EventStatus | null;
  to_status: EventStatus;
  note: string | null;
}

export type DeliveryChannel = 'in_app' | 'telegram' | 'whatsapp' | 'email' | 'webhook';
export type DeliveryStatus = 'pending' | 'sent' | 'failed' | 'retrying' | 'skipped';

export interface AlertDelivery {
  id: UUID;
  event_id: UUID;
  kind: 'opened' | 'resolved';
  channel: DeliveryChannel;
  target_masked: string | null;
  status: DeliveryStatus;
  attempts: number;
  last_error: string | null;
  sent_at: ISODate | null;
  latency_ms: number | null;
  created_at: ISODate;
}

export interface EventDetail extends Event {
  comments: EventComment[];
  alerts: AlertDelivery[];
  history: EventHistoryItem[];
}

export interface SignedUrl {
  url: string;
  expires_at: ISODate;
}

export interface EventStats {
  total: number;
  by_status: Record<EventStatus, number>;
  by_type: Record<string, number>;
  by_severity: Record<string, number>;
  reviewed: number;
  false_positives: number;
  /** (resolved) / (resolved + false_positive), ratio 0..1 */
  precision: number | null;
  mean_ack_seconds: number | null;
  alert_latency_p95_ms: number | null;
}

export interface Notification {
  id: UUID;
  event_id: UUID | null;
  store_id: UUID | null;
  title: string;
  body: string;
  severity: string;
  created_at: ISODate;
  read_at: ISODate | null;
}

export interface EventFilters {
  store_ids?: UUID[];
  camera_id?: UUID;
  zone_id?: UUID;
  type?: string[];
  severity?: Severity[];
  status?: EventStatus[];
  from?: ISODate;
  to?: ISODate;
  /** title / zone / camera text */
  q?: string;
}

export interface EventTransitionRequest {
  to: EventStatus;
  comment?: string;
  false_positive_reason?: string;
}

export type MediaKind = 'clip' | 'snapshot';

export interface TrackLabelRequest {
  store_id: UUID;
  camera_id: UUID;
  track_id: string;
  role: 'employee' | 'customer';
  event_id?: UUID;
}

export interface TrackLabelResponse {
  applied_on_edge: boolean;
  dataset_item_id: UUID;
}

export interface NotificationsQuery extends CursorQuery {
  unread_only?: boolean;
}

// ---------------------------------------------------------------------------------------------
// 8. Live view and dashboard
// ---------------------------------------------------------------------------------------------

export type LiveStatusState = 'connecting' | 'live' | 'edge_offline' | 'camera_offline' | 'error';

export interface LiveStatusMessage {
  type: 'status';
  state: LiveStatusState;
  message: string | null;
}

export interface LiveSettingsMessage {
  type: 'settings';
  fps?: number;
  width?: number;
}

export interface DashboardZone {
  zone_id: UUID;
  zone_name: string;
  type: ZoneType;
  occupancy: number;
  employees: number;
  customers: number;
  capacity: number | null;
  pct: number | null;
}

export interface StoreDashboard {
  store_id: UUID;
  as_of: ISODate;
  edge_online: boolean;
  occupancy: {
    current: number;
    capacity: number | null;
    /** percent 0..100 of capacity */
    pct: number | null;
    peak_today: number;
    peak_today_at: ISODate | null;
  };
  entries_today: number;
  exits_today: number;
  employees_present: number;
  customers_present: number;
  queues: { zone_id: UUID; zone_name: string; length: number; wait_seconds: number | null }[];
  open_alerts: { total: number; by_severity: Record<string, number> };
  /** across work zones with an active shift, percent 0..100 */
  staff_coverage_pct: number | null;
  zones: DashboardZone[];
  cameras: { total: number; online: number; degraded: number; offline: number };
  /** last 12 hourly buckets */
  traffic_last_hours: { ts: ISODate; entries: number; exits: number }[];
}

export interface CameraStatusUpdate {
  camera_id: UUID;
  store_id: UUID;
  status: CameraStatus;
  health_flags: CameraHealthFlag[];
  last_frame_at: ISODate | null;
}

/** Messages on the realtime WebSocket `/ws`. */
export type RealtimeServerMessage =
  | { type: 'notification'; data: Notification }
  | { type: 'event'; data: Event }
  | { type: 'dashboard'; store_id: UUID; data: StoreDashboard }
  | { type: 'camera_status'; data: CameraStatusUpdate }
  | { type: 'pong' };

export type RealtimeClientMessage = { type: 'subscribe'; store_ids: UUID[] } | { type: 'ping' };

// ---------------------------------------------------------------------------------------------
// 9. Analytics
// ---------------------------------------------------------------------------------------------

export interface TrafficPoint {
  ts: ISODate;
  entries: number;
  exits: number;
  employee_entries: number;
  employee_exits: number;
}

export interface TrafficResponse {
  bucket: Bucket;
  series: { store_id: UUID; points: TrafficPoint[] }[];
  totals: { store_id: UUID; entries: number; exits: number }[];
}

export interface OccupancyResponse {
  points: { ts: ISODate; avg: number; max: number }[];
  peak: { value: number; ts: ISODate } | null;
  capacity: number | null;
}

export interface DwellZone {
  zone_id: UUID;
  zone_name: string;
  zone_type: ZoneType;
  visits: number;
  median_seconds: number | null;
  p90_seconds: number | null;
  avg_seconds: number | null;
}

export interface DwellResponse {
  zones: DwellZone[];
}

export type HeatmapRole = 'customer' | 'employee' | 'all';

export interface HeatmapResponse {
  space: 'floor' | 'image';
  floor_id: UUID | null;
  camera_id: UUID | null;
  /** metres (floor) or fraction of the frame (image) */
  cell_size: number;
  grid_w: number;
  grid_h: number;
  cells: { ix: number; iy: number; value: number; avg_speed: number | null }[];
  max_value: number;
  total_person_seconds: number;
  plan_url: string | null;
  width_m: number | null;
  height_m: number | null;
}

export interface QueuesResponse {
  zones: {
    zone_id: UUID;
    zone_name: string;
    points: { ts: ISODate; avg_length: number; max_length: number; avg_wait_seconds: number | null }[];
  }[];
}

export interface PeakDaysResponse {
  days: { date: LocalDate; weekday: number; entries: number }[];
  weekday_avg: { weekday: number; avg_entries: number }[];
  peak_hours: { weekday: number; hour: number; avg_entries: number }[];
}

export interface TablesResponse {
  tables: {
    zone_id: UUID;
    zone_name: string;
    sessions: number;
    avg_session_seconds: number | null;
    occupancy_pct: number | null;
    turnover_per_day: number | null;
  }[];
}

/** PRD goals table. */
export interface PilotKpis {
  /** goal >= 0.85, ratio */
  alert_precision: number | null;
  /** goal <= 10 000 */
  alert_latency_p95_ms: number | null;
  /** goal within ±5 (percent) */
  entry_count_error_pct: number | null;
  /** goal −15 (percent) */
  queue_wait_change_pct: number | null;
  events_total: number;
  events_reviewed: number;
}

export interface ManualCount {
  id: UUID;
  store_id: UUID;
  date: LocalDate;
  entries: number;
  auto_entries: number | null;
  error_pct: number | null;
  note: string | null;
  created_by: string | null;
}

export interface ManualCountCreate {
  date: LocalDate;
  entries: number;
  note?: string;
}

// ---------------------------------------------------------------------------------------------
// 10. Reports, summaries, chat
// ---------------------------------------------------------------------------------------------

export type WorkforceGroupBy = 'shift' | 'zone' | 'day';

export interface WorkforceRow {
  key: string;
  label: string;
  coverage_pct: number | null;
  employee_seconds: number;
  state_seconds: Partial<Record<ActivityState, number>>;
  idle_pct: number | null;
  working_pct: number | null;
  phone_minutes: number;
  outside_zone_minutes: number;
  events: number;
}

export interface WorkforceReport {
  store_id: UUID;
  from: ISODate;
  to: ISODate;
  group_by: WorkforceGroupBy;
  aggregate_only: boolean;
  rows: WorkforceRow[];
  totals: Omit<WorkforceRow, 'key' | 'label'>;
  notes: string[];
}

export interface TimelineSegment {
  state: ActivityState;
  started_at: ISODate;
  ended_at: ISODate;
  in_assigned_zone: boolean | null;
}

export interface TimelineTrack {
  track_key: string;
  camera_ids: UUID[];
  assigned_zone_name: string | null;
  first_seen: ISODate;
  last_seen: ISODate;
  segments: TimelineSegment[];
}

export interface CustomerReport {
  store_id: UUID;
  from: ISODate;
  to: ISODate;
  totals: { entries: number; exits: number; avg_daily_entries: number; median_dwell_seconds: number | null };
  /** store-local hour 0..23 */
  traffic_by_hour: { hour: number; avg_entries: number; total_entries: number }[];
  dwell: DwellZone[];
  peak_days: { date: LocalDate; weekday: number; entries: number }[];
  floors: { floor_id: UUID; name: string }[];
}

export interface ComparisonRow {
  store_id: UUID;
  store_name: string;
  region_name: string | null;
  entries: number;
  entries_change_pct: number | null;
  avg_occupancy_pct: number | null;
  median_dwell_seconds: number | null;
  avg_queue_wait_seconds: number | null;
  staff_coverage_pct: number | null;
  phone_minutes_per_shift: number | null;
  open_alerts: number;
  alert_precision: number | null;
  rank: number;
}

export interface ComparisonQuery extends TimeRangeQuery {
  store_ids?: UUID[];
  region_id?: UUID;
  sort?: string;
}

export interface Summary {
  id: UUID;
  store_id: UUID;
  period: 'daily' | 'weekly';
  period_start: LocalDate;
  period_end: LocalDate;
  locale: Locale;
  headline: string;
  highlights: string[];
  concerns: string[];
  recommendations: string[];
  source: 'gemini' | 'template';
  model: string | null;
  created_at: ISODate;
  metrics: Record<string, unknown>;
}

export interface SummaryGenerateRequest {
  store_id: UUID;
  period: 'daily' | 'weekly';
  date?: LocalDate;
  locale?: Locale;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatRequest {
  store_id: UUID;
  /** at most 20 */
  messages: ChatMessage[];
  locale?: Locale;
}

export interface ChatToolCall {
  name: string;
  arguments: Record<string, unknown>;
  result_summary: string;
}

export interface ChatResponse {
  answer: string;
  tool_calls: ChatToolCall[];
  source: 'gemini' | 'fallback';
  model: string | null;
}

// ---------------------------------------------------------------------------------------------
// 11. Administration, notification channels, health, dataset
// ---------------------------------------------------------------------------------------------

export interface UserWithAssignments extends User {
  assignments: RoleAssignment[];
}

export interface AssignmentInput {
  role: Role;
  scope_type: ScopeType;
  scope_id: UUID;
}

export interface UserCreate {
  email: string;
  name: string;
  locale?: Locale;
  assignments: AssignmentInput[];
}

export interface UserUpdate {
  name?: string;
  locale?: Locale;
  is_active?: boolean;
}

export interface AuditLog {
  id: UUID;
  at: ISODate;
  user_id: UUID | null;
  user_email: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  store_id: UUID | null;
  ip: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
}

export interface AuditLogFilters extends TimeRangeQuery {
  user_id?: UUID;
  action?: string[];
  resource_type?: string;
  store_id?: UUID;
}

export interface RetentionSettings {
  raw_video_days: number;
  event_clips_days: number;
  structured_events_days: number;
  analytics_days: number;
  audit_log_days: number;
  dataset_days: number;
}

/** Bounds from docs/api.md §11. */
export const RETENTION_BOUNDS: Record<keyof RetentionSettings, { min: number; max: number }> = {
  raw_video_days: { min: 1, max: 30 },
  event_clips_days: { min: 7, max: 365 },
  structured_events_days: { min: 30, max: 1095 },
  analytics_days: { min: 30, max: 1095 },
  audit_log_days: { min: 90, max: 3650 },
  dataset_days: { min: 30, max: 1095 },
};

export type ChannelKind = 'telegram' | 'whatsapp' | 'email' | 'webhook';

export interface NotificationChannel {
  id: UUID;
  store_id: UUID | null;
  channel: ChannelKind;
  name: string;
  target_masked: string;
  enabled: boolean;
  created_at: ISODate;
}

export interface NotificationChannelCreate {
  store_id?: UUID | null;
  channel: ChannelKind;
  name: string;
  target: string;
  enabled?: boolean;
}

export type NotificationChannelUpdate = Partial<NotificationChannelCreate>;

export interface ChannelTestResult {
  ok: boolean;
  error: string | null;
}

export interface CameraHealthRow {
  camera_id: UUID;
  camera_name: string;
  store_id: UUID;
  store_name: string;
  status: string;
  input_fps: number | null;
  analysis_fps: number | null;
  width: number | null;
  height: number | null;
  last_frame_at: ISODate | null;
  flags: string[];
  brightness: number | null;
  sharpness: number | null;
  drift_score: number | null;
  reconnects: number;
  error: string | null;
}

export interface HealthOverviewStore {
  store_id: UUID;
  store_name: string;
  edge: EdgeDevice | null;
  cameras: { total: number; online: number; degraded: number; offline: number };
  outbox_depth: number | null;
  outbox_oldest_age_seconds: number | null;
  last_seen_at: ISODate | null;
}

export interface HealthOverview {
  stores: HealthOverviewStore[];
  alert_latency_p95_ms: number | null;
  ingest_lag_seconds: number | null;
}

export type DatasetSource = 'false_positive' | 'role_correction' | 'manual';
export type DatasetStatus = 'pending' | 'exported' | 'discarded';

export interface DatasetItem {
  id: UUID;
  source: DatasetSource;
  event_id: UUID | null;
  store_id: UUID;
  camera_id: UUID | null;
  label: string;
  notes: string | null;
  status: DatasetStatus;
  has_clip: boolean;
  has_snapshot: boolean;
  created_at: ISODate;
  created_by: string | null;
  exported_at: ISODate | null;
}

export interface DatasetFilters {
  status?: DatasetStatus;
  source?: DatasetSource;
  store_id?: UUID;
}

export interface DatasetItemUpdate {
  status?: DatasetStatus;
  label?: string;
  notes?: string | null;
}

export interface DatasetExportRequest {
  item_ids?: UUID[];
  format: 'cvat_video' | 'coco';
}

export type DatasetExportResponse = SignedUrl & { count: number };
