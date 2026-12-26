// Ustawienia → „Funkcje” i „Przygotowywanie na zapas” (docs/API.md, /api/settings/processing).
import { api } from '../api.js';
import { h, fmtNum, fmtDate, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { session } from '../session.js';

const POLL_MS = 4000;
const PACE = 1.5; // czas rozpoznawania / długość nagrania, dopóki serwer nie zmierzy własnego
const FEATURES = [
  ['demo', 'Odsłuch dem', 'Krótki fragment z refrenem dla gości i kont bez pełnego dostępu. Bez tego nie usłyszą nic.'],
  ['pitch', 'Zmiana tonacji', 'Utwory podwyższone lub obniżone o wybraną liczbę półtonów, razem z rozpoznawaniem tonacji.'],
  ['stems', 'Separacja wokalu i podkładu', 'Rozdziela utwór na śpiew i muzykę. Wymaga kontenera separacji.'],
  ['lyrics', 'Rozpoznawanie tekstu', 'Zamienia śpiew na tekst do wyszukiwania i znajdowania refrenu. Wymaga kontenera separacji.'],
];
const TASKS = [['lyrics', 'Teksty piosenek', 'lyrics'], ['key', 'Tonacje', 'pitch'], ['demo', 'Dema z refrenem', 'demo']];
const WHEN = [['off', 'Wyłączony (tylko na żądanie)'], ['scan', 'Po każdym skanowaniu biblioteki'], ['daily', 'Codziennie'], ['weekly', 'Raz w tygodniu'], ['once', 'Jednorazowo']];
const DAYS = ['Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela'];
const REASON = { done: 'wszystko gotowe', stopped: 'zatrzymane ręcznie', time: 'minęła godzina zakończenia', offline: 'kontener separacji nie odpowiadał' };

/** „2026-12-27T01:00” to czas serwera, więc nie przeliczamy go na strefę przeglądarki. */
const serverTime = (s) => `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}, ${s.slice(11, 16)}`;
const duration = (sec) => (sec < 5400 ? `około ${Math.max(1, Math.round(sec / 60))} min` : sec < 172800 ? `około ${Math.round(sec / 3600)} godz.` : `około ${plural(Math.round(sec / 86400), 'dzień', 'dni', 'dni')}`);
const field = (id, label, el, hint) => h('div.set-field', h('label.label', { for: id, text: label }), el, hint ? h('p.muted', { text: hint }) : null);
const choice = (id, items, value) => {
  const el = h('select.field', { id, testid: id }, items.map(([v, l]) => h('option', { value: String(v), text: l })));
  el.value = String(value);
  return el;
};

/** Zwraca dwie karty korzystające z jednego stanu. */
export function processingSettings(signal, onUnauthorized) {
  const switches = h('div', spinner('Wczytywanie…')), prepare = h('div', spinner('Wczytywanie…'));
  const status = h('div', { testid: 'prepare-status', 'aria-live': 'polite' });
  let state = null, timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  // ---------- funkcje ----------
  function drawSwitches() {
    switches.replaceChildren(...FEATURES.map(([id, name, text]) => {
      const box = h('input', { type: 'checkbox', id: `${id}-enabled`, testid: `${id}-enabled`, checked: state.features[id] });
      box.addEventListener('change', async () => {
        box.disabled = true;
        try {
          update(await api.saveProcessing({ features: { [id]: box.checked } }));
          for (const f of ['demo', 'pitch']) if (state.features[f]) session.features.add(f); else session.features.delete(f);
          toast(`${name}: ${box.checked ? 'włączone' : 'wyłączone'}`, { type: 'ok' });
        } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { box.disabled = false; box.focus(); }
      });
      return h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text: text })));
    }));
  }

  // ---------- stan i przebieg ----------
  let tasks = []; // pola wyboru wspólne dla przycisku i harmonogramu
  const picked = () => tasks.filter((t) => t.box.checked && !t.box.disabled).map((t) => t.id);
  const tile = (label, value) => h('div.scan-stat', h('b', { text: value }), h('span', { text: label }));

  function drawStatus() {
    clearTimeout(timer);
    const { run, last, library: lib } = state;
    const left = run ? run.left : lib.left;
    const lyricsTime = duration(lib.lyrics_seconds * (lib.lyrics_pace || PACE));
    const start = h('button.btn', { type: 'button', testid: 'prepare-now' }, icon('refresh'), 'Przygotuj całą bibliotekę teraz');
    const stop = h('button.btn', { type: 'button', testid: 'prepare-stop' }, icon('close'), 'Zatrzymaj');
    start.addEventListener('click', async () => {
      const list = picked();
      if (!list.length) { toast('Zaznacz, co przygotować', { type: 'error' }); return; }
      start.disabled = true;
      try { update(await api.startProcessing(list)); } catch (e) { start.disabled = false; failed(e, 'Nie udało się uruchomić'); }
    });
    stop.addEventListener('click', async () => {
      stop.disabled = true;
      try { await api.stopProcessing(); await refresh(); } catch (e) { stop.disabled = false; failed(e, 'Nie udało się zatrzymać'); }
    });
    status.replaceChildren(
      h('div.scan-summary', TASKS.filter(([id]) => id in left).map(([id, name]) => tile(run ? `${name}: zostało` : `${name}: brakuje`, `${fmtNum(left[id])}${run ? '' : ` z ${fmtNum(lib.total)}`}`))),
      run ? h('div', h('div.scan-text', { text: run.scanning ? 'Najpierw szukam nowych plików…' : `Przygotowuję ${run.scope === 'new' ? 'nowe utwory' : 'całą bibliotekę'}${run.until ? ` do ${run.until.slice(11, 16)}` : ''}. Możesz zamknąć stronę.` }),
        h('div.progress.indeterminate', { role: 'progressbar', 'aria-label': 'Przygotowywanie biblioteki' }, h('i')))
        : last ? h('p.muted', { testid: 'prepare-last', text: `Ostatnio: ${fmtDate(last.finished, true)}, ${REASON[last.reason] || last.reason}.` }) : '',
      'lyrics' in left && !lib.lyrics_ready ? h('p.note.warn', { testid: 'prepare-offline' }, icon('info'), h('span', { text: 'Kontener separacji jest niedostępny, więc teksty na razie nie powstaną.' })) : '',
      h('p.muted', { hidden: !lib.left.lyrics || !lib.lyrics_ready, testid: 'prepare-time', text: `Najdłużej trwają teksty: ${lyricsTime} pracy bez przerwy dla wszystkich brakujących. Dema i tonacje to kilka sekund na utwór.` }),
      h('div.set-actions', run ? stop : start));
    if (run) timer = setTimeout(refresh, POLL_MS);
  }
  async function refresh() {
    try { const s = await api.processing(signal); if (!signal.aborted) update(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else timer = setTimeout(refresh, POLL_MS * 2);
    }
  }
  /** Bez ruszania tego, co ktoś właśnie wpisuje w harmonogramie. */
  function update(s) {
    state = s;
    if (signal.aborted) return;
    drawStatus();
    for (const t of tasks) t.box.disabled = !s.features[t.needs];
    drawNext();
  }

  // ---------- harmonogram ----------
  const next = h('p.muted', { testid: 'prepare-next' });
  function drawNext() {
    next.textContent = `${state.next ? `Następny start: ${serverTime(state.next)}. ` : ''}Czas serwera: ${serverTime(state.now)}.`;
  }

  function drawPrepare() {
    const s = state.schedule;
    tasks = TASKS.map(([id, name, needs]) => ({ id, needs, name, box: h('input', { type: 'checkbox', id: `prepare-${id}`, testid: `prepare-${id}`, checked: s.tasks.includes(id), disabled: !state.features[needs] }) }));
    const when = choice('prepare-when', WHEN, s.when), scope = choice('prepare-scope', [['new', 'Tylko nowe utwory'], ['all', 'Wszystkie, którym czegoś brakuje']], s.scope);
    const day = choice('prepare-day', DAYS.map((d, i) => [i, d]), s.day);
    const date = h('input.field', { type: 'date', id: 'prepare-date', testid: 'prepare-date', value: s.date || state.now.slice(0, 10), min: state.now.slice(0, 10) });
    const at = h('input.field', { type: 'time', id: 'prepare-at', testid: 'prepare-at', value: s.at });
    const until = h('input.field', { type: 'time', id: 'prepare-until', testid: 'prepare-until', value: s.until || '' });
    const err = h('p.field-error', { role: 'alert', testid: 'prepare-error' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'prepare-save' }, icon('check'), 'Zapisz harmonogram');
    const rows = {
      day: field('prepare-day', 'Dzień', day), date: field('prepare-date', 'Data', date), at: field('prepare-at', 'Początek', at, 'Najpierw wyszuka nowe pliki.'),
      until: field('prepare-until', 'Koniec', until, 'Puste pole oznacza pracę do skutku. To, co się nie zmieści, poczeka na następny raz.'),
      scope: field('prepare-scope', 'Które utwory', scope, 'Nowe to dodane od włączenia harmonogramu lub od ostatniego ukończonego przebiegu.'),
    };
    const sync = () => {
      const w = when.value, timed = ['daily', 'weekly', 'once'].includes(w);
      rows.day.hidden = w !== 'weekly'; rows.date.hidden = w !== 'once';
      rows.at.hidden = rows.until.hidden = !timed; rows.scope.hidden = w === 'off';
    };
    when.addEventListener('change', sync);
    sync();
    const form = h('form', { testid: 'prepare-form', novalidate: true }, h('h3.set-h3', { text: 'Harmonogram' }),
      h('div.set-grid', field('prepare-when', 'Kiedy sprawdzać utwory', when), rows.day, rows.date, rows.at, rows.until, rows.scope), err, next, h('div.set-actions', save));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      // Wyłączonej funkcji nie gubimy z harmonogramu: wróci razem z jej włączeniem.
      const list = tasks.filter((t) => t.box.checked).map((t) => t.id);
      const bad = !list.length ? ['Zaznacz, co przygotować.', tasks[0].box] : !rows.at.hidden && !at.value ? ['Podaj godzinę początku.', at] : !rows.date.hidden && !date.value ? ['Podaj datę.', date] : null;
      if (bad) { err.textContent = bad[0]; bad[1].focus(); return; }
      err.textContent = '';
      save.disabled = true;
      try {
        update(await api.saveProcessing({ schedule: { when: when.value, at: at.value || s.at, day: Number(day.value), date: when.value === 'once' ? date.value : null, until: until.value || null, scope: scope.value, tasks: list } }));
        toast('Zapisano harmonogram', { type: 'ok' });
      } catch (ex) { if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message; } finally { save.disabled = false; }
    });
    prepare.replaceChildren(
      h('fieldset.plain', { testid: 'prepare-tasks' }, h('legend', { text: 'Co przygotowywać' }), tasks.map((t) => h('label.check-row', t.box, h('span', h('b', { text: t.name }))))),
      status, form);
  }

  (async () => {
    try {
      state = await api.processing(signal);
      if (signal.aborted) return;
      drawSwitches(); drawPrepare(); update(state);
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      switches.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
      prepare.replaceChildren();
    }
  })();

  return [
    h('section.card-panel', { testid: 'settings-features' }, h('h2', { text: 'Funkcje' }), h('p.muted', { text: 'Wyłączona funkcja znika ze strony utworu. Gotowe pliki i teksty zostają.' }), switches),
    h('section.card-panel', { testid: 'settings-prepare' }, h('h2', { text: 'Przygotowywanie na zapas' }),
      h('p.muted', { text: 'Bez harmonogramu Melodex pracuje oszczędnie: demo, tonacja i tekst powstają dopiero, gdy ktoś sięgnie po dany utwór. Tutaj możesz przygotować wszystko wcześniej, żeby nikt nie czekał.' }), prepare),
  ];
}
