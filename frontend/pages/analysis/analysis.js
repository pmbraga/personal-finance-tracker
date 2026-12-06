/* Analysis tab: the Streamlit app (frontend/analysis_app.py) shown in a frame.
   Change the page in Python; nothing here needs editing. */
import { $ } from '../../shared/util.js';

const ANALYSIS_PORT = 8501;                  // must match ANALYSIS_PORT in backend/server.py

// While focus is inside the frame the <iframe> matches no :focus selector, so mark it for the focus ring
export function setup() {
  const frame = $('#analysisFrame');
  addEventListener('blur', () => setTimeout(() => frame.classList.toggle('has-focus', document.activeElement === frame)));
  addEventListener('focus', () => frame.classList.remove('has-focus'));
}

export async function show() {
  if ($('#analysisFrame').src) return;        // load the Streamlit page the first time only
  $('#analysisFrame').src = `${location.protocol}//${location.hostname}:${ANALYSIS_PORT}/?embed=true&embed_options=` +
    (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark_theme' : 'light_theme');   // match this page's light/dark
}
