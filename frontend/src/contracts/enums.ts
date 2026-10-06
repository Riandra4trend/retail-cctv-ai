/**
 * Mirror of `contracts/cctv_contracts/enums.py`. Keep values identical to the Python enums.
 */

export const ZONE_TYPES = [
  'work',
  'counter',
  'queue',
  'seating',
  'entrance_line',
  'staff_only',
  'restricted',
  'break_room',
  'device',
] as const;
export type ZoneType = (typeof ZONE_TYPES)[number];

/** `ZoneType.is_line` */
export function isLineZoneType(type: ZoneType): boolean {
  return type === 'entrance_line';
}

export const PERSON_ROLES = ['employee', 'customer', 'unknown'] as const;
export type PersonRole = (typeof PERSON_ROLES)[number];

export const LABEL_SOURCES = ['model', 'zone_prior', 'manual'] as const;
export type LabelSource = (typeof LABEL_SOURCES)[number];

export const ACTIVITY_STATES = [
  'working',
  'walking',
  'standing',
  'sitting',
  'idle',
  'eating',
  'using_phone',
  'outside_zone',
  'queueing',
  'drinking',
  'carrying_food',
  'carrying_drink',
  'unknown',
] as const;
export type ActivityState = (typeof ACTIVITY_STATES)[number];

export const EMPLOYEE_STATES: readonly ActivityState[] = [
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

export const CUSTOMER_STATES: readonly ActivityState[] = [
  'walking',
  'standing',
  'sitting',
  'queueing',
  'eating',
  'drinking',
  'carrying_food',
  'carrying_drink',
  'using_phone',
  'unknown',
];

export const P0_EMPLOYEE_STATES: readonly ActivityState[] = [
  'walking',
  'standing',
  'sitting',
  'using_phone',
  'outside_zone',
];
export const P0_CUSTOMER_STATES: readonly ActivityState[] = ['sitting', 'standing', 'queueing'];

export const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;
export type Severity = (typeof SEVERITIES)[number];

export const SEVERITY_RANK: Record<Severity, number> = {
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
};

export const EVENT_STATUSES = ['new', 'acknowledged', 'resolved', 'false_positive'] as const;
export type EventStatus = (typeof EVENT_STATUSES)[number];

/** Event workflow (CV-FR-84): new -> acknowledged -> resolved | false_positive. */
export const EVENT_STATUS_TRANSITIONS: Record<EventStatus, readonly EventStatus[]> = {
  new: ['acknowledged', 'resolved', 'false_positive'],
  acknowledged: ['resolved', 'false_positive'],
  // Re-opening a closed event puts it back to "acknowledged" (it has already been seen).
  resolved: ['acknowledged'],
  false_positive: ['acknowledged'],
};

export function canTransition(current: EventStatus, target: EventStatus): boolean {
  return EVENT_STATUS_TRANSITIONS[current]?.includes(target) ?? false;
}

export const DIRECTIONS = ['in', 'out'] as const;
export type Direction = (typeof DIRECTIONS)[number];

export const CAMERA_STATUSES = ['online', 'degraded', 'offline', 'disabled', 'unknown'] as const;
export type CameraStatus = (typeof CAMERA_STATUSES)[number];

export const CAMERA_HEALTH_FLAGS = ['blocked', 'moved', 'low_light', 'low_fps'] as const;
export type CameraHealthFlag = (typeof CAMERA_HEALTH_FLAGS)[number];

export const ALERT_CHANNELS = ['in_app', 'telegram', 'whatsapp', 'email', 'webhook'] as const;
export type AlertChannel = (typeof ALERT_CHANNELS)[number];

export const OCCUPANCY_MODES = ['line_balance', 'visible', 'hybrid'] as const;
export type OccupancyMode = (typeof OCCUPANCY_MODES)[number];

export const MEDIA_STATUSES = ['none', 'pending', 'ready', 'failed'] as const;
export type MediaStatus = (typeof MEDIA_STATUSES)[number];
