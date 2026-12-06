/* Balance Sheet tab: month-end balances per line, entered by clicking a cell.
   The lines come from config/balance_sheet.json. */
import { $, esc, MONTHS, money, monthName, api, toast, JSON_H, toggleGroup } from '../../shared/util.js';
import { archBtn, syncArchived, toggleArchived } from '../../shared/archived.js';

let bsYear, bsData = null, bsRows = {};      // bsRows: item name -> its row in bsData (for editing)
let deleteArmed = null;                       // the orphan whose Delete was clicked once, waiting for the confirm
export const currentYear = () => bsYear;

const fixed = (v, dp) => {                   // en-GB grouping, dp decimals, negatives in brackets like money()
  const s = Math.abs(v).toLocaleString('en-GB', { minimumFractionDigits: dp, maximumFractionDigits: dp });
  return v < 0 ? `(${s})` : s;
};
const qty = v => v == null ? '' : fixed(Number(v), 8);
const amt = v => v == null ? '' : fixed(Number(v), 2);
const bsCells = (months, item, field) => months.map((v, i) => {
  const text = field === 'quantity' ? qty(v) : field === 'memo' ? amt(v) : v == null ? '' : money(v);
  const edit = item ? ` class="n edit" data-item="${esc(item)}" data-m="${i}" data-field="${field || 'value'}"` : ` class="n ${v < 0 ? 'neg' : ''}"`;
  return `<td${edit}>${text}</td>`;
}).join('');
const bsTr = (cls, label, months, item, field, extra = '') =>
  `<tr class="${cls}"><th>${esc(label)}${extra}</th>${bsCells(months, item, field)}</tr>`;

function render(d) {
  bsData = d; bsRows = {};
  const arch = new Set(d.archived);
  let g = 0, h = `<thead><tr><th>${d.year}</th>${MONTHS.map((m, i) =>
    `<th class="n">${m}<small>${d.as_of[i].slice(8)}/${d.as_of[i].slice(5, 7)}</small></th>`).join('')}</tr></thead><tbody>`;
  const leaf = (r, cls, parentArchived) => {      // a value line plus its optional quantity / memo sub-rows
    bsRows[r.item] = r;
    const a = parentArchived || arch.has(r.item);
    if (a) cls += ' archived';                     // the sub-rows below copy cls, so they hide with it
    h += bsTr(cls, r.item, r.months, r.item, undefined, parentArchived ? '' : archBtn('balance_sheet', r.item, a));
    if (r.quantity) h += bsTr(cls.replace(/\b(cat|child)\b/, 'sub'), r.unit, r.quantity, r.item, 'quantity');
    if (r.memo) h += bsTr(cls.replace(/\b(cat|child)\b/, 'sub'), r.memo_currency, r.memo, r.item, 'memo');
  };
  const side = (name, s) => {
    h += `<tr class="group"><th>${esc(name)}</th><td colspan="12"></td></tr>`;
    s.sections.forEach(sec => {
      const id = 'b' + g++;
      h += `<tr class="group" data-g="${id}"><th><span class="caret" aria-hidden="true">▾</span>${esc(sec.name)}</th>${bsCells(sec.months)}</tr>`;
      sec.subsections.forEach(sub => {
        if (sub.name) h += `<tr class="subhead ${id}"><th>${esc(sub.name)}</th><td colspan="12"></td></tr>`;
        sub.rows.forEach(r => {
          if (!r.children) return leaf(r, 'cat ' + id);
          const a = arch.has(r.item);                  // archiving a parent hides its children too
          h += bsTr(`cat ${id}${a ? ' archived' : ''}`, r.item, r.months,   // computed from its children, so not editable
            undefined, undefined, archBtn('balance_sheet', r.item, a));
          r.children.forEach(c => leaf(c, 'child ' + id, a));
        });
        if (sub.name) h += bsTr('subtotal ' + id, 'Total ' + sub.name, sub.months);
      });
      h += bsTr('subtotal ' + id, 'Total ' + sec.name, sec.months);
    });
    h += bsTr('total', 'Total ' + name, s.months);
  };
  side('Assets', d.assets);
  side('Liabilities', d.liabilities);
  h += bsTr('total', 'Net assets', d.net);
  h += bsTr('memo', 'Change from previous month', d.change);
  $('#bsTable').innerHTML = h + '</tbody>';
  syncArchived('#bsTable', '#bsShowArch');
  renderOrphans(d.orphans);
  $('#bsYear').innerHTML = d.years.map(y => `<option${y === d.year ? ' selected' : ''}>${y}</option>`).join('');
  bsYear = d.year;
}

