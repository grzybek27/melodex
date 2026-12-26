// Podgląd przebiegu aktualizacji Melodexa: to samo, co wypisuje „update” w konsoli kontenera.
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from './icons.js';

const EVERY = 2000;
const HINT = 'To samo pokaże „update --log” w konsoli kontenera, także gdy strona nie działa.';

/** updateConsole(signal) -> {toggle, el, open()}; odświeża się, dopóki jest otwarty. */
export function updateConsole(signal) {
  const pre = h('pre', { tabindex: '0', role: 'log', 'aria-label': 'Przebieg aktualizacji', 'aria-live': 'off', testid: 'update-log' });
  const note = h('p.hint', { role: 'status', testid: 'update-log-note' });
  const copy = h('button.btn.sm', { type: 'button', testid: 'update-log-copy', text: 'Kopiuj' });
  const el = h('div.console', { id: 'update-console', testid: 'update-console', hidden: true }, pre, h('div.console-foot', note, copy));
  const label = h('span', { text: 'Pokaż przebieg' });
  const toggle = h('button.btn', { type: 'button', testid: 'update-log-toggle', 'aria-expanded': 'false', 'aria-controls': 'update-console' }, icon('bars'), label);
  let timer = 0, turn = 0, text = null;
  signal.addEventListener('abort', () => clearTimeout(timer));

  function draw(next) {
    if (next === text) return;
    const atEnd = text === null || pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40; // kto przewinął wyżej, czyta dalej w spokoju
    text = next;
    pre.textContent = text || 'Nie ma jeszcze zapisu. Pojawi się przy następnej aktualizacji.';
    copy.hidden = !text;
    if (atEnd) pre.scrollTop = pre.scrollHeight;
  }
  async function load() {
    const mine = ++turn;
    clearTimeout(timer);
    try {
      const r = await api.updateLog(signal);
      if (mine !== turn || el.hidden) return;
      draw(r.text);
      note.textContent = HINT;
    } catch (e) {
      if (signal.aborted || mine !== turn || el.hidden) return;
      if (e.status === 401) { note.textContent = 'Zaloguj się ponownie, żeby zobaczyć przebieg.'; return; }
      note.textContent = 'Strona uruchamia się ponownie. Podgląd wróci sam. Gdyby nie wracał przez kilka minut, wpisz „update --log” w konsoli kontenera.';
    }
    timer = setTimeout(load, EVERY);
  }
  function show(on) {
    el.hidden = !on;
    toggle.setAttribute('aria-expanded', String(on));
    label.textContent = on ? 'Ukryj przebieg' : 'Pokaż przebieg';
    if (on) { text = null; load(); } else { turn++; clearTimeout(timer); }
  }
  toggle.addEventListener('click', () => show(el.hidden));
  copy.addEventListener('click', async () => {
    getSelection().selectAllChildren(pre); // schowek przez navigator działa tylko po HTTPS
    let ok = true;
    try { await navigator.clipboard.writeText(text); } catch { ok = document.execCommand('copy'); }
    copy.textContent = ok ? 'Skopiowano' : 'Zaznaczono, użyj Ctrl+C';
    setTimeout(() => { copy.textContent = 'Kopiuj'; }, 2000);
  });
  return { toggle, el, open: () => { if (el.hidden) show(true); } };
}
