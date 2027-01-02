// Ustawienia → „Funkcje” i „Przygotowywanie na zapas” (docs/API.md, /api/settings/processing).
import { api } from '../api.js';
import { h, fmtNum, fmtDate, fmtLong, fmtSize } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { session } from '../session.js';

const POLL_MS = 4000;
const FEATURES = [
  ['demo', 'Odsłuch dem', 'Krótki fragment z refrenem dla gości i kont bez pełnego dostępu. Bez tego nie usłyszą nic.'],
  ['pitch', 'Zmiana tonacji', 'Utwory podwyższone lub obniżone o wybraną liczbę półtonów, razem z rozpoznawaniem tonacji.'],
  ['voice', 'Tonacja do mojego głosu', 'Podpowiada na stronie utworu, o ile zmienić tonację, żeby melodia zmieściła się w głosie słuchacza. Śpiewanie do mikrofonu działa tylko na stronie z HTTPS, bez niego dźwięki wybiera się z listy.'],
  ['stems', 'Separacja wokalu i podkładu', 'Rozdziela utwór na śpiew i muzykę. Wymaga kontenera separacji.'],
  ['instruments', 'Bez perkusji i bez basu', 'Dodatek do separacji: na stronie utworu można przygotować wersję bez perkusji i wersję bez basu. Zwykłe rozdzielanie na wokal i podkład działa jak dotąd. Po włączeniu kontener separacji pobiera mały model (40 MB).'],
  ['lyrics', 'Rozpoznawanie tekstu', 'Zamienia śpiew na tekst do wyszukiwania i znajdowania refrenu. Wymaga kontenera separacji.'],
  ['content', 'Oznaczanie treści', 'Rodzaj treści na kafelkach i stronie utworu, znak „E” na listach i filtry. Po wyłączeniu znikają ze strony, a teksty nadal sprawdzają się w tle.'],
  ['bpm', 'Tempo utworów (BPM)', 'Rozpoznaje w tle, ile uderzeń na minutę ma utwór: na stronie utworu, w wyszukiwarce i na liście na występ. Po wyłączeniu nic się nie liczy, a wyniki zostają.'],
  ['matching', 'Co pasuje do tego utworu', 'Podpowiedzi na stronie utworu, co zagrać następne: zgodna tonacja i podobne tempo. Dla wszystkich, także bez konta.'],
  ['labels', 'Etykiety', 'Własne oznaczenia utworów, np. „wesele”: kafelki na stronie głównej, filtr i znaczki na stronie utworu. Dla wszystkich, także bez konta. Po wyłączeniu widzisz je tylko Ty, a układasz je w Bibliotece.'],
  ['tempo', 'Pętla i tempo dla użytkowników', 'Powtarzanie wybranego fragmentu i wolniejsze lub szybsze granie bez zmiany tonacji.'],
  ['loops', 'Zapisane fragmenty dla użytkowników', 'Klient nadaje nazwę zaznaczonej pętli, np. „Refren”, i wraca do niej jednym kliknięciem, w zapisanym tempie. Działa razem z pętlą i tempem. Po wyłączeniu nic nie przepada.'],
  ['metronome', 'Metronom i odliczanie dla użytkowników', 'Stukanie w rytm utworu i takt odliczania przed startem. Rytm liczy się dopiero przy pierwszym użyciu, około minuty na utwór.'],
  ['mixer', 'Mikser dla użytkowników', 'Jeden suwak: od samego wokalu, przez całość, do samego podkładu. Działa dla utworów już rozdzielonych.'],
  ['karaoke', 'Karaoke dla użytkowników', 'Podkład i duży tekst na ekranie. Użytkownicy widzą wtedy cały tekst piosenki, a teksty chroni prawo autorskie.'],
  ['tv', 'Karaoke na telewizorze', 'Duży tekst na drugim ekranie, a telefon klienta jako pilot. Działa razem z karaoke dla użytkowników. Klient wpisuje w telefonie kod z telewizora, a ekran gra tylko wybrany przez niego utwór.'],
  ['duet', 'Podział na głosy', 'Klient zaznacza, kto śpiewa który wers, i widzi to w karaoke i na telewizorze. Działa razem z karaoke dla użytkowników. Każdy ma własny podział.'],
  ['mixdown', 'Pobieranie własnego miksu dla użytkowników', 'Plik z głośnością wokalu i podkładu oraz tonacją ustawionymi w mikserze.'],
  ['clean', 'Odtwarzanie bez niepożądanych treści', 'Wokal cichnie na czas wulgaryzmów i innych niepożądanych treści, a muzyka gra dalej. Dla wszystkich, bez pobierania, także w demie. Wymaga separacji i rozpoznawania tekstu.'],
  ['cleanmix', 'Pobieranie bez niepożądanych treści', 'Plik z wyciszonymi miejscami, np. o seksie albo przemocy, dla kont z dostępem do pełnych utworów.'],
  ['clean_smooth', 'Wygładzanie', 'Dodatek do obu powyższych: przed wyciszonym miejscem śpiew łagodnie cichnie, a po nim łagodnie wraca, zamiast się urywać. Sąsiednie słowa są przez to trochę cichsze. Gotowe wersje zmienią się przy następnym odtworzeniu, jeśli kontener separacji ma jeszcze ich ścieżki.'],
  ['paste', 'Lista ze spisu', 'Klient wkleja tytuły, np. z wiadomości, a sklep układa z nich listę. Brakujące może od razu zgłosić, jeśli zgłoszenia są włączone. Dla każdego konta.'],
  ['gapless', 'Granie listy bez przerw', 'Na stronie listy utwory płynnie przechodzą jeden w drugi, np. jako muzyka w przerwie. Dla wszystkich; bez pełnego dostępu słychać dema.'],
  ['arrange', 'Własny układ utworu dla użytkowników', 'Klient wycina lub powtarza części utworu, słucha i pobiera gotową wersję. Dla kont z dostępem do pełnych utworów.'],
  ['smart_order', 'Najlepsza kolejność listy', 'Przycisk na własnej liście układa utwory tak, żeby sąsiednie pasowały tonacją i tempem. Klient widzi nową kolejność, zanim ją zapisze. Dla każdego konta.'],
  ['retempo', 'Plik w innym tempie dla użytkowników', 'Klient pobiera utwór wolniejszy albo szybszy, także na wybrane BPM, bez zmiany wysokości dźwięku. Działa razem z pętlą i tempem, dla kont z dostępem do pełnych utworów.'],
  ['stage', 'Lista na występ', 'Widok własnej listy na scenę: tonacja, notatka i następny utwór. Dla każdego konta, bez tekstów piosenek.'],
  ['stage_text', 'Teksty na liście na występ', 'Pełne teksty wszystkich utworów z listy w widoku na scenę, dla kont z dostępem do pełnych utworów. Teksty chroni prawo autorskie, więc włącz tylko, jeśli wolno Ci je pokazywać.'],
];
const TASKS = [
  ['lyrics', 'Teksty piosenek', (f) => f.lyrics], ['key', 'Tonacje', (f) => f.pitch], ['demo', 'Dema z refrenem', (f) => f.demo],
  ['clean', 'Wersje bez niepożądanych treści', (f) => f.stems && f.lyrics && (f.clean || f.cleanmix), 'Dla wszystkich utworów z wulgaryzmami, seksem, przemocą, narkotykami i innymi takimi treściami, także dawno dodanych. Jeden zajmuje kontenerowi separacji kilka minut, więc najlepiej ustawić to na noc.'],
];
const WHEN = [['off', 'Wyłączony (tylko na żądanie)'], ['scan', 'Po każdym skanowaniu biblioteki'], ['daily', 'Codziennie'], ['weekly', 'Raz w tygodniu'], ['once', 'Jednorazowo']];
const DAYS = ['Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota', 'Niedziela'];
const REASON = { done: 'wszystko gotowe', stopped: 'zatrzymane ręcznie', time: 'minęła godzina zakończenia', offline: 'kontener separacji nie odpowiadał', space: 'skończyło się miejsce na wersje bez niepożądanych treści' };

