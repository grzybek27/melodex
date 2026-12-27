// Podgląd przebiegu aktualizacji Melodexa i kontenera separacji, obok siebie: to samo, co wypisuje „update” w konsoli kontenera.
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from './icons.js';

const EVERY = 2000;
const PARTS = {
  melodex: { name: 'Melodex', hint: 'To samo pokaże „update --log” w konsoli kontenera, także gdy strona nie działa.' },
  stems: { name: 'Melodex Stems', hint: 'To samo pokaże „update --log” w konsoli kontenera separacji.' },
};

/** Jedna konsola: {el, start(), stop()}. Odświeża się od start() do stop(). */
function pane(part, signal) {
  const { name, hint } = PARTS[part];
  const pre = h('pre', { tabindex: '0', role: 'log', 'aria-label': `Przebieg aktualizacji: ${name}`, 'aria-live': 'off', testid: `update-log-${part}` });
  const note = h('p.hint', { role: 'status', testid: `update-log-note-${part}` });
  const copy = h('button.btn.sm', { type: 'button', testid: `update-log-copy-${part}`, 'aria-label': `Kopiuj przebieg: ${name}`, text: 'Kopiuj', hidden: true });
  const el = h('div.console-pane', { testid: `update-console-${part}` }, h('div.console-head', h('h3', { text: name }), copy), pre, note);
  let timer = 0, turn = 0, text = null, active = false;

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
      const r = await api.updateLog(part, signal);
      if (mine !== turn) return;
      draw(r.text);
      note.textContent = hint;
    } catch (e) {
      if (signal.aborted || mine !== turn) return;
      if (e.status === 401) { note.textContent = 'Zaloguj się ponownie, żeby zobaczyć przebieg.'; return; }
      if (part === 'stems' && [409, 503].includes(e.status)) {
        note.textContent = e.status === 409 ? `${e.message}.` : `${e.message}. W trakcie jego aktualizacji to normalne, podgląd wróci sam.`;
      } else note.textContent = 'Strona uruchamia się ponownie. Podgląd wróci sam. Gdyby nie wracał przez kilka minut, wpisz „update --log” w konsoli kontenera.';
    }
    timer = setTimeout(load, EVERY);
  }
  function stop() { active = false; turn++; clearTimeout(timer); }
  signal.addEventListener('abort', stop);
  copy.addEventListener('click', async () => {
    getSelection().selectAllChildren(pre); // schowek przez navigator działa tylko po HTTPS
    let ok = true;
    try { await navigator.clipboard.writeText(text); } catch { ok = document.execCommand('copy'); }
    copy.textContent = ok ? 'Skopiowano' : 'Zaznaczono, użyj Ctrl+C';
    setTimeout(() => { copy.textContent = 'Kopiuj'; }, 2000);
  });
  return { el, stop, start() { if (active) return; active = true; text = null; load(); } };
}

/** updateConsole(signal) -> {toggle, el, open(), withStems(czy jest kontener separacji)} */
export function updateConsole(signal) {
  const panes = { melodex: pane('melodex', signal), stems: pane('stems', signal) };
  panes.stems.el.hidden = true;
  const el = h('div.console', { id: 'update-console', testid: 'update-console', hidden: true }, panes.melodex.el, panes.stems.el);
  const label = h('span', { text: 'Pokaż przebieg' });
  const toggle = h('button.btn', { type: 'button', testid: 'update-log-toggle', 'aria-expanded': 'false', 'aria-controls': 'update-console' }, icon('bars'), label);

  const sync = () => { for (const p of Object.values(panes)) { if (el.hidden || p.el.hidden) p.stop(); else p.start(); } };
  function show(on) {
    el.hidden = !on;
    toggle.setAttribute('aria-expanded', String(on));
    label.textContent = on ? 'Ukryj przebieg' : 'Pokaż przebieg';
    sync();
  }
  toggle.addEventListener('click', () => show(el.hidden));
  return { toggle, el, open: () => { if (el.hidden) show(true); }, withStems: (on) => { panes.stems.el.hidden = !on; sync(); } };
}
