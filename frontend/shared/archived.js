/* Archived rows on the P&L and Balance Sheet: hidden on screen, still counted in the totals.
   The list is kept in config/archived.json (see backend/archived.py). */
import { $, esc, api, toast, JSON_H } from './util.js';

export const archBtn = (tab, name, on) =>
  `<button class="arch" data-tab="${tab}" data-name="${esc(name)}" title="${on ? 'Show this row again' : 'Hide this row; it still counts in the totals'}">${on ? 'Unarchive' : 'Archive'}</button>`;

export function syncArchived(table, box) {   // hide archived rows unless "Show archived" is ticked
  const n = $(table).querySelectorAll('tr.archived button.arch').length;
  $(table).classList.toggle('hide-archived', !$(box).checked);
  $(box).parentElement.hidden = !n && !$(box).checked;
  $(box).nextElementSibling.textContent = `Show archived (${n})`;
}

export async function toggleArchived(btn, reload) {   // reload: the page's load(), to redraw it
  const { tab, name } = btn.dataset, on = !btn.closest('tr').classList.contains('archived');
  try {
    await api('/api/archived/' + tab, { method: 'PUT', headers: JSON_H, body: JSON.stringify({ name, archived: on }) });
    await reload();
    toast(on ? `Archived ${name}` : `${name} is shown again`);
  } catch (e) { alert(e.message); }
}
