import { describe, expect, it } from 'vitest';
import { labelTableCells } from './stackedTables';

function render(html: string): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = html;
  return root;
}

describe('labelTableCells', () => {
  it('copies header text onto body cells, following colspans', () => {
    const root = render(`
      <table class="table">
        <thead><tr><th>Nama</th><th colspan="2">Waktu</th><th></th></tr></thead>
        <tbody>
          <tr><td>Bar</td><td>07:00</td><td>15:00</td><td><button>Edit</button></td></tr>
          <tr><td colspan="4">Tidak ada data</td></tr>
        </tbody>
      </table>`);
    labelTableCells(root);
    const table = root.querySelector('table')!;
    expect(table.hasAttribute('data-stack')).toBe(true);
    const labels = Array.from(table.tBodies[0]!.rows[0]!.cells).map((c) => c.dataset.label);
    expect(labels).toEqual(['Nama', 'Waktu', 'Waktu', '']);
    expect(table.tBodies[0]!.rows[1]!.cells[0]!.dataset.label).toBe('');
  });

  it('skips opted-out tables and chart data tables', () => {
    const root = render(`
      <table class="table table--nostack"><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table>
      <div class="chart-table-wrap"><table class="table"><thead><tr><th>B</th></tr></thead><tbody><tr><td>2</td></tr></tbody></table></div>`);
    labelTableCells(root);
    for (const table of Array.from(root.querySelectorAll('table'))) {
      expect(table.hasAttribute('data-stack')).toBe(false);
      expect(table.querySelector('td')!.hasAttribute('data-label')).toBe(false);
    }
  });
});
