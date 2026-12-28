// Pulpit → „Pierwsze kroki”: krótka lista rzeczy do ustawienia w nowym sklepie (docs/API.md, /api/settings/first-steps).
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';

const access = (s) => (s.full ? 'Teraz całych utworów słucha każdy, kto założy konto.' : 'Teraz całych utworów słuchają tylko osoby, którym na to pozwolisz.');
/** Krok: [nazwa, po co, zdanie po zrobieniu, kategoria, `target` z settings-index.js]. */
const STEPS = {
  music: ['Folder z muzyką', () => 'Z niego sklep bierze utwory. Możesz też wgrać pliki przez stronę.', (s) => (s.tracks ? `W sklepie: ${nTracks(s.tracks)}.` : 'Trwa szukanie utworów w folderze.'), 'biblioteka', 'add-folder'],
  brand: ['Nazwa i logo', () => 'Klienci widzą je na górze strony, przy logowaniu i w e-mailach.', () => 'Sklep ma już własny wygląd.', 'sklep', 'brand-name'],
  mail: ['Poczta', () => 'Dzięki niej klient sam odzyska zapomniane hasło, a Ty dostaniesz wiadomość, gdy coś przestanie działać.', () => 'Sklep może wysyłać wiadomości.', 'konto', 'mail-host'],
  access: ['Kto może słuchać', access, access, 'uzytkownicy', 'defaults-full'],
};

/**
 * `go(target)`: kliknięcie prowadzące do ustawienia, `reload`: odświeża resztę pulpitu, `away`: gdzie trafia fokus, gdy lista znika.
 * Zwraca {card, toggle, draw(stan, kiedy o niego zapytano)}; listę i włącznik wstawia pulpit.
 */
export function firstSteps({ go, reload, away, onUnauthorized }) {
  let state = null, busy = false, changed = 0;
  const heading = h('h2', { text: 'Pierwsze kroki', tabindex: '-1' });
  const count = h('p.muted', { role: 'status', testid: 'steps-count' });
  const bar = h('div.progress', { 'aria-hidden': 'true' }, h('i'));
  const list = h('ol.steps-list', { testid: 'steps-list' });
  const hide = h('button.btn.sm.ghost', { type: 'button', testid: 'steps-hide', text: 'Ukryj listę', on: { click: () => save({ on: false }, 'Lista ukryta. Włączysz ją na dole Pulpitu.') } });
  const card = h('section.card-panel', { testid: 'settings-first-steps', hidden: true }, h('div.panel-head', h('div', heading, count), hide), bar, list);

  const on = h('input', { type: 'checkbox', testid: 'first-steps-on', disabled: true });
  on.addEventListener('change', () => save({ on: on.checked }));
  const toggle = h('label.check-row.steps-toggle', on, h('span', h('b', { text: 'Pierwsze kroki' }),
    h('span.muted', { text: 'Krótka lista rzeczy do ustawienia w nowym sklepie, na górze Pulpitu. Znika sama, gdy wszystko jest gotowe.' })));

  function row(x, i, next) {
    if (!STEPS[x.id]) return null; // nowszy serwer, starsza karta w przeglądarce
    const [title, why, ok, cat, target] = STEPS[x.id];
    const skipped = state.steps.filter((s) => s.state === 'skipped').map((s) => s.id);
    const button = (text, testid, change) => h('button.btn.ghost', { type: 'button', testid, text, 'aria-label': `${text}: ${title}`, on: { click: () => save(change) } });
    const actions = {
      done: () => [],
      skipped: () => [button('Przywróć', 'step-restore', { skipped: skipped.filter((id) => id !== x.id) })],
      todo: () => [h('a.btn', { class: next ? 'primary' : null, href: `#/settings/${cat}`, testid: 'step-open', text: 'Ustaw', 'aria-label': `Ustaw: ${title}`, on: go(target) }),
        x.id === 'access' ? button('Zostaw tak', 'step-keep', { access: true }) : button('Pomiń', 'step-skip', { skipped: [...skipped, x.id] })],
    }[x.state]();
    return h('li', { class: x.state, testid: `step-${x.id}` },
      h('span.step-mark', { 'aria-hidden': 'true' }, x.state === 'done' ? icon('check') : i + 1),
      h('div', h('b', { text: title }), x.state === 'done' ? h('span.sr-only', { text: 'Zrobione.' }) : null, h('span.muted', { text: x.state === 'skipped' ? 'Pominięte.' : (x.state === 'done' ? ok : why)(state) })),
      actions.length ? h('div.actions-inline', actions) : null);
  }

  /** `asked`: odpowiedź na pytanie sprzed ostatniej zmiany jest już nieaktualna. */
  function draw(next, asked = Infinity) {
    if (!next || busy || asked < changed) return;
    const same = JSON.stringify(next) === JSON.stringify(state);
    state = next;
    on.checked = next.on;
    on.disabled = false;
    if (same) return;
    const was = card.contains(document.activeElement) ? document.activeElement : null, at = was?.closest('li')?.dataset.testid, what = was?.dataset.testid;
    const past = next.steps.filter((x) => x.state !== 'todo').length, first = next.steps.findIndex((x) => x.state === 'todo');
    count.textContent = `${past} z ${next.steps.length} kroków za Tobą`;
    bar.firstChild.style.width = `${(past / next.steps.length) * 100}%`;
    list.replaceChildren(...next.steps.map((x, i) => row(x, i, i === first)).filter(Boolean));
    card.hidden = !next.on;
    if (!was || was.isConnected && next.on) return;
    const li = at && list.querySelector(`[data-testid="${at}"]`);
    (!next.on ? away : li?.querySelector(`[data-testid="${what}"]`) || li?.querySelector('a, button') || heading).focus({ preventScroll: true });
  }

  /** Zapisuje zmianę; gdy lista przez to znika, można to cofnąć. */
  async function save(change, message) {
    if (busy) { on.checked = !!state?.on; return; }
    busy = true;
    const before = state, back = { on: true, skipped: before.steps.filter((x) => x.state === 'skipped').map((x) => x.id), ...(change.access ? { access: false } : {}) };
    try {
      const next = await api.saveFirstSteps(change);
      busy = false; changed = performance.now();
      draw(next);
      if (before.on && !next.on) toast(message || (change.on === false ? 'Lista ukryta.' : 'Pierwsze kroki za Tobą. Lista znika z Pulpitu.'), { type: 'ok', timeout: 8000, action: { label: 'Cofnij', run: () => save(back) } });
      else if (change.on && !before.on) toast(next.on ? 'Lista jest na górze Pulpitu.' : 'Wszystko jest już ustawione, więc nie ma czego pokazać.', { type: next.on ? 'ok' : 'info' });
      reload();
    } catch (e) {
      busy = false;
      on.checked = !!state?.on;
      if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się zapisać');
    }
  }

  return { card, toggle, draw };
}
