/* The app shell: puts each page into its <section>, switches tabs, and runs the header buttons.

   Every page lives in pages/<folder>/ as <folder>.html (its markup), <folder>.css (its styles,
   linked from index.html) and <folder>.js, a module that may export:
     setup()      once, after its markup is in place: attach event handlers
     init(meta)   once, after /api/meta has loaded: fill year / account / category lists
     show()       each time its tab is opened: load or refresh its data
   Code used by several pages is in shared/. */
import { $, esc, api, toast, setCoverage } from './shared/util.js';
import { state, setNavigator } from './shared/state.js';
import * as dashboard from './pages/dashboard/dashboard.js';
import * as pnl from './pages/pnl/pnl.js';
import * as balanceSheet from './pages/balance-sheet/balance-sheet.js';
import * as budget from './pages/budget/budget.js';
import * as analysis from './pages/analysis/analysis.js';
import * as transactions from './pages/transactions/transactions.js';

// tab name (its <section> id, its nav button's data-tab and the #hash in the URL) -> [folder, module]
const PAGES = {
  dash: ['dashboard', dashboard],
  pnl: ['pnl', pnl],
  bs: ['balance-sheet', balanceSheet],
  budget: ['budget', budget],
  analysis: ['analysis', analysis],
  tx: ['transactions', transactions],
};
let tab = 'pnl';

function showTab(name) {
  tab = name;
  history.replaceState(null, '', '#' + name);     // so a tab can be bookmarked or reloaded
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  for (const id in PAGES) $('#' + id).hidden = name !== id;
  return PAGES[name][1].show();
}
const openTab = name => showTab(name).catch(e => alert(e.message));
setNavigator(openTab);

document.querySelectorAll('.tab').forEach(b => b.onclick = () => openTab(b.dataset.tab));
// the year shown on the Balance Sheet tab when that is open, otherwise the P&L year
$('#exportXlsx').onclick = () => {
  location.href = '/api/export.xlsx?year=' + (tab === 'bs' && balanceSheet.currentYear() ? balanceSheet.currentYear() : pnl.currentYear());
};
$('#rerun').onclick = async () => {
  try {
    const r = await api('/api/recategorise', { method: 'POST' });
    setCoverage(r.coverage); state.pnlDirty = true; toast('Rules re-applied');
    openTab(tab === 'bs' ? 'pnl' : tab);
  } catch (e) { alert(e.message); }
};

(async function init() {
  try {
    await Promise.all(Object.entries(PAGES).map(async ([id, [folder]]) => {
      const file = `pages/${folder}/${folder}.html`, r = await fetch(file);
      if (!r.ok) throw new Error(`Could not load ${file}`);
      $('#' + id).innerHTML = await r.text();
    }));
    for (const [, page] of Object.values(PAGES)) page.setup?.();
    state.meta = await api('/api/meta');
    for (const [, page] of Object.values(PAGES)) page.init?.(state.meta);
    setCoverage(state.meta.coverage);
    const wanted = location.hash.slice(1);
    await showTab(wanted in PAGES && $(`.tab[data-tab="${wanted}"]:not(:disabled)`) ? wanted : 'pnl');
  } catch (e) { $('main').innerHTML = `<p class="err">${esc(e.message)}</p>`; }
})();
