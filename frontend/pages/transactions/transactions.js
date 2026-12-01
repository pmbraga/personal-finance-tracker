/* Transactions tab: search, filter and label transactions one page at a time. */
import { $, esc, num, NONE, JSON_H, api, toast, setCoverage } from '../../shared/util.js';
import { state, showTab } from '../../shared/state.js';

// Account keys are lower-case in the database; show them tidily. Add overrides here as needed.
const ACCOUNT_NAMES = { amex: 'Amex', trading212: 'Trading 212' };
const accountName = a => ACCOUNT_NAMES[a] || a.charAt(0).toUpperCase() + a.slice(1);
const SOURCE_NAMES = { manual: 'manual', transfer: 'transfer', rule: 'rule', bank_map: 'bank' };
const sourceName = s => SOURCE_NAMES[s] || s || '–';

const T = { search: '', account: '', month: '', category: '', sort: 'date_desc', offset: 0, limit: 100 };
const filters = { search: '#search', account: '#account', month: '#month', category: '#category', sort: '#sort' };
let catOptions = '';

export async function load() {
  const d = await api('/api/transactions?' + new URLSearchParams(T));
  $('#txBody').innerHTML = d.rows.map(r => `
<tr data-id="${esc(r.txn_id)}">
  <td>${esc(r.date)}</td><td>${esc(accountName(r.account))}</td>
  <td class="desc" title="${esc(r.misc || '')}">${esc(r.description)}</td>
  <td class="n ${r.amount_pence < 0 ? 'neg' : 'pos'}">${r.amount_pence < 0 ? '-' : ''}${num(r.amount_pence)}</td>
  <td><select class="cat ${r.category ? '' : 'empty'}" data-v="${esc(r.category || '')}">${catOptions}</select></td>
  <td><span class="badge ${r.source || ''}">${esc(sourceName(r.source))}</span></td>
</tr>`).join('') || '<tr><td colspan="6" style="padding:16px;color:var(--muted)">No transactions match.</td></tr>';
  document.querySelectorAll('#txBody select.cat').forEach(s => {
    if (s.dataset.v && ![...s.options].some(o => o.value === s.dataset.v))
      s.add(new Option(s.dataset.v + ' (not in categories.json)', s.dataset.v));
    s.value = s.dataset.v;
  });
  const from = d.total ? T.offset + 1 : 0, to = T.offset + d.rows.length;
  $('#pageInfo').textContent = `${from}–${to} of ${d.total.toLocaleString()}`;
  $('#prev').disabled = T.offset === 0; $('#next').disabled = to >= d.total;
}
export const show = load;

async function save(sel) {
  const row = sel.closest('tr'), value = sel.value;
  try {
    const r = await api('/api/transactions/' + encodeURIComponent(row.dataset.id), {
      method: 'PATCH', headers: JSON_H,
      body: JSON.stringify({ category: value || null, apply_to_merchant: $('#bulk').checked && !!value })
    });
    state.pnlDirty = true; setCoverage(r.coverage);
    if (r.updated > 1 || !value) { await load(); toast(r.updated > 1 ? `Labelled ${r.updated} transactions` : 'Back to automatic'); }
    else {
      const src = r.transaction.source;
      const b = row.querySelector('.badge'); b.textContent = sourceName(src); b.className = 'badge ' + (src || '');
      sel.classList.toggle('empty', !r.transaction.category); toast('Saved');
    }
  } catch (e) { alert(e.message); await load(); }
}

function syncControls() { for (const [k, sel] of Object.entries(filters)) $(sel).value = T[k]; }

// Open this tab with some filters set, e.g. from a P&L cell: open({ category: 'Rent', month: '2026-01' })
export function open(f) { Object.assign(T, { search: '', account: '', month: '', category: '', offset: 0 }, f); syncControls(); showTab('tx'); }

export function init(meta) {
  $('#account').innerHTML += meta.accounts.map(a => `<option value="${esc(a)}">${esc(accountName(a))}</option>`).join('');
  const groups = meta.groups.map(g =>
    `<optgroup label="${esc(g.group)}">${g.categories.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('')}</optgroup>`).join('');
  catOptions = '<option value="">— uncategorised —</option>' + groups;
  $('#category').innerHTML = `<option value="">All categories</option><option value="${NONE}">Uncategorised only</option>` + groups;
  syncControls();
}

export function setup() {
  $('#txBody').addEventListener('change', e => { if (e.target.matches('select.cat')) save(e.target); });
  let timer;
  for (const [k, sel] of Object.entries(filters))
    $(sel).addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { T[k] = $(sel).value; T.offset = 0; load(); }, k === 'search' ? 250 : 0); });
  $('#clear').onclick = () => { Object.assign(T, { search: '', account: '', month: '', category: '', offset: 0 }); syncControls(); load(); };
  $('#prev').onclick = () => { T.offset = Math.max(0, T.offset - T.limit); load(); };
  $('#next').onclick = () => { T.offset += T.limit; load(); };
}
