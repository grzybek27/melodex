// Podgląd przebiegu aktualizacji Melodexa i kontenera separacji: to samo, co wypisuje „update” w konsoli kontenera.
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from './icons.js';

const EVERY = 2000;
const PARTS = {
  melodex: { name: 'Melodex', hint: 'To samo pokaże „update --log” w konsoli kontenera, także gdy strona nie działa.' },
  stems: { name: 'Melodex Stems', hint: 'To samo pokaże „update --log” w konsoli kontenera separacji.' },
};

/** updateConsole(signal) -> {toggle, el, open(), withStems(czy jest kontener separacji)}; odświeża się, dopóki jest otwarty. */
export function updateConsole(signal) {
  const pre = h('pre', { tabindex: '0', role: 'log', 'aria-label': 'Przebieg aktualizacji', 'aria-live': 'off', testid: 'update-log' });
  const note = h('p.hint', { role: 'status', testid: 'update-log-note' });
  const copy = h('button.btn.sm', { type: 'button', testid: 'update-log-copy', text: 'Kopiuj' });
  let part = 'melodex';
  const tabs = Object.entries(PARTS).map(([id, p]) => h('button', { type: 'button', testid: `update-log-${id}`, 'aria-pressed': String(id === part), text: p.name, on: { click: () => pick(id) } }));
  const picker = h('div.segmented', { role: 'group', 'aria-label': 'Kontener', testid: 'update-log-part', hidden: true }, tabs);
  const el = h('div.console', { id: 'update-console', testid: 'update-console', hidden: true }, picker, pre, h('div.console-foot', note, copy));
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
      const r = await api.updateLog(part, signal);
      if (mine !== turn || el.hidden) return;
      draw(r.text);
      note.textContent = PARTS[part].hint;
    } catch (e) {
      if (signal.aborted || mine !== turn || el.hidden) return;
      if (e.status === 401) { note.textContent = 'Zaloguj się ponownie, żeby zobaczyć przebieg.'; return; }
      if (part === 'stems' && [409, 503].includes(e.status)) {
        note.textContent = e.status === 409 ? `${e.message}.` : `${e.message}. W trakcie jego aktualizacji to normalne, podgląd wróci sam.`;
      } else note.textContent = 'Strona uruchamia się ponownie. Podgląd wróci sam. Gdyby nie wracał przez kilka minut, wpisz „update --log” w konsoli kontenera.';
    }
    timer = setTimeout(load, EVERY);
  }
  function show(on) {
    el.hidden = !on;
    toggle.setAttribute('aria-expanded', String(on));
    label.textContent = on ? 'Ukryj przebieg' : 'Pokaż przebieg';
    if (on) { text = null; load(); } else { turn++; clearTimeout(timer); }
  }
  function pick(id) {
    part = id;
    Object.keys(PARTS).forEach((k, i) => tabs[i].setAttribute('aria-pressed', String(k === id)));
    note.textContent = '';
    pre.textContent = '';
    copy.hidden = true;
    text = null;
    load();
  }
  toggle.addEventListener('click', () => show(el.hidden));
  copy.addEventListener('click', async () => {
    getSelection().selectAllChildren(pre); // schowek przez navigator działa tylko po HTTPS
    let ok = true;
    try { await navigator.clipboard.writeText(text); } catch { ok = document.execCommand('copy'); }
    copy.textContent = ok ? 'Skopiowano' : 'Zaznaczono, użyj Ctrl+C';
    setTimeout(() => { copy.textContent = 'Kopiuj'; }, 2000);
  });
  return { toggle, el, open: () => { if (el.hidden) show(true); }, withStems: (on) => { picker.hidden = !on; if (!on && part === 'stems') pick('melodex'); } };
}
