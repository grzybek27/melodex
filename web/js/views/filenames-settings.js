// Ustawienia → Biblioteka: nazwy plików z opisu, „Wykonawca - Tytuł” (docs/API.md, /api/settings/filenames). Tylko po zatwierdzeniu, folder zostaje.
import { api } from '../api.js';
import { h, fmtDate, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { confirmDialog } from '../components/lists.js';
import { productHref } from '../components/product.js';
import { createEta, withEta } from '../eta.js';

const PAGE = 20, POLL_MS = 1000, MAX = 1000; // tyle zaznaczonych naraz przyjmuje serwer
const TABS = [['pending', 'Do zmiany'], ['history', 'Zmienione']];
const JOB = { rename: ['Zmienianie nazw', 'Zmieniono nazwy'], unrename: ['Przywracanie nazw', 'Przywrócono nazwy'] };
const nFiles = (n) => plural(n, 'plik', 'pliki', 'plików');
const ofFiles = (n) => (n === 1 ? 'nazwę 1 pliku' : `nazwy ${fmtNum(n)} plików`);

export function filenamesSettings(signal, onUnauthorized) {
  let state = null, tab = 'pending', shown = [], listed = null, busy = false, timer = 0, turn = 0, eta = createEta(), ready = false, missed = false;
  const on = h('input', { type: 'checkbox', testid: 'filenames-on', disabled: true });
  const need = h('p.note', { testid: 'filenames-need', hidden: true }, icon('info'), h('span', { text: 'Najpierw włącz „Zapisywanie w plikach” w karcie wyżej.' }));
  const jobText = h('p', { testid: 'filenames-job-text', role: 'status', tabindex: '-1' });
  const fill = h('i'), bar = h('div.progress', { role: 'progressbar', 'aria-label': 'Postęp', 'aria-valuemin': '0', 'aria-valuemax': '100' }, fill);
  const errors = h('ul.files-errors', { testid: 'filenames-errors', 'aria-label': 'Pliki, z którymi się nie udało' });
  const stop = h('button.btn', { type: 'button', testid: 'filenames-stop' }, icon('close'), h('span', { text: 'Zatrzymaj' }));
  const close = h('button.btn.ghost', { type: 'button', testid: 'filenames-close', text: 'Zamknij' });
  const job = h('div.files-job', { testid: 'filenames-job', hidden: true }, jobText, bar, errors, h('div.set-actions', stop, close));
  const tabs = TABS.map(([id, name]) => h('button', { type: 'button', testid: `filenames-tab-${id}`, on: { click: () => open(id) } }, name, h('span.quality-n')));
  const info = h('p.muted', { testid: 'filenames-info', role: 'status', tabindex: '-1' });
  const all = h('input', { type: 'checkbox', testid: 'filenames-all' });
  const some = h('button.btn.primary', { type: 'button', testid: 'filenames-some' });
  const every = h('button.btn', { type: 'button', testid: 'filenames-every' });
  const pickBar = h('div.tidy-bar', h('label.check-line', all, h('span', { text: 'Zaznacz pokazane' })), some, every);
  const list = h('ul.edit-list.tidy-list.files-list', { testid: 'filenames-list' });
  const more = h('button.btn', { type: 'button', testid: 'filenames-more', text: 'Pokaż więcej' });
  const forget = h('button.btn.ghost', { type: 'button', testid: 'filenames-forget', text: 'Wyczyść listę' });
  const work = h('div', { hidden: true }, job, h('div.segmented.quality-tabs', { role: 'group', 'aria-label': 'Co pokazać' }, tabs), info, pickBar, list, h('div.set-actions', more, forget));

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const running = () => !!state?.job && !state.job.finished_at;
  const picked = () => shown.filter((r) => r.box.checked);

  /** Jedna zmiana naraz: drugie kliknięcie w trakcie nic nie robi. */
  async function guard(todo, msg = 'Nie udało się wczytać listy') {
    if (busy) return;
    busy = true; draw();
    try { await todo(); } catch (e) { failed(e, msg); } finally { busy = false; if (!signal.aborted) draw(); }
    if (missed && !signal.aborted) refresh();
  }
  /** Zmiana w karcie wyżej mogła przyjść w trakcie wczytywania; wtedy zaraz po nim pytamy jeszcze raz. */
  function refresh() { missed = busy; guard(reload, 'Nie udało się wczytać ustawień'); }

  // ---------- zadanie ----------
  function drawJob() {
    const j = state.job;
    job.hidden = !j;
    if (!j) return;
    const [doing, done] = JOB[j.kind], at = j.done + j.failed, pct = j.total ? Math.floor((at / j.total) * 100) : 0, left = j.total - at;
    const time = eta(running() && j.total ? at / j.total : 0);
    const text = running() ? withEta(`${doing}: ${fmtNum(at)} z ${fmtNum(j.total)}${j.current ? ` · ${j.current}` : ''}`, time)
      : [`${done}: ${nFiles(j.done)}.`, j.failed ? `Nie udało się: ${fmtNum(j.failed)}.` : '', j.halted ? `${j.halted.replace(/\.$/, '')}. Dlatego zadanie się zatrzymało.` : '', left ? `Nietknięte: ${nFiles(left)}.` : ''].filter(Boolean).join(' ');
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
    on.checked = s.on && s.files;
    need.hidden = s.files;
    work.hidden = !(s.on && s.files);
    drawJob();
    clearTimeout(timer);
    if (running() && !signal.aborted) timer = setTimeout(poll, POLL_MS);
  }
  async function poll() {
    try {
      const s = await api.filenames(signal);
      if (signal.aborted) return;
      const ended = running() && s.job?.finished_at;
      apply(s);
      if (!ended) { draw(); return; }
      busy = true; draw(); // zaznaczenie zrobione przed odświeżeniem listy i tak by przepadło
      if (s.job.done) toast(`${JOB[s.job.kind][1]}: ${nFiles(s.job.done)}`, { type: 'ok' });
      api.invalidate();
      try { await reload(); } catch (e) { failed(e, 'Nie udało się wczytać listy'); } finally { busy = false; }
      if (signal.aborted) return;
      draw();
      if (!document.activeElement?.closest('input, dialog')) jobText.focus({ preventScroll: true });
    } catch (e) {
      if (e.status === 401) failed(e); else if (!signal.aborted) timer = setTimeout(poll, POLL_MS * 5);
    }
  }
  signal.addEventListener('abort', () => clearTimeout(timer));

  // ---------- lista ----------
  function row(item) {
    const t = item.track || item, label = `${t.artist} – ${t.title}`, past = tab === 'history', link = item.track ? item.track : item.track_id && { id: item.track_id };
    const fixed = past && !item.can_undo;
    const box = h('input', { type: 'checkbox', testid: 'filenames-box', 'aria-label': `Zaznacz: ${label}`, disabled: fixed });
    box.addEventListener('change', draw);
    const el = h('li', { testid: 'filenames-row' }, h('label.tidy-pick', box), h('div.t-text',
      h('div.quality-head', link ? h('a.quality-name', { href: productHref(link), text: label }) : h('span.quality-name', { text: label }), past && h('span.muted', { text: fmtDate(item.at, true) })),
      h('dl.files-changes',
        h('dt', { text: past ? 'Była' : 'Jest' }), h('dd.files-old', { testid: 'filenames-old', text: item.old }),
        h('dt', { text: past ? 'Jest' : 'Będzie' }), h('dd', { testid: 'filenames-new' }, h('b', { text: item.new }))),
      h('div.files-path', h('span.muted', { text: 'Folder:' }), h('code', { text: item.folder })),
      fixed && h('div.hint', { text: item.track_id ? 'Ten plik ma już inną nazwę albo leży w innym miejscu.' : 'Tego utworu nie ma teraz w bibliotece.' })));
    return { item, box, fixed, el };
  }
  const describe = (n) => (tab === 'pending'
    ? n ? `Nazwa niezgodna z opisem: ${nFiles(n)}.` : 'Wszystkie pliki mają już nazwy zgodne z opisem.'
    : n ? `Zmienione nazwy: ${fmtNum(n)}. Każdą możesz przywrócić.` : 'Nie ma jeszcze zmienionych nazw.');
  const LABEL = { pending: ['Zmień zaznaczone', 'Zmień wszystkie'], history: ['Przywróć zaznaczone'] };
  function draw() {
    if (!state) return;
    const locked = busy || running(), n = picked().length, free = shown.filter((r) => !r.fixed);
    on.disabled = locked || !state.files;
    TABS.forEach(([id], i) => { tabs[i].setAttribute('aria-pressed', String(id === tab)); if (state[id] !== null) tabs[i].lastElementChild.textContent = ` ${fmtNum(state[id])}`; });
    shown.forEach((r) => { r.box.disabled = locked || r.fixed; });
    all.disabled = locked || !free.length;
    all.checked = !!n && n === free.length;
    all.indeterminate = !!n && n < free.length;
    pickBar.hidden = !shown.length;
    some.textContent = `${LABEL[tab][0]} (${fmtNum(n)})`;
    some.disabled = locked || !n;
    every.hidden = !LABEL[tab][1] || !listed || (listed.total <= shown.length && n === shown.length);
    every.textContent = `${LABEL[tab][1]} (${fmtNum(listed?.total || 0)})`;
    every.disabled = locked;
    more.hidden = !listed || shown.length >= listed.total;
    more.disabled = forget.disabled = locked;
    forget.hidden = tab !== 'history' || !listed?.total;
  }
  async function load(add = false) {
    const my = ++turn;
    const r = await api.filenamesList(tab, { limit: PAGE, offset: add ? shown.length : 0 }, signal);
    if (my !== turn || signal.aborted) return;
    if (!add) { shown = []; list.replaceChildren(); }
    listed = r;
    const fresh = r.items.map(row);
    shown.push(...fresh);
    list.append(...fresh.map((x) => x.el));
    info.textContent = describe(r.total);
  }
  async function open(id) {
    tab = id; shown = []; listed = null;
    list.replaceChildren();
    info.textContent = 'Wczytywanie…';
    draw();
    try { await load(); draw(); } catch (e) { if (!signal.aborted && tab === id) info.textContent = 'Nie udało się wczytać listy.'; failed(e, 'Nie udało się wczytać listy'); }
  }
  async function reload() {
    apply(await api.filenames(signal));
    if (state.on && state.files && !running() && !signal.aborted) await load();
  }

  // ---------- czynności ----------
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
  const SAFE = 'Pliki zostaną w swoich folderach, a w sklepie nic się nie zmieni. Dawne nazwy przywrócisz w zakładce „Zmienione”.';
  some.addEventListener('click', () => {
    const rows = picked().slice(0, MAX), n = rows.length;
    if (tab === 'pending') ask(`Zmienić ${ofFiles(n)}?`, SAFE, 'Zmień nazwy', () => api.filenamesRename({ items: rows.map((r) => ({ id: r.item.track.id, mark: r.item.mark })) }));
    else ask(`Przywrócić ${ofFiles(n)}?`, 'Pliki dostaną z powrotem nazwy sprzed zmiany.', 'Przywróć nazwy', () => api.filenamesUndo(rows.map((r) => r.item.id)));
  });
  every.addEventListener('click', () => ask(`Zmienić ${ofFiles(listed.total)}?`, `To cała lista, także to, czego teraz nie widać. ${SAFE}`, 'Zmień nazwy', () => api.filenamesRename({ all: listed.mark })));
  forget.addEventListener('click', () => confirmDialog({ title: 'Wyczyścić listę zmienionych nazw?', text: 'Pliki zostaną takie, jakie są, ale dawnych nazw nie da się już przywrócić.', label: 'Wyczyść listę', async run() {
    apply(await api.filenamesForget());
    await guard(load);
    setTimeout(() => info.focus());
  } }));
  on.addEventListener('change', () => guard(async () => {
    try { apply(await api.saveFilenames(on.checked)); } catch (e) { on.checked = state.on; throw e; }
    if (signal.aborted) return;
    if (state.on) await load();
    toast('Zapisano', { type: 'ok' });
    setTimeout(() => on.focus({ preventScroll: true }));
  }, 'Nie udało się zapisać'));
  all.addEventListener('change', () => { shown.forEach((r) => { if (!r.fixed) r.box.checked = all.checked; }); draw(); });
  more.addEventListener('click', () => guard(() => load(true)));
  const jobCall = async () => {
    try { const r = await api.filesStop(); if (!signal.aborted) { apply({ ...state, job: r.job }); draw(); if (!r.job) info.focus({ preventScroll: true }); } } catch (e) { failed(e, 'Nie udało się zatrzymać'); }
  };
  stop.addEventListener('click', jobCall);
  close.addEventListener('click', jobCall);

  const el = h('section.card-panel', { testid: 'settings-filenames' }, h('h2', { text: 'Nazwy plików' }),
    h('p.muted', { text: 'Pliki mogą nazywać się tak, jak utwór w sklepie: „Wykonawca - Tytuł”. Zmienia się tylko nazwa, każdy plik zostaje w swoim folderze. Leżące obok teksty .lrc i .txt dostają tę samą nazwę.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól zmieniać nazwy plików' }), h('span.muted', { text: 'Samo włączenie niczego nie zmienia. Najpierw zobaczysz listę nowych nazw i ją zatwierdzisz.' }))), need, work);
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); ready = true; guard(reload, 'Nie udało się wczytać ustawień'); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect());
  // Włączenie albo wyłączenie zapisu w karcie wyżej decyduje też o tej.
  window.addEventListener('melodex:files', () => { if (ready) refresh(); }, { signal });
  return el;
}
