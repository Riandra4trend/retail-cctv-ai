/**
 * On phones, `.table` rows are shown as labelled cards (CSS: `.table[data-stack]` in
 * components.css). This copies each column header's text onto the body cells as `data-label`
 * and marks the table with `data-stack`, for every table under a root, and keeps it current as
 * React re-renders. Opt out with the `table--nostack` class; chart data tables (inside
 * `.chart-table-wrap`) are small enough to stay tables.
 */
import { useEffect, type RefObject } from 'react';

function headerLabels(table: HTMLTableElement): string[] | null {
  const head = table.tHead;
  const row = head?.rows[head.rows.length - 1];
  if (!row) return null;
  const labels: string[] = [];
  for (const th of Array.from(row.cells)) {
    const text = (th.textContent ?? '').replace(/\s+/g, ' ').trim();
    for (let i = 0; i < Math.max(1, th.colSpan); i++) labels.push(text);
  }
  return labels;
}

export function labelTableCells(root: ParentNode): void {
  for (const table of Array.from(root.querySelectorAll<HTMLTableElement>('table.table'))) {
    if (table.classList.contains('table--nostack') || table.closest('.chart-table-wrap')) continue;
    const labels = headerLabels(table);
    if (!labels) continue;
    if (!table.hasAttribute('data-stack')) table.setAttribute('data-stack', '');
    const sections = [...Array.from(table.tBodies), ...(table.tFoot ? [table.tFoot] : [])];
    for (const section of sections) {
      for (const row of Array.from(section.rows)) {
        let col = 0;
        for (const cell of Array.from(row.cells)) {
          // A cell spanning the whole row (empty state, group header) needs no label.
          const label = cell.colSpan >= labels.length ? '' : (labels[col] ?? '');
          if (cell.getAttribute('data-label') !== label) cell.setAttribute('data-label', label);
          col += Math.max(1, cell.colSpan);
        }
      }
    }
  }
}

/** Keeps table cell labels up to date under `ref` (at most once per animation frame). */
export function useStackedTableLabels(ref: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const root = ref.current;
    if (!root || typeof MutationObserver === 'undefined') return;
    let frame = 0;
    const run = () => {
      frame = 0;
      labelTableCells(root);
    };
    const schedule = () => {
      if (!frame) frame = window.requestAnimationFrame(run);
    };
    schedule();
    // Attribute changes are not observed, so setting labels cannot re-trigger the observer.
    const observer = new MutationObserver(schedule);
    observer.observe(root, { childList: true, subtree: true, characterData: true });
    return () => {
      observer.disconnect();
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [ref]);
}
