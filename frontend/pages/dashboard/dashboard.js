/* Dashboard tab: headline tiles, a card per category group, and notes. */
import { $, esc, MONTHS, num, money, monthName, JSON_H, api, toast, inlineEdit } from '../../shared/util.js';
import { state } from '../../shared/state.js';

// Card order, three per row. Groups not listed here follow in categories.json order.
const DASH_ORDER = ['Bills', 'Entertainment', 'Income', 'Shopping', 'Transport', 'Food', 'Other', 'Services'];
const MIN_CARD = 440;                                  // px; the two-column cards. Bills (five columns) takes a row of its own

let dashYear, dashThrough, dashData = null, noteId = null, shownNoteId = null, noteTimer, deleteArmed;
const fmtDate = iso => new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });

function render(d) {
  dashData = d; dashYear = d.year; dashThrough = d.through;
  const range = `${MONTHS[0]}–${MONTHS[d.through - 1]} ${d.year}`, bs = d.balance_sheet;
  const asAt = bs.month ? `as at ${monthName(bs.month)}` : 'no balance sheet entries yet';
  const tile = (label, value, sub, cls = '') =>
    `<div class="tile ${cls}"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;
  $('#tiles').innerHTML =
    tile('Income', num(d.income.ytd), range) +
    tile('Expenses', num(d.expenses.ytd), range) +
    tile('Net cash flow', `<span class="${d.net.ytd < 0 ? 'neg' : 'pos'}">${money(d.net.ytd)}</span>`, range, 'lead') +
    tile('Average expenses', num(d.expenses.average), `per month over ${d.through} month${d.through > 1 ? 's' : ''}`) +
    tile('Average discretionary', num(d.discretionary.average), 'per month, excluding bills') +
    tile('Savings', money(d.savings.amount), `to end ${monthName(d.savings.through)}`) +
    tile('Net assets', bs.net == null ? '–' : money(bs.net), asAt) +
    (d.uncategorised.ytd ? tile('Uncategorised', num(d.uncategorised.ytd), 'not included in the totals', 'warn') : '');

  const cells = (r, budget, editable) => {
    let h = `<td class="n">${money(r.ytd)}</td><td class="n">${money(r.average)}</td>`;
    if (budget) {                                   // Bills only: expected per month and how the average compares
      const exp = r.expected, over = exp == null ? null : -r.average - exp;   // positive = spending more than expected
      h += `<td class="n${editable ? ' edit' : ''}"${editable ? ` data-cat="${esc(r.category)}"` : ''}>${exp == null ? '' : num(exp)}</td>`;
      h += `<td class="n ${over > 0 ? 'neg' : over < 0 ? 'pos' : ''}">${over == null ? '' : money(-over)}</td>`;
    }
    return h;
  };
  const rank = g => { const i = DASH_ORDER.indexOf(g.group); return i < 0 ? DASH_ORDER.length : i; };
  const ordered = [...d.groups].sort((a, b) => rank(a) - rank(b) || d.groups.indexOf(a) - d.groups.indexOf(b));
  $('#dashTables').innerHTML = ordered.map(g => {
    const budget = 'expected' in g;
    const colgroup = '<colgroup>' + (budget ? [28, 18, 18, 18, 18] : [44, 28, 28]).map(w => `<col style="width:${w}%">`).join('') + '</colgroup>';
    return `<div class="card${budget ? ' wide' : ''}"><h2><span>${esc(g.group)}</span><span class="badge">${g.kind === 'income' ? 'income' : g.fixed ? 'fixed' : 'discretionary'}</span></h2>
      <div class="wrap"><table>${colgroup}<thead><tr><th>Category</th><th class="n">Total</th><th class="n">Monthly avg</th>${budget ? '<th class="n">Expected</th><th class="n" title="Expected minus the monthly average: red when spending more than expected">Diff</th>' : ''}</tr></thead>
      <tbody>${g.rows.map(r => `<tr><th>${esc(r.category)}</th>${cells(r, budget, true)}</tr>`).join('')}</tbody></table></div>
      <table>${colgroup}<tbody><tr class="total"><th>Total</th>${cells(g, budget, false)}</tr></tbody></table></div>`;
  }).join('');

  layoutCards();
  $('#dashThrough').innerHTML = MONTHS.map((m, i) => `<option value="${i + 1}"${i + 1 === d.through ? ' selected' : ''}>${m}</option>`).join('');
  if (!$('#dashYear').options.length) $('#dashYear').innerHTML = state.meta.years.map(y => `<option>${y}</option>`).join('');
  $('#dashYear').value = d.year;
  renderNoteList(d.notes).catch(e => alert(e.message));
}

function layoutCards() {          // how many cards fit per row, a row of its own for a wide card, and centre a short row
  const box = $('#dashTables'), list = [...box.children];
  if (!list.length) return;
  const cols = Math.max(1, Math.floor((box.clientWidth + 16) / (MIN_CARD + 16)));   // 16: the .cards gap
  box.style.setProperty('--cols', cols);
  const rows = [];
  let run = [];
  for (const c of list) {
    c.style.gridColumn = ''; c.style.minHeight = '';
    if (c.classList.contains('wide')) { if (run.length) rows.push(run); rows.push([c]); run = []; }
    else { run.push(c); if (run.length === cols) { rows.push(run); run = []; } }
  }
  if (run.length) rows.push(run);
  for (const row of rows) {
    if (row[0].classList.contains('wide')) { row[0].style.gridColumn = '1 / -1'; continue; }
    if (row.length < cols) row[0].style.gridColumn = `${cols - row.length + 1} / span 2`;   // centre a short row
    const tallest = Math.max(...row.map(c => c.offsetHeight));   // cards in a row share the tallest height,
    for (const c of row) c.style.minHeight = tallest + 'px';     // so their total rows line up
  }
}

export async function load() {
  const q = new URLSearchParams();
  if (dashYear) q.set('year', dashYear);
  if (dashThrough) q.set('through', dashThrough);
  render(await api('/api/dashboard?' + q));
}
export const show = load;

/* notes: a dated list, one shown at a time; title saves on change, body saves as you type */
const noteLabel = n => `${n.title} · ${n.created_at.slice(0, 10)}`;
async function renderNoteList(notes) {
  if (!notes.some(n => n.note_id === noteId)) noteId = notes.length ? notes[0].note_id : null;
  $('#noteSelect').innerHTML = notes.length
    ? notes.map(n => `<option value="${n.note_id}"${n.note_id === noteId ? ' selected' : ''}>${esc(noteLabel(n))}</option>`).join('')
    : '<option value="">No notes yet</option>';
  if (noteId !== shownNoteId) await showNote(noteId);   // don't reload the one being edited
}
async function showNote(id) {
  noteId = shownNoteId = id;
  const t = $('#noteTitle'), b = $('#noteBody');
  t.disabled = b.disabled = $('#noteDelete').disabled = !id;
  if (!id) { t.value = b.value = ''; $('#noteMeta').textContent = ''; return; }
  const n = await api('/api/notes/' + id);
  t.value = n.title; b.value = n.body; noteMeta(n);
}
const noteMeta = n => $('#noteMeta').textContent = `Created ${fmtDate(n.created_at)} · saved ${fmtDate(n.updated_at)}`;
async function saveNote(fields) {
  if (!noteId) return;
  const n = await api('/api/notes/' + noteId, { method: 'PUT', headers: JSON_H, body: JSON.stringify(fields) });
  noteMeta(n);
  if ('title' in fields) $('#noteSelect').selectedOptions[0].textContent = noteLabel(n);
}

export function setup() {
  $('#dashYear').onchange = () => { dashYear = +$('#dashYear').value; dashThrough = null; load().catch(e => alert(e.message)); };
  $('#dashThrough').onchange = () => { dashThrough = +$('#dashThrough').value; load().catch(e => alert(e.message)); };
  let resizeTimer;
  addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(layoutCards, 100); });

  $('#dashTables').addEventListener('click', e => {          // edit a Bills "Expected" amount
    const td = e.target.closest('td.edit');
    if (!td || td.querySelector('input')) return;
    const cat = td.dataset.cat, row = dashData.groups.find(g => 'expected' in g).rows.find(r => r.category === cat);
    inlineEdit(td, row.expected == null ? '' : num(row.expected), async raw => {
      const n = raw === '' ? null : Number(raw);
      if (raw !== '' && !Number.isFinite(n)) throw new Error(`"${raw}" is not a number`);
      await api('/api/budgets/' + encodeURIComponent(cat), {
        method: 'PUT', headers: JSON_H,
        body: JSON.stringify({ monthly_pence: n == null ? null : Math.round(Math.abs(n) * 100) })
      });
      await load(); toast('Saved');
    }, () => render(dashData));
  });

  $('#noteSelect').onchange = () => showNote(+$('#noteSelect').value || null).catch(e => alert(e.message));
  $('#noteTitle').addEventListener('change', () => saveNote({ title: $('#noteTitle').value }).catch(e => alert(e.message)));
  $('#noteBody').addEventListener('input', () => {
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => saveNote({ body: $('#noteBody').value }).catch(e => alert(e.message)), 600);
  });
  $('#noteBody').addEventListener('blur', () => { clearTimeout(noteTimer); saveNote({ body: $('#noteBody').value }).catch(e => alert(e.message)); });
  $('#noteNew').onclick = async () => {
    try {
      const title = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
      noteId = (await api('/api/notes', { method: 'POST', headers: JSON_H, body: JSON.stringify({ title }) })).note_id;
      await renderNoteList((await api('/api/notes')).notes);
      $('#noteTitle').focus(); $('#noteTitle').select();
    } catch (e) { alert(e.message); }
  };
  $('#noteDelete').onclick = async () => {                  // two clicks within 3 seconds, no dialog
    const b = $('#noteDelete');
    if (!deleteArmed) {
      b.textContent = 'Confirm delete';
      deleteArmed = setTimeout(() => { deleteArmed = null; b.textContent = 'Delete'; }, 3000);
      return;
    }
    clearTimeout(deleteArmed); deleteArmed = null; b.textContent = 'Delete';
    try {
      await api('/api/notes/' + noteId, { method: 'DELETE' });
      noteId = shownNoteId = null;
      await renderNoteList((await api('/api/notes')).notes);
      toast('Note deleted');
    } catch (e) { alert(e.message); }
  };
}
