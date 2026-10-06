import { describe, expect, it } from 'vitest';
import { MAX_PRIVACY_MASKS } from '@/contracts';
import { canAddMask, draftsToMasks, maskIssues, masksMatchSaved, masksToDrafts } from './privacyMasks';

const SQUARE: [number, number][] = [
  [0.1, 0.1],
  [0.3, 0.1],
  [0.3, 0.3],
  [0.1, 0.3],
];

describe('privacy mask helpers', () => {
  it('converts saved masks to drafts and back with rounding', () => {
    const drafts = masksToDrafts([SQUARE]);
    expect(drafts).toEqual([{ id: 'saved-1', points: SQUARE }]);
    expect(draftsToMasks([{ id: 'x', points: [[0.1234567, 0.5], [0.2, 0.2], [0.3, 0.9]] }])).toEqual([
      [
        [0.12346, 0.5],
        [0.2, 0.2],
        [0.3, 0.9],
      ],
    ]);
  });

  it('flags invalid masks with the backend rules', () => {
    const issues = maskIssues([
      { id: 'ok', points: SQUARE },
      // bow-tie
      { id: 'cross', points: [[0.1, 0.1], [0.3, 0.3], [0.3, 0.1], [0.1, 0.3]] },
      // area below 1e-5
      { id: 'tiny', points: [[0.5, 0.5], [0.501, 0.5], [0.501, 0.501]] },
      { id: 'two', points: [[0.1, 0.1], [0.2, 0.2]] },
    ]);
    expect(issues.has('ok')).toBe(false);
    expect(issues.get('cross')?.code).toBe('self_intersecting');
    expect(issues.get('tiny')?.code).toBe('too_small');
    expect(issues.get('two')?.code).toBe('too_few_points');
  });

  it('accepts small masks that would be too small for a zone', () => {
    // 0.005 x 0.005 = 2.5e-5: above the mask minimum (1e-5), below the zone minimum (1e-4).
    const issues = maskIssues([{ id: 'small', points: [[0.5, 0.5], [0.505, 0.5], [0.505, 0.505], [0.5, 0.505]] }]);
    expect(issues.size).toBe(0);
  });

  it('limits the number of masks', () => {
    expect(canAddMask(MAX_PRIVACY_MASKS - 1)).toBe(true);
    expect(canAddMask(MAX_PRIVACY_MASKS)).toBe(false);
  });

  it('compares drafts with the saved masks', () => {
    const drafts = masksToDrafts([SQUARE]);
    expect(masksMatchSaved(drafts, [SQUARE])).toBe(true);
    expect(masksMatchSaved([], [SQUARE])).toBe(false);
    expect(masksMatchSaved([{ id: 'a', points: SQUARE.map(([x, y]): [number, number] => [x + 0.01, y]) }], [SQUARE])).toBe(false);
    expect(masksMatchSaved([], [])).toBe(true);
  });
});
