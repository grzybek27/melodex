// Link tylko do odczytu z przyciskiem „Kopiuj”.
import { h } from '../util.js';

/** Schowek przez navigator.clipboard działa tylko po HTTPS, a Melodex zwykle stoi w sieci domowej po HTTP. */
async function copy(input) {
  input.select();
  try { await navigator.clipboard.writeText(input.value); return true; } catch { return document.execCommand('copy'); }
}

/** Kopiuje dowolny tekst, także po HTTP; fokus wraca tam, gdzie był. */
export async function copyText(text) {
  const was = document.activeElement;
  const input = h('textarea.sr-only', { readOnly: true, tabindex: '-1', 'aria-hidden': 'true' });
  input.value = text;
  document.body.append(input);
  try { return await copy(input); } finally { input.remove(); was?.focus({ preventScroll: true }); }
}

/** Pełny adres strony dla ścieżki routera, np. „#/shared/abc”. */
export const pageUrl = (path) => `${location.origin}${location.pathname}${location.search}${path}`;

/** copyField('#/shared/abc', {label, testid, hint}) -> element; przycisk ma testid „{testid}-copy”. */
export function copyField(path, { label, testid, hint }) {
  const input = h('input.field', { type: 'text', readOnly: true, value: pageUrl(path), 'aria-label': label, testid: `${testid}-url` });
  const btn = h('button.btn', { type: 'button', testid: `${testid}-copy`, text: 'Kopiuj' });
  btn.addEventListener('click', async () => { btn.textContent = (await copy(input)) ? 'Skopiowano' : 'Zaznaczono, użyj Ctrl+C'; });
  return h('div.copy-field', input, btn, hint ? h('p.hint', { text: hint }) : null);
}
