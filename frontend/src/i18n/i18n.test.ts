/**
 * Translation parity: id.json and en.json must have identical key sets with no empty strings,
 * and every literal key used in the source (`t('a.b')`, `i18nKey="a.b"`) must exist.
 */
import { describe, expect, it } from 'vitest';
import { resources, type Dictionary } from './index';

function flatten(dict: Dictionary, prefix = ''): Map<string, string> {
  const out = new Map<string, string>();
  for (const [k, v] of Object.entries(dict)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === 'string') out.set(key, v);
    else for (const [kk, vv] of flatten(v, key)) out.set(kk, vv);
  }
  return out;
}

const flatEn = flatten(resources.en);
const flatId = flatten(resources.id);

describe('i18n parity', () => {
  it('id and en have identical key sets', () => {
    const onlyEn = [...flatEn.keys()].filter((k) => !flatId.has(k));
    const onlyId = [...flatId.keys()].filter((k) => !flatEn.has(k));
    expect({ onlyEn, onlyId }).toEqual({ onlyEn: [], onlyId: [] });
  });

  it('has no empty strings', () => {
    const empty = [...flatEn, ...flatId].filter(([, v]) => v.trim() === '').map(([k]) => k);
    expect(empty).toEqual([]);
  });

  it('uses the same interpolation variables in both languages', () => {
    const vars = (s: string) => [...s.matchAll(/{{\s*(\w+)\s*}}/g)].map((m) => m[1]).sort();
    const mismatched = [...flatEn.keys()].filter(
      (k) => flatId.has(k) && JSON.stringify(vars(flatEn.get(k)!)) !== JSON.stringify(vars(flatId.get(k)!)),
    );
    expect(mismatched).toEqual([]);
  });
});

const sources = import.meta.glob<string>(['../**/*.ts', '../**/*.tsx', '!../**/*.test.ts', '!../**/*.test.tsx'], {
  query: '?raw',
  import: 'default',
  eager: true,
});

describe('translation keys used in the source', () => {
  it('scans the source tree', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20);
  });

  it('all exist in the dictionaries (plural forms accepted)', () => {
    const missing: string[] = [];
    const pattern = /\bt\(\s*['"]([a-zA-Z][\w-]*(?:\.[\w-]+)+)['"]|i18nKey=["']([a-zA-Z][\w-]*(?:\.[\w-]+)+)["']/g;
    for (const [file, text] of Object.entries(sources)) {
      for (const m of text.matchAll(pattern)) {
        const key = m[1] ?? m[2]!;
        const exists = flatEn.has(key) || flatEn.has(`${key}_one`) || flatEn.has(`${key}_other`);
        if (!exists) missing.push(`${file}: ${key}`);
      }
    }
    expect(missing).toEqual([]);
  });
});