// Names with entries that are no longer lines in balance_sheet.json: move them to a line, or delete them
function renderOrphans(orphans) {
  $('#bsOrphans').hidden = !orphans.length;
  const lines = Object.keys(bsRows);           // every line that holds values, in sheet order
  $('#bsOrphans tbody').innerHTML = orphans.map(o => {
    // guess the new name: a line containing the old one ("Cash ISA" -> "T212 Cash ISA")
    const guess = lines.find(l => l.toLowerCase().includes(o.item.toLowerCase()));
    const options = `<option value="">Move to…</option>` +
      lines.map(l => `<option${l === guess ? ' selected' : ''}>${esc(l)}</option>`).join('');
    const when = o.first === o.last ? monthName(o.first) : `${monthName(o.first)} – ${monthName(o.last)}`;
    return `<tr data-item="${esc(o.item)}"><th>${esc(o.item)}</th>
      <td class="when">${o.entries} month${o.entries > 1 ? 's' : ''}, ${when}</td>
      <td><select>${options}</select> <button data-act="move">Move</button> <button data-act="delete">Delete</button></td></tr>`;
  }).join('');
}

async function orphanAction(btn) {
  const row = btn.closest('tr'), item = row.dataset.item, act = btn.dataset.act, to = row.querySelector('select').value;
  if (act === 'move' && !to) return alert('Choose the line to move these entries to');
  if (act === 'delete' && deleteArmed !== item) {             // two clicks within 3 seconds, no dialog
    deleteArmed = item; btn.textContent = 'Confirm delete';
    setTimeout(() => { if (deleteArmed === item) { deleteArmed = null; btn.textContent = 'Delete'; } }, 3000);
    return;
  }
  deleteArmed = null;
  try {
    const d = await api('/api/orphans/' + act, { method: 'POST', headers: JSON_H, body: JSON.stringify({ item, to: to || null, year: bsYear }) });
    render(d);
    toast(`${d.message}. Backup: ${d.backup}`);
  } catch (e) { alert(e.message); }
}

export async function load() { render(await api('/api/balance_sheet' + (bsYear ? '?year=' + bsYear : ''))); }

export async function show() {
  if (!bsData) await load();
}

function editCell(td) {
  if (td.querySelector('input')) return;
  const { item, m, field } = td.dataset, row = bsRows[item], i = +m;
  const current = field === 'value' ? row.months[i] : field === 'quantity' ? row.quantity[i] : row.memo[i];
  const inp = document.createElement('input');
  inp.value = current == null ? '' : field === 'value' ? fixed(current / 100, 2) : field === 'quantity' ? qty(current) : amt(current);
  td.textContent = ''; td.appendChild(inp); inp.focus(); inp.select();
  let done = false;
  const finish = async save => {
    if (done) return; done = true;
    if (!save) return render(bsData);
    const raw = inp.value.replace(/[£,\s]/g, '').replace(/^\((.*)\)$/, '-$1');  // "(58.28)" means negative
    const n = raw === '' ? null : Number(raw);
    if (raw !== '' && !Number.isFinite(n)) { alert(`"${inp.value}" is not a number`); return render(bsData); }
    const body = { value_pence: row.months[i], quantity: row.quantity ? row.quantity[i] : null, memo_amount: row.memo ? row.memo[i] : null };
    if (field === 'value') body.value_pence = n == null ? null : Math.round(n * 100);
    else body[field === 'quantity' ? 'quantity' : 'memo_amount'] = n;
    // a quantity or memo without a value would be lost (clearing the value clears the cell), so keep a zero
    if (body.value_pence == null && (body.quantity != null || body.memo_amount != null)) body.value_pence = 0;
    try {
      const month = `${bsData.year}-${String(i + 1).padStart(2, '0')}`;
      render(await api(`/api/balances/${encodeURIComponent(item)}/${month}`, {
        method: 'PUT', headers: JSON_H, body: JSON.stringify(body)
      }));
      toast('Saved');
    } catch (e) { alert(e.message); render(bsData); }
  };
  inp.addEventListener('keydown', e => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
  inp.addEventListener('blur', () => finish(true));
}

export function setup() {
  $('#bsTable').addEventListener('click', e => {
    const btn = e.target.closest('button.arch');
    if (btn) return toggleArchived(btn, load);
    const group = e.target.closest('tr.group');
    if (group && group.dataset.g) return toggleGroup(group);
    const td = e.target.closest('td.edit');
    if (td) editCell(td);
  });
  $('#bsShowArch').onchange = () => syncArchived('#bsTable', '#bsShowArch');
  $('#bsOrphans').addEventListener('click', e => {
    const btn = e.target.closest('button[data-act]');
    if (btn) orphanAction(btn);
  });
  $('#bsYear').onchange = () => { bsYear = +$('#bsYear').value; load().catch(e => alert(e.message)); };
}
