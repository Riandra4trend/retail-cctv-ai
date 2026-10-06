import { describe, expect, it } from 'vitest';
import type { Floor } from '@/api/types';
import { PLAN_MAX_BYTES, aspectMismatch, buildFloorCreate, buildFloorUpdate, floorToDraft, newFloorDraft, planFileIssue, validateFloorDraft } from './floors';

const FLOOR: Floor = {
  id: 'f1',
  store_id: 's1',
  name: 'Ground floor',
  level: 0,
  width_m: 24,
  height_m: 18,
  plan_url: null,
  plan_width_px: null,
  plan_height_px: null,
};

describe('planFileIssue', () => {
  it('accepts png, jpeg and webp up to 10 MB', () => {
    expect(planFileIssue({ name: 'plan.png', type: 'image/png', size: 1024 })).toBeNull();
    expect(planFileIssue({ name: 'plan.jpg', type: 'image/jpeg', size: PLAN_MAX_BYTES })).toBeNull();
    expect(planFileIssue({ name: 'plan.webp', type: 'image/webp', size: 10 })).toBeNull();
  });

  it('rejects other types, empty files and files over 10 MB', () => {
    expect(planFileIssue({ name: 'plan.pdf', type: 'application/pdf', size: 1024 })).toBe('type');
    expect(planFileIssue({ name: 'plan.svg', type: 'image/svg+xml', size: 1024 })).toBe('type');
    expect(planFileIssue({ name: 'plan.png', type: 'image/png', size: 0 })).toBe('empty');
    expect(planFileIssue({ name: 'plan.png', type: 'image/png', size: PLAN_MAX_BYTES + 1 })).toBe('size');
  });

  it('falls back to the file extension when the browser gives no type', () => {
    expect(planFileIssue({ name: 'PLAN.WEBP', type: '', size: 10 })).toBeNull();
    expect(planFileIssue({ name: 'plan.gif', type: '', size: 10 })).toBe('type');
  });
});

describe('aspectMismatch', () => {
  it('compares image and floor proportions', () => {
    expect(aspectMismatch(2400, 1800, 24, 18)).toBe(0);
    expect(aspectMismatch(2000, 1000, 10, 10)).toBeCloseTo(1);
    expect(aspectMismatch(null, 1800, 24, 18)).toBeNull();
    expect(aspectMismatch(2400, 1800, 0, 18)).toBeNull();
  });
});

describe('floor drafts', () => {
  it('validates name, level and positive dimensions', () => {
    expect(validateFloorDraft(floorToDraft(FLOOR))).toEqual({});
    expect(validateFloorDraft(newFloorDraft())).toEqual({ name: 'required', width_m: 'positive', height_m: 'positive' });
    expect(validateFloorDraft({ name: 'B1', level: '1.5', width_m: '-2', height_m: '20000' })).toEqual({ level: 'integer', width_m: 'positive', height_m: 'range' });
    expect(validateFloorDraft({ name: 'Roof', level: '999', width_m: '10', height_m: '10' })).toEqual({ level: 'range' });
  });

  it('builds create and update bodies', () => {
    expect(buildFloorCreate({ name: ' Mezzanine ', level: '1', width_m: '12.5', height_m: '8' })).toEqual({ name: 'Mezzanine', level: 1, width_m: 12.5, height_m: 8 });
    expect(buildFloorUpdate(FLOOR, floorToDraft(FLOOR))).toBeNull();
    expect(buildFloorUpdate(FLOOR, { ...floorToDraft(FLOOR), width_m: '25' })).toEqual({ width_m: 25 });
  });
});
