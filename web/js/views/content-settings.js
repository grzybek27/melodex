// Ustawienia → Dźwięk → „Oznaczanie treści”: postęp, wyniki i ponowne sprawdzenie. Włącznik dla słuchaczy jest w „Funkcje”.
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { KINDS, KIND_WORD } from '../components/content-mark.js';

const POLL_MS = 2500;
const searchHref = (value) => `#/?${new URLSearchParams({ q: `treść:${value}` })}`;

export function contentSettings(signal, onUnauthorized) {
  const status = h('div', spinner('Wczytywanie…'));
  const label = h('span', { text: 'Sprawdź teraz' });
  const start = h('button.btn', { type: 'button', testid: 'content-check', disabled: true }, icon('refresh'), label);
  let timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));

  start.addEventListener('click', async () => {
    start.disabled = true;
    try { draw(await api.checkContent()); toast('Sprawdzam teksty od nowa', { type: 'ok' }); } catch (e) {
      start.disabled = false;
      if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się uruchomić sprawdzania');
    }
  });

  const tile = (text, n, value) => h(value && n ? 'a.scan-stat' : 'div.scan-stat', value && n ? { href: searchHref(value) } : {}, h('b', { text: fmtNum(n) }), h('span', { text }));

  function draw(s) {
    if (signal.aborted) return;
    clearTimeout(timer);
    const all = s.tracks - s.no_text, done = Math.max(0, all - s.waiting), pct = all ? Math.floor((done / all) * 100) : 100;
    const text = s.waiting ? `Sprawdzam teksty: ${fmtNum(done)} z ${fmtNum(all)}. Możesz zamknąć stronę.` : all ? 'Wszystkie teksty są sprawdzone.' : 'Żaden utwór nie ma jeszcze tekstu.';
    status.replaceChildren(h('p', { testid: 'content-progress', role: 'status', text }),
      s.waiting ? h('div.progress', { role: 'progressbar', 'aria-label': 'Sprawdzanie tekstów', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('i', { style: { width: `${pct}%` } })) : '',
      h('div.scan-summary.content-sum', { testid: 'content-summary' }, tile('Nic nie znaleziono', s.clean, 'czysta'), ...Object.entries(KINDS).map(([id, name]) => tile(name, s.found[id], KIND_WORD[id]))),
      h('div.scan-summary.content-sum', tile('Bez tekstu', s.no_text), tile('W innym języku', s.language), tile('Poprawione ręcznie', s.manual)));
    start.disabled = !!s.waiting || !all;
    if (s.waiting) timer = setTimeout(load, POLL_MS);
  }
  async function load() {
    try { draw(await api.contentSummary(signal)); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else status.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }
  load();
  return h('section.card-panel', { testid: 'settings-content' },
    h('div.panel-head', h('div', h('h2', { text: 'Oznaczanie treści' }), h('p.muted', { text: 'Szuka w tekstach wulgaryzmów, seksu, przemocy, narkotyków, alkoholu, nienawiści i samobójstwa. Nowe i zmienione teksty sprawdza samo.' })), start),
    status,
    h('p.note', icon('info'), h('span', { text: 'Działa na tym serwerze, teksty nigdzie nie są wysyłane. To słownik polskich i angielskich wyrażeń: dobrze widzi wulgaryzmy, a treści opisane nie wprost często przeoczy. Pomyłkę poprawisz na stronie utworu, w części „Oznaczenie treści”.' })));
}
