/* Budget tab: a target per expense category (a % of net income or a £ amount) against actual spend. */
import { $, esc, num, money, monthName, JSON_H, api, toast, toggleGroup, inlineEdit } from '../../shared/util.js';

let bStart, bEnd, bMonth, budgetData = null;
const pct = v => v == null ? '' : `${Number(v).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
const spend = v => v == null ? '' : v === 0 ? '–' : num(-v);          // spending shown as a plain positive amount

function render(d) {
  budgetData = d; bStart = d.start; bEnd = d.end; bMonth = d.month;
  // the entered target is shown normally, the one derived from it in muted text
  const target = (r, field, text, editable) => editable
    ? `<td class="n edit${r.mode && r.mode !== field ? ' derived' : ''}" data-cat="${esc(r.category)}" data-field="${field}">${text}</td>`
    : `<td class="n">${text}</td>`;
  const signed = (v, text) => v == null ? '<td class="n"></td>' : `<td class="n ${v < 0 ? 'neg' : v > 0 ? 'pos' : ''}">${text}</td>`;
  const diffPct = v => v === 0 ? '–' : v < 0 ? `(${pct(-v)})` : pct(v);
  const cells = (r, editable) =>
    target(r, 'percent', pct(r.percent), editable) + target(r, 'amount', r.target == null ? '' : num(r.target), editable) +
    `<td class="n">${spend(r.average)}</td><td class="n">${spend(r.month)}</td>` +
    signed(r.diff, r.diff == null ? '' : money(r.diff)) + signed(r.diff_percent, r.diff_percent == null ? '' : diffPct(r.diff_percent));
  let g = 0, h = `<thead><tr><th>Category</th><th class="n">Target %<small>of ${num(d.net_income)} net</small></th><th class="n">Target £<small>per month</small></th>` +
    `<th class="n">Monthly avg<small>${esc(monthName(d.start))} – ${esc(monthName(d.end))}</small></th><th class="n">${esc(monthName(d.month))}<small>actual</small></th>` +
    `<th class="n" title="Target minus actual: green is under budget, red is over">Diff £<small>vs target</small></th>` +
    `<th class="n" title="The difference as a share of the target">Diff %<small>vs target</small></th></tr></thead><tbody>`;
  d.groups.forEach(grp => {
    const id = 'u' + g++;
    h += `<tr class="group" data-g="${id}"><th><span class="caret" aria-hidden="true">▾</span>${esc(grp.group)}</th>${cells(grp, false)}</tr>`;
    grp.rows.forEach(r => h += `<tr class="cat ${id}"><th>${esc(r.category)}</th>${cells(r, true)}</tr>`);
  });
  h += `<tr class="total"><th>Total</th>${cells(d.total, false)}</tr>`;
  if (d.unallocated) {
    const u = d.unallocated, over = u.target < 0;
    h += `<tr class="memo${over ? ' warn' : ''}"><th>${over ? 'Over-allocated' : 'Unallocated (savings)'}</th><td class="n">${u.percent == null ? '' : pct(Math.abs(u.percent))}</td><td class="n">${num(u.target)}</td><td></td><td></td><td></td><td></td></tr>`;
  }
  $('#budgetTable').innerHTML = h + '</tbody>';
  $('#netIncome').value = d.net_income ? num(d.net_income) : '';
  $('#bStart').value = d.start; $('#bEnd').value = d.end; $('#bMonth').value = d.month;
}

export async function load() {
  const q = new URLSearchParams();
  if (bStart) q.set('start', bStart);
  if (bEnd) q.set('end', bEnd);
  if (bMonth) q.set('month', bMonth);
  render(await api('/api/budget?' + q));
}
export const show = load;

export function setup() {
  for (const [sel, key] of [['#bStart', 'bStart'], ['#bEnd', 'bEnd'], ['#bMonth', 'bMonth']])
    $(sel).onchange = () => {
      const v = $(sel).value;                          // YYYY-MM from the calendar picker
      if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(v)) return render(budgetData);   // cleared or half-typed: put it back
      if (key === 'bStart') bStart = v; else if (key === 'bEnd') bEnd = v; else bMonth = v;
      if (bStart > bEnd) { if (key === 'bStart') bEnd = bStart; else bStart = bEnd; }   // keep the period the right way round
      load().catch(e => alert(e.message));
    };
  $('#netIncome').addEventListener('change', async () => {
    const raw = $('#netIncome').value.replace(/[£,\s]/g, ''), n = raw === '' ? 0 : Number(raw);
    if (!Number.isFinite(n) || n < 0) { alert(`"${$('#netIncome').value}" is not an amount`); return render(budgetData); }
    try {
      await api('/api/budget/net_income', { method: 'PUT', headers: JSON_H, body: JSON.stringify({ net_income_pence: Math.round(n * 100) }) });
      await load(); toast('Saved');
    } catch (e) { alert(e.message); render(budgetData); }
  });
  $('#budgetTable').addEventListener('click', e => {
    const group = e.target.closest('tr.group');
    if (group) return toggleGroup(group);
    const td = e.target.closest('td.edit');
    if (!td || td.querySelector('input')) return;
    const { cat, field } = td.dataset, row = budgetData.groups.flatMap(g => g.rows).find(r => r.category === cat);
    const current = field === 'percent' ? row.percent : row.target == null ? null : row.target / 100;
    inlineEdit(td, current == null ? '' : field === 'percent' ? Number(current).toFixed(2) : num(row.target), async raw => {
      const n = raw === '' ? null : Number(raw.replace('%', ''));
      if (raw !== '' && !Number.isFinite(n)) throw new Error(`"${raw}" is not a number`);
      const body = field === 'percent' ? { percent: n } : { amount_pence: n == null ? null : Math.round(n * 100) };
      await api('/api/budget/targets/' + encodeURIComponent(cat), { method: 'PUT', headers: JSON_H, body: JSON.stringify(body) });
      await load(); toast('Saved');
    }, () => render(budgetData));
  });
}
