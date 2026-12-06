/* Helpers used by more than one page: DOM lookup, escaping, money formatting, the API call,
   the toast, and the click-to-edit cell used by the Dashboard and Budget tables. */

export const $ = s => document.querySelector(s);
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const num = p => (Math.abs(p) / 100).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const money = p => p === 0 ? '–' : (p < 0 ? `(${num(p)})` : num(p));   // spending in brackets, like your sheet
export const monthName = ym => `${MONTHS[+ym.slice(5) - 1]} ${ym.slice(0, 4)}`;   // '2026-02' -> 'Feb 2026'
export const NONE = '__none__';                // the "uncategorised" category filter (UNCATEGORISED in backend/server.py)
export const JSON_H = { 'Content-Type': 'application/json' };

export async function api(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch { } throw new Error(m); }
  return r.json();
}
export function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 2200); }
export function setCoverage(c) { $('#cov').textContent = `${c.uncategorised.toLocaleString('en-GB')} of ${c.total.toLocaleString('en-GB')} transactions uncategorised`; }

// a group heading row (data-g="g0") shows or hides the rows that carry its id as a class
export function toggleGroup(group) {
  const rows = group.closest('table').querySelectorAll('.' + group.dataset.g);
  rows.forEach(r => r.hidden = !r.hidden);
  group.classList.toggle('collapsed', !!rows[0]?.hidden);      // turns the row's caret
}

export function inlineEdit(td, initial, onSave, onCancel) {      // Enter/blur saves, Escape cancels
  const inp = document.createElement('input');
  inp.value = initial; td.textContent = ''; td.appendChild(inp); inp.focus(); inp.select();
  let done = false;
  const finish = async save => {
    if (done) return; done = true;
    if (!save) return onCancel();
    try { await onSave(inp.value.replace(/[£,\s]/g, '')); } catch (e) { alert(e.message); onCancel(); }
  };
  inp.addEventListener('keydown', e => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
  inp.addEventListener('blur', () => finish(true));
}
