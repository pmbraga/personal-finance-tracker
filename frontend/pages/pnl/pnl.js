/* P&L tab: income and spending per category, by month, for one year. */
import { $, esc, MONTHS, money, NONE, api, setCoverage, toggleGroup } from '../../shared/util.js';
import { archBtn, syncArchived, toggleArchived } from '../../shared/archived.js';
import { state } from '../../shared/state.js';
import { open as openTx } from '../transactions/transactions.js';

let year;
export const currentYear = () => year;

const cells = (line, cat) =>
  line.months.map((v, i) => `<td class="n ${v < 0 ? 'neg' : ''}"${cat !== undefined ? ` data-cat="${esc(cat)}" data-m="${i}"` : ''}>${money(v)}</td>`).join('')
  + `<td class="n ytd ${line.total < 0 ? 'neg' : ''}">${money(line.total)}</td>`;
const tr = (cls, label, line, cat, extra = '') => `<tr class="${cls}"><th>${esc(label)}${extra}</th>${cells(line, cat)}</tr>`;

function render(d) {
  const arch = new Set(d.archived);
  let g = 0, h = `<thead><tr><th>${d.year}</th>${MONTHS.map(m => `<th class="n">${m}</th>`).join('')}<th class="n">Year to date</th></tr></thead><tbody>`;
  const section = s => {
    const id = 'g' + g++;
    h += `<tr class="group" data-g="${id}"><th><span class="caret" aria-hidden="true">▾</span>${esc(s.group)}</th>${cells(s.total)}</tr>`;
    s.rows.forEach(r => {
      const a = arch.has(r.category);
      h += tr(`cat ${id}${a ? ' archived' : ''}`, r.category, r, r.category, archBtn('pnl', r.category, a));
    });
  };
  const T = d.totals, exp = d.sections.filter(s => s.kind === 'expense');
  d.sections.filter(s => s.kind === 'income').forEach(section);
  exp.filter(s => s.fixed).forEach(section);
  h += tr('total', 'Total fixed expenses', T.fixed);
  exp.filter(s => !s.fixed).forEach(section);
  h += tr('total', 'Total discretionary expenses', T.discretionary);
  h += tr('total', 'Total expenses', T.expenses);
  h += tr('total', 'Net cash flow', T.net, undefined, '<span class="aside"> (income + expenses)</span>');
  // Everything below is shown for checking only and is NOT included in any total above
  h += `<tr class="sep"><th colspan="14">Not included in the totals above</th></tr>`;
  h += tr('warn', 'Uncategorised (still to label)', T.uncategorised, NONE);
  if (T.unrecognised.total !== 0) h += tr('warn', 'Category not in categories.json', T.unrecognised);
  h += tr('memo', 'Transfers between accounts', T.transfers, undefined, '<span class="aside"> (should be near zero)</span>');
  $('#pnlTable').innerHTML = h + '</tbody>';
  syncArchived('#pnlTable', '#pnlShowArch');
}

export async function load() {
  const d = await api('/api/pnl?year=' + year);
  render(d); setCoverage(d.coverage); state.pnlDirty = false;
}

export async function show() {
  if (state.pnlDirty) await load();
}

export function init(meta) {
  year = meta.years[0];
  $('#year').innerHTML = meta.years.map(y => `<option>${y}</option>`).join('');
}

export function setup() {
  $('#pnlTable').addEventListener('click', e => {
    const btn = e.target.closest('button.arch');
    if (btn) return toggleArchived(btn, load);
    const group = e.target.closest('tr.group');
    if (group) { toggleGroup(group); return; }
    const td = e.target.closest('td[data-cat]');
    if (td) openTx({ category: td.dataset.cat, month: `${year}-${String(+td.dataset.m + 1).padStart(2, '0')}` });
  });
  $('#pnlShowArch').onchange = () => syncArchived('#pnlTable', '#pnlShowArch');
  $('#year').onchange = () => { year = +$('#year').value; load(); };
}
