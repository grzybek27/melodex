// Ustawienia → „Kolejka”: co liczy kontener separacji i co czeka (docs/API.md, /api/settings/stems/queue).
import { api } from '../api.js';
import { h, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';

const BUSY_MS = 3000, IDLE_MS = 10000;
const SHOWN = 10; // reszta po kliknięciu „Pokaż wszystkie”
const UNAVAILABLE = {
  offline: 'Kontener separacji nie odpowiada.',
  not_installed: 'Kontener separacji nie jest zainstalowany. Instrukcja jest niżej, w karcie „Kontener separacji”.',
  outdated: 'Kontener separacji wymaga aktualizacji, żeby pokazać kolejkę. Uruchom w nim „update”.',
};
const KINDS = { stems: ['mic', 'Wokal i podkład'], lyrics: ['note', 'Tekst piosenki'] };

export function queueSettings(signal, onUnauthorized) {
  const list = h('ul.queue-list', { testid: 'queue-list' });
  const summary = h('p.muted', { testid: 'queue-summary', 'aria-live': 'polite' });
  const pause = h('button.btn', { type: 'button', testid: 'queue-pause' });
  const clear = h('button.btn', { type: 'button', testid: 'queue-clear' }, icon('trash'), 'Wyczyść kolejkę');
  const more = h('button.btn', { type: 'button', testid: 'queue-more' });
  const actions = h('div.set-actions', pause, clear, more);
  const body = h('div', spinner('Sprawdzanie kolejki…'));
  const root = h('section.card-panel', { testid: 'settings-queue' }, h('h2', { text: 'Kolejka' }),
    h('p.muted', { text: 'Rozdzielanie wokalu i rozpoznawanie tekstów. Kontener separacji liczy po jednym utworze.' }), body);
  let state = null, timer = 0, all = false, turn = 0, focus = null;
  signal.addEventListener('abort', () => clearTimeout(timer));

  /** Akcja z przycisku: odpowiedź serwera jest nowym stanem listy. */
  async function act(run, msg) {
    const mine = ++turn; // odświeżenie wysłane przed kliknięciem nie może cofnąć widoku
    clearTimeout(timer);
    focus = focused(); // zablokowany przycisk traci fokus, a po narysowaniu listy ma go odzyskać
    root.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    try { const s = await run(); if (!signal.aborted && mine === turn) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      toastError(e, msg);
      refresh();
    }
  }

  const focused = () => (root.contains(document.activeElement) ? [document.activeElement.dataset.testid, document.activeElement.closest('[data-key]')?.dataset.key] : null);

  function row(x) {
    const [ic, kind] = KINDS[x.kind];
    const running = x.status === 'processing', failed = x.status === 'error', pct = Math.round(x.progress * 100);
    const name = x.artist ? `${x.title} – ${x.artist}` : x.title || 'Utwór usunięty z biblioteki';
    const btn = (id, ico, label, run, msg) => h('button.icon-btn', { type: 'button', testid: id, title: label, 'aria-label': `${label}: ${name}`, onclick: () => act(run, msg) }, icon(ico));
    return h('li.queue-row', { testid: 'queue-row', class: failed ? 'failed' : '', 'data-key': `${x.kind}:${x.key}` }, icon(ic),
      h('div.queue-main',
        x.track_id ? h('a', { href: `#/t/${x.track_id}`, text: name }) : h('b', { text: name }),
        h('span.muted', { text: [x.part ? `${kind} (fragment)` : kind, running ? `${pct}%` : failed ? x.error || 'Nie udało się' : x.background ? 'czeka, przygotowywanie na zapas' : 'czeka'].join(', ') }),
        running ? h('div.progress', { role: 'progressbar', 'aria-label': `Postęp: ${name}`, 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('i', { style: { width: `${pct}%` } })) : null),
      x.status === 'queued' ? btn('queue-first', 'arrowUp', 'Zrób jako następny', () => api.stemsQueueFirst(x.kind, x.key), 'Nie udało się zmienić kolejności') : null,
      btn('queue-remove', 'close', running ? 'Przerwij' : 'Usuń z kolejki', () => api.stemsQueueRemove(x.kind, x.key), 'Nie udało się usunąć zadania'));
  }

  function unavailable(text) {
    body.replaceChildren(h('p.note', { testid: 'queue-offline' }, icon('info'), h('span', { text })));
    timer = setTimeout(refresh, IDLE_MS);
  }

  function draw(s) {
    clearTimeout(timer);
    if (s.state !== 'online') { unavailable(UNAVAILABLE[s.state]); return; }
    state = s;
    const waiting = s.items.filter((x) => x.status === 'queued').length + (s.total - s.items.length);
    const running = s.items.some((x) => x.status === 'processing'), failed = s.items.filter((x) => x.status === 'error').length;
    // Ktoś mógł w tym czasie przejść gdzie indziej: wtedy fokusu nie zabieramy.
    const back = document.activeElement === document.body ? focus : focused();
    focus = null;
    summary.textContent = s.total ? [
      s.paused ? (running ? 'Wstrzymana, kończy bieżący utwór' : 'Wstrzymana') : running ? 'Pracuje' : 'Zaraz ruszy',
      `czeka ${fmtNum(waiting)}`, failed ? `nieudane: ${fmtNum(failed)}` : ''].filter(Boolean).join(', ') + '.'
      : s.paused ? 'Wstrzymana i pusta.' : 'Pusta. Nic nie jest teraz liczone.';
    list.replaceChildren(...(all ? s.items : s.items.slice(0, SHOWN)).map(row));
    list.hidden = !s.items.length;
    pause.replaceChildren(icon(s.paused ? 'play' : 'pause'), s.paused ? 'Wznów' : 'Wstrzymaj');
    pause.disabled = clear.disabled = more.disabled = false;
    clear.hidden = !(waiting + failed);
    more.hidden = s.items.length <= SHOWN;
    more.textContent = all ? 'Pokaż mniej' : `Pokaż wszystkie (${fmtNum(s.items.length)})`;
    if (body.firstChild !== summary) body.replaceChildren(summary, list, actions);
    if (back?.[0]) {
      const from = back[1] ? [...list.children].find((li) => li.dataset.key === back[1]) : root;
      const btn = from?.querySelector(`[data-testid="${back[0]}"]`);
      (btn && !btn.hidden ? btn : pause).focus({ preventScroll: true });
    }
    clearTimeout(timer);
    timer = setTimeout(refresh, running || waiting ? BUSY_MS : IDLE_MS);
  }

  async function refresh() {
    const mine = turn;
    try { const s = await api.stemsQueue(signal); if (!signal.aborted && mine === turn) draw(s); } catch (e) {
      if (signal.aborted || mine !== turn) return;
      if (e.status === 401) { onUnauthorized(); return; }
      unavailable(e.message);
    }
  }

  pause.addEventListener('click', () => act(() => api.stemsQueuePause(!state.paused), 'Nie udało się zmienić stanu kolejki'));
  clear.addEventListener('click', () => {
    const n = state.items.filter((x) => x.status !== 'processing').length + (state.total - state.items.length);
    if (!window.confirm(`Usunąć z kolejki ${plural(n, 'zadanie', 'zadania', 'zadań')}? Bieżący utwór zostanie dokończony. Usunięte teksty nie wrócą do kolejki same.`)) return;
    act(async () => { const s = await api.stemsQueueClear(); toast('Wyczyszczono kolejkę', { type: 'ok' }); return s; }, 'Nie udało się wyczyścić kolejki');
  });
  more.addEventListener('click', () => { all = !all; draw(state); });
  refresh();
  return root;
}
