// Ustawienia → Biblioteka: zapisywanie poprawek w plikach z muzyką i kosz na powtórki (docs/API.md, /api/settings/files). Plik zmienia się tylko po zatwierdzeniu.
import { api } from '../api.js';
import { h, fmtDate, fmtNum, fmtSize, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { confirmDialog } from '../components/lists.js';
import { productHref } from '../components/product.js';
import { createEta, withEta } from '../eta.js';
import { session } from '../session.js';

const PAGE = 20, POLL_MS = 1000, MAX = 1000; // tyle zaznaczonych naraz przyjmuje serwer
const FIELD = { title: 'Tytuł', artist: 'Wykonawca', album: 'Album', year: 'Rok', track_no: 'Numer w albumie', genre: 'Gatunek', cover: 'Okładka', lyrics: 'Tekst' };
const TABS = [['pending', 'Do zapisania'], ['history', 'Zapisane'], ['copies', 'Powtórki'], ['trash', 'Kosz']];
const nFiles = (n) => plural(n, 'plik', 'pliki', 'plików');
const inFiles = (n) => (n === 1 ? 'w 1 pliku' : `w ${fmtNum(n)} plikach`);
const JOB = {
  write: ['Zapisywanie poprawek', 'Zapisano poprawki'], undo: ['Cofanie zapisów', 'Cofnięto zapis'], trash: ['Przenoszenie do kosza', 'Przeniesiono do kosza'],
  restore: ['Przywracanie z kosza', 'Przywrócono z kosza'], swap: ['Podmiana pliku', 'Podmieniono plik'], delete: ['Usuwanie na zawsze', 'Usunięto na zawsze'],
  rename: ['Zmienianie nazw plików', 'Zmieniono nazwy'], unrename: ['Przywracanie nazw plików', 'Przywrócono nazwy'],
};

export function filesSettings(signal, onUnauthorized, pickFolder) {
  let state = null, tab = 'pending', shown = [], listed = null, busy = false, timer = 0, turn = 0, eta = createEta();
  const on = h('input', { type: 'checkbox', testid: 'files-on', disabled: true });
  const asr = h('input', { type: 'checkbox', testid: 'files-asr' });
  const tools = h('input', { type: 'checkbox', testid: 'files-tools' });
  const folders = h('ul.files-folders', { testid: 'files-folders', 'aria-label': 'Foldery biblioteki' });
  const check = h('button.btn', { type: 'button', testid: 'files-check' }, icon('refresh'), 'Sprawdź zapis');
  const jobText = h('p', { testid: 'files-job-text', role: 'status', tabindex: '-1' });
  const fill = h('i'), bar = h('div.progress', { role: 'progressbar', 'aria-label': 'Postęp', 'aria-valuemin': '0', 'aria-valuemax': '100' }, fill);
  const errors = h('ul.files-errors', { testid: 'files-errors', 'aria-label': 'Pliki, z którymi się nie udało' });
  const stop = h('button.btn', { type: 'button', testid: 'files-stop' }, icon('close'), h('span', { text: 'Zatrzymaj' }));
  const close = h('button.btn.ghost', { type: 'button', testid: 'files-close', text: 'Zamknij' });
  const job = h('div.files-job', { testid: 'files-job', hidden: true }, jobText, bar, errors, h('div.set-actions', stop, close));
  const tabs = TABS.map(([id, name]) => h('button', { type: 'button', testid: `files-tab-${id}`, on: { click: () => open(id) } }, name, h('span.quality-n')));
  const info = h('p.muted', { testid: 'files-info', role: 'status', tabindex: '-1' });
  const all = h('input', { type: 'checkbox', testid: 'files-all' });
  const some = h('button.btn.primary', { type: 'button', testid: 'files-some' });
  const every = h('button.btn', { type: 'button', testid: 'files-every' });
  const danger = h('button.btn.danger', { type: 'button', testid: 'files-delete' });
  const pickBar = h('div.tidy-bar', h('label.check-line', all, h('span', { text: 'Zaznacz pokazane' })), some, every, danger);
  const list = h('ul.edit-list.tidy-list.files-list', { testid: 'files-list' });
  const more = h('button.btn', { type: 'button', testid: 'files-more', text: 'Pokaż więcej' });
  const forget = h('button.btn.ghost', { type: 'button', testid: 'files-forget', text: 'Zwolnij miejsce' });
  const binPaths = h('div', { testid: 'files-bin-path', tabindex: '-1' }), binText = h('span.muted');
  const binWarn = h('p.note.warn', { testid: 'files-bin-warn', hidden: true }, icon('error'), h('span'));
  const binPick = h('button.btn.sm', { type: 'button', testid: 'files-bin-pick' }, icon('folder'), 'Wybierz folder');
  const binReset = h('button.btn.sm.ghost', { type: 'button', testid: 'files-bin-reset', text: 'Przywróć domyślny' });
  const binErr = h('p.field-error', { role: 'alert', testid: 'files-bin-error' });
  const bin = h('div.files-bin', { testid: 'files-bin', role: 'group', 'aria-label': 'Folder kosza' }, h('b', { text: 'Folder kosza' }), binText, binPaths, binWarn, binErr, h('div.set-actions', binPick, binReset),
    h('p.hint', { text: 'Po zmianie nowe pliki trafiają w nowe miejsce. Te, które już są w koszu, zostają tam, gdzie są, i dalej możesz je przywrócić albo usunąć.' }));
  const work = h('div', { hidden: true },
    h('label.check-row', asr, h('span', h('b', { text: 'Zapisuj też teksty rozpoznane automatycznie' }), h('span.muted', { text: 'Bez tego do plików trafiają tylko teksty, które wpisał lub poprawił administrator. Rozpoznane bywają z błędami.' }))),
    h('label.check-row', tools, h('span', h('b', { text: 'Usuwanie i podmiana przy utworach' }), h('span.muted', { text: 'Przycisk „Plik” na stronie utworu i „Do kosza” przy zaznaczonych. Widzi je tylko administrator.' }))),
    folders, h('div.set-actions', check), bin, job,
    h('div.segmented.quality-tabs', { role: 'group', 'aria-label': 'Co pokazać' }, tabs), info, pickBar, list, h('div.set-actions', more, forget));

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const running = () => !!state?.job && !state.job.finished_at;
  const picked = () => shown.filter((r) => r.box?.checked);

  /** Jedna zmiana naraz: drugie kliknięcie w trakcie nic nie robi. */
  async function guard(todo, msg = 'Nie udało się wczytać listy') {
    if (busy) return;
    busy = true; draw();
    try { await todo(); } catch (e) { failed(e, msg); } finally { busy = false; if (!signal.aborted) draw(); }
  }

  // ---------- stan ----------
  const ICON = { ok: 'check', missing: 'error', stuck: 'error' };
  function drawFolders(found) {
    if (!found) return; // w trakcie zadania serwer ich nie sprawdza
    folders.replaceChildren(...found.map((f) => h('li', { testid: 'files-folder', class: f.state === 'ok' ? 'ok' : 'bad' }, icon(ICON[f.state] || 'error'),
      h('div', h('code', { text: f.path }), h('div', { text: f.state === 'ok' ? 'Melodex może tu zapisywać.' : f.message }), f.help && h('div.muted', { text: f.help })))));
  }
  function drawBin(t) {
    binText.textContent = t.folder ? 'Pliki trafiają do folderu melodex-kosz w miejscu, które wybrano. Skanowanie go pomija.'
      : 'Domyślnie to ukryty folder w folderze biblioteki, czyli już na tym samym dysku albo udziale co muzyka. Możesz wybrać inny, byle na tym samym udziale.';
    binPaths.replaceChildren(...t.places.map((p) => h('code', { text: p })));
    const bad = t.problem || (t.apart.length ? `Na innym dysku niż kosz: ${t.apart.join(', ')}. Powtórek stamtąd nie da się przenieść do tego kosza.` : '');
    binWarn.hidden = !bad;
    binWarn.lastChild.textContent = bad;
    binReset.hidden = !t.folder;
  }
  const left = (j) => j.total - j.done - j.failed;
  function drawJob() {
    const j = state.job;
    job.hidden = !j;
    if (!j) return;
    const [doing, done] = JOB[j.kind], at = j.done + j.failed, pct = j.total ? Math.floor((at / j.total) * 100) : 0;
    const time = eta(running() && j.total ? at / j.total : 0);
    const text = running() ? withEta(`${doing}: ${fmtNum(at)} z ${fmtNum(j.total)}${j.current ? ` · ${j.current}` : ''}`, time)
      : [`${done}: ${nFiles(j.done)}.`, j.failed ? `Nie udało się: ${fmtNum(j.failed)}.` : '', j.halted ? `${j.halted.replace(/\.$/, '')}. Dlatego zadanie się zatrzymało.` : '', left(j) ? `Nietknięte: ${nFiles(left(j))}.` : ''].filter(Boolean).join(' ');
    if (jobText.textContent !== text) jobText.textContent = text;
    bar.hidden = stop.hidden = !running();
    close.hidden = running();
    stop.disabled = j.stopping;
    stop.lastChild.textContent = j.stopping ? 'Kończę bieżący plik…' : 'Zatrzymaj';
    fill.style.width = `${pct}%`;
    bar.setAttribute('aria-valuenow', String(pct));
    if (errors.childElementCount !== j.errors.length || !j.errors.length) errors.replaceChildren(...j.errors.map((e) => h('li', h('b', { text: e.label }), h('div', { text: e.message }))));
    errors.hidden = !j.errors.length;
  }
  function apply(s) {
    state = s;
    on.checked = s.on;
    asr.checked = s.asr;
    tools.checked = s.tools;
    work.hidden = !s.on;
    drawFolders(s.folders);
    if (s.folders || !s.on) drawBin(s.trash);
    drawJob();
    clearTimeout(timer);
    if (running() && !signal.aborted) timer = setTimeout(poll, POLL_MS);
  }
  const total = (id) => ({ pending: state.pending, history: state.history.total, copies: state.copies, trash: state.trash.total })[id];

  async function poll() {
    try {
      const s = await api.files(signal);
      if (signal.aborted) return;
      const ended = running() && s.job?.finished_at;
      apply(s);
      if (ended) await finished(s.job); else draw();
    } catch (e) {
      if (e.status === 401) failed(e); else if (!signal.aborted) timer = setTimeout(poll, POLL_MS * 5);
    }
  }
  async function finished(j) {
    busy = true; draw(); // zaznaczenie zrobione przed odświeżeniem listy i tak by przepadło
    if (j.done) toast(`${JOB[j.kind][1]}: ${nFiles(j.done)}`, { type: 'ok' });
    api.invalidate();
    await session.refreshLibrary().catch(() => {});
    if (signal.aborted) return;
    window.dispatchEvent(new Event('melodex:edits'));
    try { await reload(); } catch (e) { failed(e, 'Nie udało się wczytać listy'); } finally { busy = false; }
    if (signal.aborted) return;
    draw();
    if (!document.activeElement?.closest('input, dialog')) jobText.focus({ preventScroll: true });
  }
  signal.addEventListener('abort', () => clearTimeout(timer));

  // ---------- wiersze ----------
  const value = (f, v) => (v === null || v === '' || v === false ? 'brak' : f.field === 'cover' ? 'jest' : String(v));
  const changes = (fields) => h('dl.files-changes', fields.flatMap((f) => [
    h('dt', { text: FIELD[f.field] }),
    h('dd', { testid: `files-field-${f.field}` }, h('span.files-old', { text: value(f, f.old) }), h('span', { 'aria-hidden': 'true', text: ' → ' }), h('span.sr-only', { text: ' zmieni się na ' }),
      h('b', { text: f.field === 'cover' ? 'nowa okładka' : f.field === 'lyrics' ? `${f.new}…${f.timed ? ' (z czasami wersów)' : ''}${f.source === 'asr' ? ' (rozpoznany automatycznie)' : ''}` : value(f, f.new) }))]));
  const head = (t, extra) => h('div.quality-head', t.link ? h('a.quality-name', { href: t.link, text: t.title }) : h('span.quality-name', { text: t.title }), h('span.muted', { text: [t.artist, extra].filter(Boolean).join(' · ') }));
  const pathLine = (label, path) => h('div.files-path', h('span.muted', { text: label }), h('code', { text: path }));
  const ROW = {
    pending: (i) => ({ name: `${i.track.artist} – ${i.track.title}`, body: [head({ ...i.track, link: productHref(i.track) }), changes(i.fields), pathLine('Plik:', i.path)] }),
    history: (i) => ({ name: `${i.artist} – ${i.title}`, fixed: !i.can_undo, body: [head({ ...i, link: i.track_id && productHref({ id: i.track_id, title: i.title, artist: i.artist }) }, fmtDate(i.at, true)), changes(i.fields), pathLine('Plik:', i.path),
      !i.can_undo && h('div.hint', { text: i.track_id ? 'Ten utwór ma późniejszy zapis. Najpierw cofnij tamten.' : 'Tego utworu nie ma teraz w bibliotece.' })] }),
    copies: (i) => ({ name: `${i.artist} – ${i.title}`, body: [head(i, [i.format?.toUpperCase(), i.bitrate && `${fmtNum(i.bitrate)} kb/s`, fmtSize(i.size)].filter(Boolean).join(' · ')), pathLine('Do kosza:', i.path),
      pathLine(`Zostaje (${[i.kept.format?.toUpperCase(), i.kept.bitrate && `${fmtNum(i.kept.bitrate)} kb/s`].filter(Boolean).join(', ')}):`, i.kept.path)] }),
    trash: (i) => ({ name: `${i.artist} – ${i.title}`, body: [head(i, `${fmtSize(i.size)} · ${fmtDate(i.at, true)}`), pathLine('Wróci do:', i.path),
      i.kind === 'track' ? h('div.hint', { text: 'Ten utwór usunięto ze sklepu. Po przywróceniu wróci na listy i do ulubionych.' }) : i.kept ? pathLine(i.kind === 'swap' ? 'Zastąpił go:' : 'W sklepie jest:', i.kept.path) : h('p.note.warn', icon('error'), h('span', { text: 'Utworu, który miał zostać, nie ma już w bibliotece. To może być ostatni plik tego nagrania.' }))] }),
  };
  function row(item) {
    const r = ROW[tab](item);
    const box = h('input', { type: 'checkbox', testid: 'files-box', 'aria-label': `Zaznacz: ${r.name}`, disabled: !!r.fixed });
    box.addEventListener('change', draw);
    return { item, box, fixed: r.fixed, el: h('li', { testid: 'files-row' }, h('label.tidy-pick', box), h('div.t-text', r.body)) };
  }

  // ---------- lista ----------
  function describe() {
    const n = listed.total;
    if (tab === 'pending') return n ? `Poprawki czekają ${inFiles(n)}. Sprawdź, co się zmieni, i zatwierdź.` : 'Wszystkie poprawki są już w plikach.';
    if (tab === 'history') return n ? `Zapisy w plikach: ${fmtNum(n)}. Dane do ich cofania zajmują ${fmtSize(listed.bytes)}.` : 'Nie ma jeszcze żadnych zapisów.';
    if (tab === 'copies') return n ? `Kopie utworów scalonych w „Duplikaty i jakość”: ${nFiles(n)}, razem ${fmtSize(listed.bytes)}. Nikt ich w sklepie nie widzi.` : 'Nie ma scalonych kopii. Powtórzone utwory scalisz niżej, w „Duplikaty i jakość”.';
    return n ? `W koszu: ${nFiles(n)}, razem ${fmtSize(listed.bytes)}. Nic nie znika stąd samo.` : 'Kosz jest pusty.';
  }
  const LABEL = { pending: ['Zapisz zaznaczone', 'Zapisz wszystkie'], history: ['Cofnij zaznaczone'], copies: ['Przenieś zaznaczone', 'Przenieś wszystkie'], trash: ['Przywróć zaznaczone'] };
  function draw() {
    if (!state) return;
    const locked = busy || running(), n = picked().length, open_ = shown.filter((r) => !r.fixed);
    on.disabled = asr.disabled = tools.disabled = check.disabled = binPick.disabled = binReset.disabled = locked;
    TABS.forEach(([id], i) => { tabs[i].setAttribute('aria-pressed', String(id === tab)); const t = total(id); if (t !== null) tabs[i].lastElementChild.textContent = ` ${fmtNum(t)}`; });
    shown.forEach((r) => { r.box.disabled = locked || !!r.fixed; });
    all.disabled = locked || !open_.length;
    all.checked = !!n && n === open_.length;
    all.indeterminate = !!n && n < open_.length;
    pickBar.hidden = !shown.length;
    some.textContent = `${LABEL[tab][0]} (${fmtNum(n)})`;
    some.disabled = danger.disabled = locked || !n;
    every.hidden = !LABEL[tab][1] || !listed || listed.total <= shown.length && n === shown.length;
    every.textContent = `${LABEL[tab][1]} (${fmtNum(listed?.total || 0)})`;
    every.disabled = locked;
    danger.hidden = tab !== 'trash';
    danger.textContent = `Usuń na zawsze (${fmtNum(n)})`;
    more.hidden = !listed || shown.length >= listed.total;
    more.disabled = locked;
    forget.hidden = tab !== 'history' || !listed?.total;
    forget.disabled = locked;
  }
  async function load(add = false) {
    const my = ++turn;
    const r = await api.filesList(tab, { limit: PAGE, offset: add ? shown.length : 0 }, signal);
    if (my !== turn || signal.aborted) return;
    if (!add) { shown = []; list.replaceChildren(); }
    listed = r;
    const fresh = r.items.map(row);
    shown.push(...fresh);
    list.append(...fresh.map((x) => x.el));
    info.textContent = describe();
  }
  /** Poza guard(): zakładkę można zmienić także w trakcie zadania albo odświeżania, a spóźnioną odpowiedź odrzuci `turn`. */
  async function open(id) {
    tab = id; shown = []; listed = null;
    list.replaceChildren();
    info.textContent = 'Wczytywanie…';
    draw();
    try { await load(); draw(); } catch (e) { if (!signal.aborted && tab === id) info.textContent = 'Nie udało się wczytać listy.'; failed(e, 'Nie udało się wczytać listy'); }
  }
  async function reload() {
    apply(await api.files(signal));
    if (state.on && !signal.aborted) await load();
  }

  // ---------- zadania ----------
  /** Zawsze z pytaniem: to jedyne miejsce w Melodexie, które zmienia pliki z muzyką. */
  function ask(title, text, label, call) {
    confirmDialog({ title, text, label, async run() {
      const r = await call();
      if (signal.aborted) return;
      eta = createEta();
      apply({ ...state, job: r.job });
      draw();
      setTimeout(() => jobText.focus({ preventScroll: false }));
    } });
  }
  const WRITE = 'Dźwięk zostaje ten sam. Każdy zapis da się potem cofnąć w zakładce „Zapisane”.';
  const toTrash = () => `${state.trash.folder ? `Pliki trafią do folderu ${state.trash.places[0]}.` : 'Pliki trafią do ukrytego folderu w tej samej bibliotece.'} Możesz je przywrócić w zakładce „Kosz”.`;
  some.addEventListener('click', () => {
    const rows = picked().slice(0, MAX), n = rows.length, ids = rows.map((r) => r.item.id);
    if (tab === 'pending') ask(`Zapisać poprawki ${inFiles(n)}?`, WRITE, 'Zapisz w plikach', () => api.filesWrite({ items: rows.map((r) => ({ id: r.item.track.id, mark: r.item.mark })) }));
    if (tab === 'history') ask(`Cofnąć zapis ${inFiles(n)}?`, 'Pliki wrócą do stanu sprzed zapisu. Poprawki zostaną w Melodexie i znowu będą czekać na zapis.', 'Cofnij zapis', () => api.filesUndo(ids));
    if (tab === 'copies') ask(`Przenieść ${nFiles(n)} do kosza?`, toTrash(), 'Przenieś do kosza', () => api.filesTrash({ ids }));
    if (tab === 'trash') ask(`Przywrócić ${nFiles(n)}?`, 'Usunięte utwory wrócą do sklepu, a scalone kopie na swoje miejsca, dalej jako kopie. Podmieniony plik zamieni się miejscami z tym, który go zastąpił.', 'Przywróć', () => api.filesRestore(ids));
  });
  every.addEventListener('click', () => {
    const { total: n, mark } = listed;
    if (tab === 'pending') ask(`Zapisać poprawki ${inFiles(n)}?`, `To wszystkie czekające poprawki, także te, których nie widać teraz na liście. ${WRITE}`, 'Zapisz w plikach', () => api.filesWrite({ all: mark }));
    else ask(`Przenieść ${nFiles(n)} do kosza?`, `To wszystkie scalone kopie, także te, których nie widać teraz na liście. ${toTrash()}`, 'Przenieś do kosza', () => api.filesTrash({ all: mark }));
  });
  danger.addEventListener('click', () => {
    const ids = picked().slice(0, MAX).map((r) => r.item.id);
    const only = picked().filter((r) => r.item.kind === 'track').length;
    ask(`Usunąć na zawsze ${nFiles(ids.length)}?`, `Tego nie da się cofnąć: pliki znikną z dysku.${only ? ` Utwory usunięte ze sklepu (${fmtNum(only)}) mogą nie mieć żadnego innego pliku.` : ''}`, 'Usuń na zawsze', () => api.filesDelete(ids));
  });
  forget.addEventListener('click', () => confirmDialog({ title: 'Usunąć dane do cofania?', text: `Zwolni się ${fmtSize(listed.bytes)} w kontenerze Melodexa. Pliki z muzyką zostaną takie, jakie są, ale dotychczasowych zapisów nie da się już cofnąć.`, label: 'Usuń dane', async run() {
    apply(await api.filesForget());
    await guard(load);
    setTimeout(() => info.focus());
  } }));

  const save = (box) => guard(async () => {
    try { apply(await api.saveFiles({ on: on.checked, asr: asr.checked, tools: tools.checked })); } catch (e) { on.checked = state.on; asr.checked = state.asr; tools.checked = state.tools; throw e; }
    await session.load().catch(() => {}); // przyciski przy utworach
    if (signal.aborted) return;
    if (state.on) await load();
    window.dispatchEvent(new Event('melodex:files'));
    toast('Zapisano', { type: 'ok' });
    setTimeout(() => box.focus({ preventScroll: true }));
  }, 'Nie udało się zapisać');
  on.addEventListener('change', () => save(on));
  asr.addEventListener('change', () => save(asr));
  tools.addEventListener('change', () => save(tools));
  all.addEventListener('change', () => { shown.forEach((r) => { if (!r.fixed) r.box.checked = all.checked; }); draw(); });
  more.addEventListener('click', () => guard(() => load(true)));
  check.addEventListener('click', () => guard(async () => {
    const r = await api.checkFiles();
    if (signal.aborted) return;
    drawFolders(r.folders);
    const bad = r.folders.filter((f) => f.state !== 'ok').length;
    toast(bad ? `Bez zapisu: ${plural(bad, 'folder', 'foldery', 'folderów')}` : 'Melodex może zapisywać we wszystkich folderach', { type: bad ? 'error' : 'ok' });
    setTimeout(() => check.focus({ preventScroll: true }));
  }, 'Nie udało się sprawdzić folderów'));
  const setBin = (folder, box) => guard(async () => {
    binErr.textContent = '';
    try { apply(await api.filesTrashFolder(folder)); } catch (e) {
      if (signal.aborted || e.status === 401 || !e.status) throw e;
      binErr.textContent = e.message;
      return setTimeout(() => box.focus());
    }
    if (signal.aborted) return;
    toast(folder ? 'Zmieniono folder kosza' : 'Kosz jest znowu w folderze biblioteki', { type: 'ok' });
    setTimeout(() => (folder ? box : binPaths).focus({ preventScroll: true }));
  }, 'Nie udało się zmienić folderu kosza');
  binPick.addEventListener('click', () => pickFolder((p) => setBin(p, binPick)));
  binReset.addEventListener('click', () => setBin(null, binReset));
  const jobCall = (call) => async () => {
    try { const r = await call(); if (!signal.aborted) { apply({ ...state, job: r.job }); draw(); if (!r.job) info.focus({ preventScroll: true }); } } catch (e) { failed(e, 'Nie udało się zatrzymać'); }
  };
  stop.addEventListener('click', jobCall(() => api.filesStop()));
  close.addEventListener('click', jobCall(() => api.filesStop()));

  const el = h('section.card-panel', { testid: 'settings-files' }, h('h2', { text: 'Zapisywanie w plikach' }),
    h('p.muted', { text: 'Poprawione opisy, okładki i teksty możesz zapisać w samych plikach z muzyką, a zbędne przenieść do kosza. Dopóki tego nie włączysz, Melodex plików nie zmienia.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól zapisywać w plikach' }), h('span.muted', { text: 'Samo włączenie niczego nie zapisuje. Każdą zmianę najpierw zobaczysz i zatwierdzisz, a zapis da się cofnąć. Pliki zostają w swoich folderach.' }))),
    work);
  // Dopiero gdy ktoś dojdzie do tej karty: serwer sprawdza wtedy foldery.
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); guard(reload, 'Nie udało się wczytać ustawień'); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect());
  return el;
}