/** „2026-12-27T01:00” to czas serwera, więc nie przeliczamy go na strefę przeglądarki. */
const serverTime = (s) => `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}, ${s.slice(11, 16)}`;
const duration = (sec) => (sec < 60 ? 'mniej niż minuta' : fmtLong(Math.ceil(sec / 60) * 60));
const average = (sec) => (sec < 10 ? `${sec.toFixed(1).replace('.', ',')} s` : sec < 60 ? `${Math.round(sec)} s` : sec < 3600 ? `${Math.floor(sec / 60)} min ${Math.floor(sec % 60)} s` : fmtLong(sec));
const field = (id, label, el, hint) => h('div.set-field', h('label.label', { for: id, text: label }), el, hint ? h('p.muted', { text: hint }) : null);
const choice = (id, items, value) => {
  const el = h('select.field', { id, testid: id }, items.map(([v, l]) => h('option', { value: String(v), text: l })));
  el.value = String(value);
  return el;
};

/** Zwraca dwie karty korzystające z jednego stanu. `open(target)` prowadzi do ustawienia o tym `target`. */
export function processingSettings(signal, onUnauthorized, open) {
  const switches = h('div', spinner('Wczytywanie…')), prepare = h('div', spinner('Wczytywanie…'));
  const status = h('div', { testid: 'prepare-status', 'aria-live': 'polite' });
  let state = null, timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));
  document.addEventListener('melodex:room', () => refresh(), { signal });
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  // ---------- funkcje ----------
  function drawSwitches() {
    switches.replaceChildren(h('p.muted', { text: 'Pętlę, mikser, karaoke, podział na głosy, pobieranie miksu, wersje bez niepożądanych treści, listę na występ, tonację do głosu i podpowiedzi, co pasuje, administrator ma zawsze. Ich przełączniki decydują, czy dostaną je pozostali.' }), ...FEATURES.flatMap(([id, name, text]) => {
      const box = h('input', { type: 'checkbox', id: `${id}-enabled`, testid: `${id}-enabled`, checked: state.features[id] });
      box.addEventListener('change', async () => {
        box.disabled = true;
        try {
          update(await api.saveProcessing({ features: { [id]: box.checked } }));
          api.invalidate(); // `Track.content` i `Track.bpm` w zapamiętanych listach zależą od włącznika
          for (const f of ['demo', 'pitch', 'bpm', 'instruments']) if (state.features[f]) session.features.add(f); else session.features.delete(f);
          if (state.features.pitch) session.features.add('voice'); else session.features.delete('voice'); // administrator ma ją zawsze, gdy da się zmienić tonację
          toast(`${name}: ${box.checked ? 'włączone' : 'wyłączone'}`, { type: 'ok' });
        } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { box.disabled = false; box.focus(); }
      });
      const row = h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text: text })));
      return [row, { matching: matchable.el, voice: voiced }[id]].filter(Boolean);
    }));
  }

  /** Pod włącznikiem „Tonacja do mojego głosu”: ile utworów ma już skalę melodii i skąd wezmą się następne. */
  const voiced = h('p.muted.check-note', { testid: 'voice-ready' });
  const drawVoiced = ({ features: f, library: lib }) => {
    voiced.textContent = !f.pitch ? 'Zmiana tonacji jest wyłączona, więc nie ma czego dopasowywać.'
      : `Skalę melodii znamy w ${fmtNum(lib.voiced)} z ${fmtNum(lib.total)} utworów. ${!f.stems ? 'Separacja jest wyłączona, więc nowych nie przybędzie.'
        : f.voice ? 'Liczy się sama z wokalu, gdy utwór zostanie rozdzielony.' : 'Funkcja jest wyłączona, więc kolejne nie liczą się w tle.'}`;
  };

  /** Pod włącznikiem „Co pasuje do tego utworu”: ile utworów się do tego nadaje. Tempo liczy się samo, a tonacje dopiero na żądanie. */
  const matchable = (() => {
    const text = h('span'), link = h('a', { href: '#/settings/dzwiek', testid: 'matching-prepare', text: 'Przygotuj całą bibliotekę', on: { click: (e) => { e.preventDefault(); open('prepare-now'); } } });
    const el = h('p.muted.check-note', { testid: 'matching-ready' }, text, ' ', link);
    return { el, draw({ features: f, library: lib }) {
      text.textContent = f.pitch && f.bpm ? `Tonację i tempo znamy na pewno w ${fmtNum(lib.matchable)} z ${fmtNum(lib.total)} utworów. Im więcej takich, tym więcej podpowiedzi.`
        : f.pitch ? 'Tempo utworów jest wyłączone, więc dobieramy tylko po tonacji.'
          : f.bpm ? 'Zmiana tonacji jest wyłączona, więc dobieramy tylko po tempie.' : 'Zmiana tonacji i tempo utworów są wyłączone, więc nie mamy po czym dobierać.';
      link.hidden = !f.pitch || !lib.left.key;
    } };
  })();

  // ---------- stan i przebieg ----------
  let tasks = []; // pola wyboru wspólne dla przycisku i harmonogramu
  const picked = () => tasks.filter((t) => t.box.checked && !t.box.disabled).map((t) => t.id);

  /** Jedna praca: ile gotowe, ile zostało, średni czas utworu i czas do końca. */
  function taskRow(id, name, run, lib) {
    const p = run ? run.progress[id] : { left: lib.left[id], ...lib.estimate[id] };
    const made = run && p.done + p.failed, all = made + p.left, offline = (id === 'lyrics' && !lib.lyrics_ready) || (id === 'clean' && !lib.clean_ready);
    const count = run ? `${fmtNum(made)} z ${fmtNum(all)} przetworzone · zostało ${fmtNum(p.left)}${p.failed ? ` · nieudane: ${fmtNum(p.failed)}` : ''}`
      : p.left ? (id === 'clean' ? `Do przygotowania: ${fmtNum(p.left)}` : `Brakuje ${fmtNum(p.left)} z ${fmtNum(lib.total)}`) : 'Wszystko gotowe';
    const time = [p.average != null && `średnio ${average(p.average)} na utwór`,
      p.left > 0 && !offline && (p.seconds == null ? 'czas do końca poznamy po pierwszych utworach' : `${run ? 'jeszcze' : 'razem'} ${duration(p.seconds)}`)].filter(Boolean).join(' · ');
    const pct = all ? Math.floor((made / all) * 100) : 100;
    return h('div.task-row', { testid: `prepare-task-${id}` }, h('div.task-head', h('b', { text: name }), run ? h('span', { text: `${pct}%` }) : null),
      run ? h('div.progress', { role: 'progressbar', 'aria-label': name, 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('i', { style: { width: `${pct}%` } })) : null,
      h('div', { text: count }), time ? h('div.muted', { text: time.replace(/^./, (c) => c.toUpperCase()) }) : null, id === 'clean' ? spaceRow(lib.clean_space) : null);
  }
  /** Wersje bez niepożądanych treści mają własny limit miejsca. Gdy reszta się nie zmieści, prowadzi do niego. */
  function spaceRow({ files, used_bytes: used, limit_bytes: limit, needs_bytes: needs }) {
    const short = used + needs > limit * 0.95;
    return h('div', { class: short ? 'prepare-space is-short' : 'prepare-space muted', testid: 'prepare-space' },
      `${files ? `Gotowe zajmują ${fmtSize(used)} z ${fmtSize(limit)}.` : `Limit miejsca: ${fmtSize(limit)}.`}${needs ? ` Reszta zajmie około ${fmtSize(needs)}${short ? ', więc nie wszystkie się zmieszczą.' : '.'}` : ''} `,
      short ? h('button.btn.sm', { type: 'button', testid: 'prepare-space-limit', text: 'Zmień limit', on: { click: () => open('pitch-kept-limit') } }) : null);
  }
  function finishText(run) {
    if (run.scanning) return '';
    if (run.seconds == null) return '';
    const late = run.until && run.finish > run.until;
    return late ? `Całość wymaga jeszcze ${duration(run.seconds)}, więc nie wszystko zdąży przed ${run.until.slice(11, 16)}. Reszta poczeka na następny raz.`
      : `Przewidywany koniec: ${serverTime(run.finish)} (za ${duration(run.seconds).replace('minuta', 'minutę')}).`;
  }
  /** „teksty piosenek 120, tonacje 80” z ostatniego przebiegu. */
  const summary = (last) => TASKS.map(([id, name]) => [name.toLowerCase(), last.done?.[id]]).filter(([, n]) => n).map(([n, c]) => `${n} ${fmtNum(c)}`).join(', ');

  function drawStatus() {
    clearTimeout(timer);
    const { run, last, library: lib } = state;
    const left = run ? run.left : lib.left;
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
    const focused = status.contains(document.activeElement) && document.activeElement.dataset.testid; // karta rysuje się od nowa co kilka sekund
    status.replaceChildren(
      run ? h('div', h('div.scan-text', { text: run.scanning ? 'Najpierw szukam nowych plików…' : `Przygotowuję ${run.scope === 'new' ? 'nowe utwory' : 'całą bibliotekę'}${run.until ? ` do ${run.until.slice(11, 16)}` : ''}. Możesz zamknąć stronę.` }),
        h('p.finish', { testid: 'prepare-finish', hidden: !finishText(run), text: finishText(run) }))
        : last ? h('p.muted', { testid: 'prepare-last', text: `Ostatnio: ${fmtDate(last.finished, true)}, ${REASON[last.reason] || last.reason}${summary(last) ? `. Przygotowano: ${summary(last)}` : ''}.` }) : '',
      h('div.task-rows', TASKS.filter(([id]) => id in left).map(([id, name]) => taskRow(id, name, run, lib))),
      'lyrics' in left && !lib.lyrics_ready ? h('p.note.warn', { testid: 'prepare-offline' }, icon('info'), h('span', { text: 'Kontener separacji jest niedostępny, więc teksty na razie nie powstaną.' })) : '',
      'clean' in left && lib.lyrics_ready && !lib.clean_ready ? h('p.note.warn', { testid: 'prepare-clean-offline' }, icon('info'), h('span', { text: 'Kontener separacji wymaga aktualizacji, żeby robić wersje bez niepożądanych treści.' })) : '',
      run ? '' : h('p.muted', { testid: 'prepare-time', text: 'Czas liczony z ostatnich utworów na tym serwerze, przy pracy bez przerwy. Teksty, tonacje i dema powstają równolegle, a wersje bez niepożądanych treści po jednej.' }),
      h('div.set-actions', run ? stop : start));
    if (focused) status.querySelector(`[data-testid="${focused}"]`)?.focus({ preventScroll: true });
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
    matchable.draw(s);
    drawVoiced(s);
    for (const t of tasks) t.box.disabled = !t.can(s.features);
    drawNext();
  }

  // ---------- harmonogram ----------
  const next = h('p.muted', { testid: 'prepare-next' });
  function drawNext() {
    next.textContent = `${state.next ? `Następny start: ${serverTime(state.next)}. ` : ''}Czas serwera: ${serverTime(state.now)}.`;
  }

  function drawPrepare() {
    const s = state.schedule;
    tasks = TASKS.map(([id, name, can, hint]) => ({ id, can, name, hint, box: h('input', { type: 'checkbox', id: `prepare-${id}`, testid: `prepare-${id}`, checked: s.tasks.includes(id), disabled: !can(state.features) }) }));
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
      h('fieldset.plain', { testid: 'prepare-tasks' }, h('legend', { text: 'Co przygotowywać' }), tasks.map((t) => h('label.check-row', t.box, h('span', h('b', { text: t.name }), t.hint ? h('span.muted', { text: t.hint }) : null)))),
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
