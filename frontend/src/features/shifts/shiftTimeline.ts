/**
 * Weekly timeline geometry for shifts (CV-FR-12). Days follow the contracts (0 = Monday).
 * Overnight shifts (end <= start, not equal) are split into the evening part on the listed day
 * and the morning part on the following day; `start == end` covers the whole day.
 */
import { isValidLocalTime, localTimeToMinutes, normalizeLocalTime, normalizeRole } from '@/contracts';
import type { Shift, ShiftBreak, ShiftCreate } from '@/api/types';

export const DAY_MINUTES = 1440;

export interface TimelineBar {
  shiftId: string;
  /** 0 = Monday … 6 = Sunday */
  day: number;
  /** minutes since midnight, 0..1440 */
  start: number;
  end: number;
  continuesFromPrev: boolean;
  continuesToNext: boolean;
  /** breaks inside this bar, in minutes since midnight of `day` */
  breaks: { start: number; end: number }[];
}

/** Absolute minutes of a time on the shift's own timeline (overnight parts get +1440). */
function onShiftTimeline(minutes: number, shiftStart: number, overnight: boolean): number {
  return overnight && minutes < shiftStart ? minutes + DAY_MINUTES : minutes;
}

export function shiftBars(shift: Pick<Shift, 'id' | 'days' | 'start' | 'end' | 'breaks'>): TimelineBar[] {
  const s = localTimeToMinutes(shift.start);
  const e = localTimeToMinutes(shift.end);
  if (Number.isNaN(s) || Number.isNaN(e)) return [];
  const overnight = s > e;
  const absStart = s;
  const absEnd = s === e ? s + DAY_MINUTES : overnight ? e + DAY_MINUTES : e;

  const breaks = shift.breaks
    .map((b) => {
      const bs = localTimeToMinutes(b.start);
      const be = localTimeToMinutes(b.end);
      if (Number.isNaN(bs) || Number.isNaN(be) || bs === be) return null;
      const start = onShiftTimeline(bs, s, overnight || s === e);
      let end = onShiftTimeline(be, s, overnight || s === e);
      if (end <= start) end += DAY_MINUTES;
      return { start: Math.max(start, absStart), end: Math.min(end, absEnd) };
    })
    .filter((b): b is { start: number; end: number } => b !== null && b.end > b.start);

  const segments: { dayOffset: number; from: number; to: number }[] =
    absEnd <= DAY_MINUTES
      ? [{ dayOffset: 0, from: absStart, to: absEnd }]
      : [
          { dayOffset: 0, from: absStart, to: DAY_MINUTES },
          { dayOffset: 1, from: DAY_MINUTES, to: absEnd },
        ];

  const bars: TimelineBar[] = [];
  for (const day of [...new Set(shift.days)].sort((a, b) => a - b)) {
    segments.forEach((seg, idx) => {
      if (seg.to <= seg.from) return;
      const base = seg.dayOffset * DAY_MINUTES;
      bars.push({
        shiftId: shift.id,
        day: (day + seg.dayOffset) % 7,
        start: seg.from - base,
        end: seg.to - base,
        continuesFromPrev: idx === 1,
        continuesToNext: idx === 0 && segments.length === 2,
        breaks: breaks
          .map((b) => ({ start: Math.max(b.start, seg.from) - base, end: Math.min(b.end, seg.to) - base }))
          .filter((b) => b.end > b.start),
      });
    });
  }
  return bars;
}

/** Paid working minutes per occurrence (shift length minus breaks). */
export function shiftWorkMinutes(shift: Pick<Shift, 'id' | 'days' | 'start' | 'end' | 'breaks'>): number {
  const one = shiftBars({ ...shift, days: [0] });
  return one.reduce((sum, bar) => sum + (bar.end - bar.start) - bar.breaks.reduce((b, x) => b + (x.end - x.start), 0), 0);
}

// ------------------------------------------------------------------------------- form model

