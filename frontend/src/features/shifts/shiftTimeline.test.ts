import { describe, expect, it } from 'vitest';
import { buildShiftPayload, EMPTY_SHIFT_FORM, isOvernight, shiftBars, shiftWorkMinutes, validateShiftForm } from './shiftTimeline';

const base = { id: 's1', days: [0], start: '07:00', end: '15:00', breaks: [] as { start: string; end: string }[] };

describe('shiftBars', () => {
  it('creates one bar per listed day for day shifts', () => {
    const bars = shiftBars({ ...base, days: [0, 2], breaks: [{ start: '11:00', end: '11:30' }] });
    expect(bars).toHaveLength(2);
    expect(bars[0]).toMatchObject({ day: 0, start: 420, end: 900, continuesToNext: false, breaks: [{ start: 660, end: 690 }] });
    expect(bars[1]!.day).toBe(2);
  });

  it('splits overnight shifts across midnight, including Sunday -> Monday', () => {
    const bars = shiftBars({ ...base, days: [6], start: '22:00', end: '06:00', breaks: [{ start: '01:00', end: '01:30' }] });
    expect(bars).toEqual([
      { shiftId: 's1', day: 6, start: 1320, end: 1440, continuesFromPrev: false, continuesToNext: true, breaks: [] },
      { shiftId: 's1', day: 0, start: 0, end: 360, continuesFromPrev: true, continuesToNext: false, breaks: [{ start: 60, end: 90 }] },
    ]);
  });

  it('treats start == end as a whole day and accepts HH:MM:SS', () => {
    const bars = shiftBars({ ...base, start: '00:00:00', end: '00:00:00' });
    expect(bars).toHaveLength(1);
    expect(bars[0]).toMatchObject({ start: 0, end: 1440 });
  });

  it('computes working minutes without breaks', () => {
    expect(shiftWorkMinutes({ ...base, breaks: [{ start: '11:00', end: '11:30' }] })).toBe(450);
    expect(shiftWorkMinutes({ ...base, start: '22:00', end: '06:00', breaks: [{ start: '23:30', end: '00:30' }] })).toBe(420);
  });
});

describe('shift form', () => {
  const valid = { ...EMPTY_SHIFT_FORM, name: 'Bar - morning', role: 'Barista', zoneIds: ['z1'] };

  it('accepts a valid form and normalizes the payload', () => {
    expect(validateShiftForm(valid)).toEqual({});
    expect(buildShiftPayload({ ...valid, days: [2, 0, 2], start: '07:00:00' }, 'store-1')).toMatchObject({
      store_id: 'store-1',
      role: 'barista',
      days: [0, 2],
      start: '07:00',
      required_staff: 1,
    });
  });

  it('reports missing and invalid fields', () => {
    expect(validateShiftForm({ ...EMPTY_SHIFT_FORM, days: [], requiredStaff: '101', role: 'bad/role' })).toMatchObject({
      name: 'nameRequired',
      role: 'roleInvalid',
      zoneIds: 'zonesRequired',
      days: 'daysRequired',
      requiredStaff: 'requiredStaffRange',
    });
  });

  it('requires breaks inside the shift (overnight aware)', () => {
    expect(validateShiftForm({ ...valid, breaks: [{ start: '16:00', end: '16:30' }] }).breaks).toBe('breakOutside');
    expect(validateShiftForm({ ...valid, start: '22:00', end: '06:00', breaks: [{ start: '01:00', end: '01:30' }] })).toEqual({});
    expect(validateShiftForm({ ...valid, breaks: [{ start: '10:00', end: '10:00' }] }).breaks).toBe('breakInvalid');
    expect(isOvernight('22:00', '06:00')).toBe(true);
    expect(isOvernight('07:00', '15:00')).toBe(false);
  });
});
