/* Analysis tab: the Streamlit app (frontend/analysis_app.py) shown in a frame.
   Change the page in Python; nothing here needs editing. */
import { $ } from '../../shared/util.js';

const ANALYSIS_PORT = 8501;                  // must match ANALYSIS_PORT in backend/server.py

export async function show() {
  if ($('#analysisFrame').src) return;        // load the Streamlit page the first time only
  $('#analysisFrame').src = `${location.protocol}//${location.hostname}:${ANALYSIS_PORT}/?embed=true&embed_options=` +
    (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark_theme' : 'light_theme');   // match this page's light/dark
}