export interface ShiftForm {
  name: string;
  role: string;
  zoneIds: string[];
  days: number[];
  start: string;
  end: string;
  breaks: ShiftBreak[];
  requiredStaff: string;
  active: boolean;
}

export type ShiftFormIssue =
  | 'nameRequired'
  | 'roleRequired'
  | 'roleInvalid'
  | 'zonesRequired'
  | 'daysRequired'
  | 'timeInvalid'
  | 'breakInvalid'
  | 'breakOutside'
  | 'requiredStaffRange';

export const EMPTY_SHIFT_FORM: ShiftForm = {
  name: '',
  role: '',
  zoneIds: [],
  days: [0, 1, 2, 3, 4, 5, 6],
  start: '07:00',
  end: '15:00',
  breaks: [],
  requiredStaff: '1',
  active: true,
};

export function formFromShift(shift: Shift): ShiftForm {
  return {
    name: shift.name,
    role: shift.role,
    zoneIds: [...shift.zone_ids],
    days: [...shift.days].sort((a, b) => a - b),
    start: normalizeLocalTime(shift.start),
    end: normalizeLocalTime(shift.end),
    breaks: shift.breaks.map((b) => ({ start: normalizeLocalTime(b.start), end: normalizeLocalTime(b.end) })),
    requiredStaff: String(shift.required_staff),
    active: shift.active,
  };
}

export function isOvernight(start: string, end: string): boolean {
  const s = localTimeToMinutes(start);
  const e = localTimeToMinutes(end);
  return !Number.isNaN(s) && !Number.isNaN(e) && e < s;
}

/** Field-level issues (empty object = valid). Breaks must fall inside the shift. */
export function validateShiftForm(form: ShiftForm): Partial<Record<keyof ShiftForm, ShiftFormIssue>> {
  const issues: Partial<Record<keyof ShiftForm, ShiftFormIssue>> = {};
  if (!form.name.trim()) issues.name = 'nameRequired';
  if (!form.role.trim()) issues.role = 'roleRequired';
  else if (!normalizeRole(form.role)) issues.role = 'roleInvalid';
  if (form.zoneIds.length === 0) issues.zoneIds = 'zonesRequired';
  if (form.days.length === 0) issues.days = 'daysRequired';
  if (!isValidLocalTime(form.start) || !isValidLocalTime(form.end)) issues.start = 'timeInvalid';
  const staff = Number(form.requiredStaff);
  if (form.requiredStaff.trim() === '' || !Number.isInteger(staff) || staff < 0 || staff > 100) issues.requiredStaff = 'requiredStaffRange';
  if (!issues.start) {
    for (const b of form.breaks) {
      if (!isValidLocalTime(b.start) || !isValidLocalTime(b.end) || b.start === b.end) {
        issues.breaks = 'breakInvalid';
        break;
      }
      const bars = shiftBars({ id: 'x', days: [0], start: form.start, end: form.end, breaks: [b] });
      const inside = bars.reduce((sum, bar) => sum + bar.breaks.reduce((s, x) => s + (x.end - x.start), 0), 0);
      const s = localTimeToMinutes(b.start);
      const e = localTimeToMinutes(b.end);
      const length = e > s ? e - s : e + DAY_MINUTES - s;
      if (inside < length) {
        issues.breaks = 'breakOutside';
        break;
      }
    }
  }
  return issues;
}

export function buildShiftPayload(form: ShiftForm, storeId: string): ShiftCreate {
  return {
    store_id: storeId,
    name: form.name.trim(),
    role: normalizeRole(form.role) ?? form.role.trim(),
    zone_ids: form.zoneIds,
    days: [...new Set(form.days)].sort((a, b) => a - b),
    start: normalizeLocalTime(form.start),
    end: normalizeLocalTime(form.end),
    breaks: form.breaks.map((b) => ({ start: normalizeLocalTime(b.start), end: normalizeLocalTime(b.end) })),
    required_staff: Number(form.requiredStaff),
    active: form.active,
  };
}
