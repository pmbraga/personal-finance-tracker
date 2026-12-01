/* State shared between pages. app.js fills it in; pages read it. */

export const state = {
  meta: null,          // /api/meta: groups and categories, accounts, years, coverage
  pnlDirty: true,      // the P&L needs reloading (a label changed or the rules were re-run)
};

// Switching tabs is owned by app.js; pages call showTab() (e.g. the P&L opening Transactions).
let navigate = () => { };
export const setNavigator = f => { navigate = f; };
export const showTab = name => navigate(name);
