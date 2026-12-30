// Ustawienia → „Kolejka”: co liczy kontener separacji, co czeka i co się nie udało (docs/API.md, QueueView).
import { api } from '../api.js';
import { h, debounce, fmtAgo, fmtDate, fmtLong, fmtNum, fmtSize, fmtTime, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { trackCover } from '../components/cover.js';
import { confirmDialog } from '../components/lists.js';
import { toast, toastError } from '../components/toast.js';
import { emptyState, spinner } from '../components/ui.js';
import { createEta, leftText } from '../eta.js';

const BUSY_MS = 3000, LONG_MS = 6000, IDLE_MS = 10000;
const LONG = 1000; // dłuższą kolejkę odświeżamy rzadziej
const PAGE = 25, BATCH_MAX = 500;
const UNKNOWN = 'jeszcze nie wiadomo';
const nTasks = (n) => plural(n, 'zadanie', 'zadania', 'zadań');
const refOf = (x) => `${x.kind}:${x.key}`;
const nameOf = (x) => (x.artist ? `${x.title} – ${x.artist}` : x.title || 'Utwór usunięty z biblioteki');
const kindOf = (x) => (x.kind === 'lyrics' ? 'Tekst' : x.kind === 'instruments' ? 'Bez perkusji i basu' : x.part ? 'Fragment demo' : 'Wokal i podkład');
/** Tekst zmieniamy tylko, gdy jest inny: czytnik nie powtarza tego samego przy każdym odświeżeniu. */
const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };

const spent = (s) => (s < 60 ? `${Math.round(s)} s` : s < 3600 ? `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s` : fmtLong(s));
const about = (s) => (s < 60 ? 'mniej niż minuta' : fmtLong(Math.ceil(s / 60) * 60));
/** „ok. 14:35”, a później niż za dobę także data. */
const clock = (sec) => {
  const at = new Date(Date.now() + sec * 1000);
  return `ok. ${at.toLocaleString('pl-PL', { hour: '2-digit', minute: '2-digit', ...(sec > 86400 ? { day: 'numeric', month: 'short' } : {}) })}`;
};

/** Lista, która między odświeżeniami zachowuje te same elementy: okładki nie migają, a przewinięcie i zaznaczenie zostają. */
function keyedList(el, make, keyOf = refOf) {
  let rows = new Map();
  return (items) => {
    const held = el.contains(document.activeElement) ? document.activeElement : null;
    const place = held && { id: held.dataset.testid, at: [...rows.values()].findIndex((r) => r.el.contains(held)) };
    const next = new Map();
    for (const x of items) {
      const row = rows.get(keyOf(x)) || make(x);
      row.update(x);
      next.set(keyOf(x), row);
    }
    for (const [key, row] of rows) if (!next.has(key)) row.el.remove();
    let at = el.firstElementChild;
    for (const { el: li } of next.values()) if (li === at) at = at.nextElementSibling; else el.insertBefore(li, at);
    rows = next;
    el.hidden = !next.size;
    if (!held || document.activeElement === held) return;
    // Wiersz przeskoczył albo zniknął: fokus idzie za nim lub na sąsiedni, żeby klawiatura nie zaczynała od góry strony.
    const li = held.isConnected ? null : [...next.values()][Math.min(place.at, next.size - 1)]?.el;
    const target = held.isConnected ? held : li && ([...li.querySelectorAll('button, a')].find((b) => b.dataset.testid === place.id && !b.hidden) || li.querySelector('button, a'));
    (target || el.closest('section')?.querySelector('h2'))?.focus({ preventScroll: true });
  };
}

/** Zwraca karty: stan i bieżące zadanie, czekające, nieudane, ostatnio ukończone. */
export function queueSettings(signal, onUnauthorized) {
  let state = null, timer = 0, seq = 0, busy = false, offset = 0, kind = 'all';
  const picked = new Map(); // refOf -> {kind, key, position}

  // ---------- zmiany ----------
  /** Każda zmiana: wysłane wcześniej odświeżenie nie może cofnąć widoku, a po odpowiedzi od razu wczytujemy nowy stan. */
  async function change(run) {
    if (busy) return null;
    busy = true;
    seq++;
    clearTimeout(timer);
    try { return await run(); } finally { busy = false; if (!signal.aborted) await refresh(); }
  }
  /** Zmiana z przycisku na stronie; w oknie potwierdzenia błąd pokazuje okno. */
  async function act(run, failed) {
    try { return await change(run); } catch (e) {
      if (signal.aborted) return null;
      if (e.status === 401) onUnauthorized(); else toastError(e, failed);
      return null;
    } finally {
      if (document.activeElement === document.body) pause.focus({ preventScroll: true }); // kliknięty przycisk zniknął razem z listą
    }
  }
  const send = async (action, items) => {
    const r = await api.stemsQueueBatch(items ? { action, items: items.map((x) => ({ kind: x.kind, key: x.key })) } : { action, failed: true });
    if (r.skipped && r.message) toast(r.message, { type: r.done ? 'info' : 'error', timeout: 6000 });
    return r;
  };
  const one = (action, x, failed) => act(() => send(action, [x]), failed);

  // ---------- wspólne kawałki wierszy ----------
  const iconBtn = (testid, ico, label, x, run) => h('button.icon-btn', { type: 'button', testid, title: label, 'aria-label': `${label}: ${nameOf(x)}`, on: { click: run } }, icon(ico));
  const art = (x, size = 64) => h('div.q-art', { 'aria-hidden': 'true' }, x.track_id ? trackCover(x, size) : h('div.cover.ph', icon('note')));
  const title = (x) => (x.track_id ? h('a.q-title', { href: `#/t/${x.track_id}`, text: nameOf(x), title: nameOf(x) }) : h('b.q-title', { text: nameOf(x) }));

  // ---------- stan i „Teraz” ----------
  const note = h('p.note', { testid: 'queue-offline', role: 'status', hidden: true }, icon('info'), h('span'));
  const summary = h('p.muted', { testid: 'queue-summary', role: 'status' });
  const extra = h('p.muted', { testid: 'queue-library', hidden: true });
  const tiles = {};
  const tile = (id, label) => {
    const value = h('div.kpi-value'), sub = h('div.kpi-sub');
    const el = h('div.kpi', { testid: `queue-kpi-${id}` }, h('div.kpi-label', { text: label }), value, sub);
    tiles[id] = (v, s = '') => { el.hidden = v == null; setText(value, v ?? ''); value.classList.toggle('q-unknown', v === UNKNOWN); setText(sub, s); };
    return el;
  };
  const kpis = h('div.kpis.q-kpis', { testid: 'queue-kpis' }, tile('state', 'Kontener separacji'), tile('waiting', 'Czeka'), tile('left', 'Do końca kolejki'), tile('stems', 'Tempo: wokal i podkład'),
    tile('lyrics', 'Tempo: teksty'), tile('cpu', 'Procesor'), tile('memory', 'Pamięć'), tile('disk', 'Dysk'));
  const pause = h('button.btn', { type: 'button', testid: 'queue-pause', on: { click: () => act(() => api.stemsQueuePause(!state.paused), 'Nie udało się zmienić stanu kolejki') } });
  const clear = h('button.btn', { type: 'button', testid: 'queue-clear', on: { click: () => confirmDialog({
    title: 'Wyczyścić kolejkę?', label: 'Wyczyść kolejkę',
    text: `Do usunięcia: ${nTasks(state.waiting.total + state.failed.total)}, razem z nieudanymi. Bieżące zadanie zostanie dokończone. Usunięte teksty nie wrócą do kolejki same.${state.library ? ' Przygotowywanie tekstów na zapas też się zatrzyma.' : ''}`,
    run: async () => { offset = 0; picked.clear(); await change(() => api.stemsQueueClear()); toast('Wyczyszczono kolejkę', { type: 'ok' }); },
  }) } }, icon('trash'), 'Wyczyść kolejkę');
  const actions = h('div.set-actions', pause, clear);
  const nowList = h('ul.q-list', { testid: 'queue-now-list' }), nowEmpty = h('p.muted', { testid: 'queue-now-empty' });
  const nowBox = h('div', h('h3.set-h3', { text: 'Teraz' }), nowEmpty, nowList);
  const drawNow = keyedList(nowList, (x) => {
    const eta = createEta(); // gdy serwer jeszcze nie zna tempa, liczymy je z postępu widzianego na stronie
    const bar = h('i'), info = h('div.q-sub'), time = h('div.q-sub', { testid: 'queue-now-time' }), pct = h('b.q-pct', { testid: 'queue-now-percent' });
    const progress = h('div.progress', { role: 'progressbar', 'aria-label': `Postęp: ${nameOf(x)}`, 'aria-valuemin': '0', 'aria-valuemax': '100' }, bar);
    const el = h('li.q-now', { testid: 'queue-now', 'data-key': refOf(x) }, art(x, 300), h('div.q-main', title(x), info, progress, time), pct,
      h('button.btn', { type: 'button', testid: 'queue-stop', 'aria-label': `Przerwij: ${nameOf(x)}`, on: { click: () => one('remove', x, 'Nie udało się przerwać zadania') } }, icon('close'), 'Przerwij'));
    return { el, update(y) {
      const n = Math.round(y.progress * 100), seen = eta(y.progress);
      setText(info, [kindOf(y), fmtTime(y.duration), y.background ? 'na zapas' : 'zlecone'].join(' · '));
      setText(pct, `${n}%`);
      bar.style.width = `${n}%`;
      progress.setAttribute('aria-valuenow', String(n));
      setText(time, [y.elapsed == null ? '' : `liczy od ${spent(y.elapsed)}`, y.left == null ? seen || `czas do końca: ${UNKNOWN}` : `${leftText(y.left)}, koniec ${clock(y.left)}`].filter(Boolean).join(' · '));
    } };
  });
  const loading = h('div', spinner('Sprawdzanie kolejki…'));
  const main = h('section.card-panel', { testid: 'settings-queue' }, h('h2', { text: 'Kolejka' }),
    h('p.muted', { text: 'Rozdzielanie wokalu i rozpoznawanie tekstów. Kontener separacji liczy po jednym utworze.' }), loading, note, summary, nowBox, actions, kpis, extra);

  // ---------- czekające ----------
  const search = h('input.field', { type: 'search', id: 'queue-search', testid: 'queue-search', placeholder: 'Tytuł lub wykonawca', autocomplete: 'off', maxlength: 200 });
  const kinds = h('div.segmented', { role: 'group', 'aria-label': 'Rodzaj zadań' }, [['all', 'Wszystko'], ['stems', 'Wokal i podkład'], ['lyrics', 'Teksty']].map(([id, text]) => (
    h('button', { type: 'button', testid: `queue-kind-${id}`, 'aria-pressed': String(id === kind), text, on: { click: () => {
      kind = id;
      for (const b of kinds.children) b.setAttribute('aria-pressed', String(b.dataset.testid === `queue-kind-${id}`));
      restart();
    } } }))));
  const count = h('p.muted.q-count', { testid: 'queue-count', role: 'status' });
  const all = h('input', { type: 'checkbox', testid: 'queue-pick-page' });
  const allRow = h('label.check-line', all, h('span', { text: 'Zaznacz wszystkie na tej stronie' }));
  const list = h('ul.q-list', { testid: 'queue-list' });
  const none = h('div', { testid: 'queue-none' });
  const boxes = () => [...list.querySelectorAll('input')];
  const drawRows = keyedList(list, (x) => {
    let row = x;
    const box = h('input', { type: 'checkbox', testid: 'queue-pick', 'aria-label': `Zaznacz: ${nameOf(x)}` });
    box.addEventListener('change', () => { if (box.checked) picked.set(refOf(row), row); else picked.delete(refOf(row)); drawPicked(); });
    const num = h('span.q-num'), info = h('div.q-sub'), when = h('div.q-when', { testid: 'queue-when' });
    const el = h('li.q-row', { testid: 'queue-row', 'data-key': refOf(x) }, h('label.u-pick', box), num, art(x), h('div.q-main', title(x), info), when,
      h('div.q-acts', iconBtn('queue-first', 'arrowUp', 'Zrób jako następny', x, () => one('first', x, 'Nie udało się zmienić kolejności')),
        iconBtn('queue-remove', 'close', 'Usuń z kolejki', x, () => one('remove', x, 'Nie udało się usunąć zadania'))));
    return { el, update(y) {
      row = y;
      if (picked.has(refOf(y))) picked.set(refOf(y), y); // aktualne miejsce w kolejce
      box.checked = picked.has(refOf(y));
      setText(num, `${fmtNum(y.position)}.`);
      setText(info, [kindOf(y), fmtTime(y.duration), y.background ? 'na zapas' : 'zlecone'].join(' · '));
      setText(when, y.starts_in == null ? (state.paused ? 'start po wznowieniu' : `start: ${UNKNOWN}`) : y.starts_in < 60 ? 'start za chwilę' : `start ${clock(y.starts_in)}`);
    } };
  });
  all.addEventListener('change', () => {
    for (const x of state.waiting.items) if (all.checked) picked.set(refOf(x), x); else picked.delete(refOf(x));
    for (const b of boxes()) b.checked = all.checked;
    drawPicked();
  });
  const sum = h('b', { role: 'status', testid: 'queue-picked' });
  const bulk = (testid, ico, text, run) => h('button.btn', { type: 'button', testid, on: { click: () => {
    if (picked.size > BATCH_MAX) { toast(`Naraz można zmienić najwyżej ${BATCH_MAX} zadań`, { type: 'error' }); return; }
    run([...picked.values()].sort((a, b) => a.position - b.position));
  } } }, icon(ico), text);
  const bar = h('div.users-bulk', { role: 'group', 'aria-label': 'Zmiany zaznaczonych zadań', testid: 'queue-bulk', hidden: true }, sum,
    h('button.btn.ghost', { type: 'button', testid: 'queue-pick-clear', text: 'Odznacz', on: { click: () => { picked.clear(); for (const b of boxes()) b.checked = false; drawPicked(); search.focus({ preventScroll: true }); } } }),
    h('div.users-bulk-actions',
      bulk('queue-bulk-first', 'arrowUp', 'Na początek', async (items) => {
        const r = await act(async () => { const out = await send('first', items); picked.clear(); offset = 0; return out; }, 'Nie udało się zmienić kolejności');
        if (r?.done) toast(`Przesunięto na początek: ${fmtNum(r.done)}`, { type: 'ok' });
      }),
      bulk('queue-bulk-remove', 'trash', 'Usuń', (items) => confirmDialog({ title: `Usunąć z kolejki ${nTasks(items.length)}?`, label: 'Usuń', text: 'Gotowe ścieżki i teksty zostają. Usunięte teksty nie wrócą do kolejki same.',
        run: async () => { const r = await change(async () => { const out = await send('remove', items); picked.clear(); return out; }); if (r?.done) toast(`Usunięto z kolejki: ${fmtNum(r.done)}`, { type: 'ok' }); } }))));
  function drawPicked() {
    const on = boxes().filter((b) => b.checked).length, n = boxes().length;
    all.checked = on > 0 && on === n;
    all.indeterminate = on > 0 && on < n;
    allRow.hidden = !n;
    bar.hidden = !picked.size;
    setText(sum, `Zaznaczono: ${fmtNum(picked.size)}`);
  }
  const turn = (by) => async () => { offset += by; await refresh(); count.scrollIntoView({ block: 'start' }); };
  const prev = h('button.btn', { type: 'button', testid: 'queue-prev', on: { click: turn(-PAGE) } }, icon('chevronLeft'), 'Poprzednia');
  const next = h('button.btn', { type: 'button', testid: 'queue-next', on: { click: turn(PAGE) } }, 'Następna', icon('chevronRight'));
  const where = h('span', { testid: 'queue-page' });
  const pager = h('nav.users-pager', { 'aria-label': 'Strony kolejki', hidden: true }, prev, where, next);
  const tools = h('div.q-tools', h('div', h('label.label', { for: 'queue-search', text: 'Szukaj w kolejce' }), search), kinds);
  const waitingCard = h('section.card-panel', { testid: 'settings-queue-waiting', hidden: true }, h('h2', { text: 'Czeka' }), tools, count, allRow, none, list, bar, pager);
  const filtered = () => kind !== 'all' || !!search.value.trim();
  const restart = () => { offset = 0; picked.clear(); refresh(); };
  search.addEventListener('input', debounce(restart, 250));

  // ---------- nieudane ----------
  const failedList = h('ul.q-list', { testid: 'queue-failed-list' }), failedCount = h('p.muted', { role: 'status', testid: 'queue-failed-count' });
  const drawFailed = keyedList(failedList, (x) => {
    const why = h('div.q-why', { testid: 'queue-why' }), info = h('div.q-sub');
    const again = h('button.btn', { type: 'button', testid: 'queue-retry', 'aria-label': `Spróbuj ponownie: ${nameOf(x)}`, on: { click: () => one('retry', x, 'Nie udało się ponowić zadania') } }, icon('refresh'), 'Spróbuj ponownie');
    return { el: h('li.q-failed', { testid: 'queue-failed', 'data-key': refOf(x) }, art(x), h('div.q-main', title(x), info, why),
      h('div.q-acts', again, iconBtn('queue-dismiss', 'close', 'Usuń', x, () => one('remove', x, 'Nie udało się usunąć zadania')))),
    update(y) { again.hidden = !y.retry; setText(info, `${kindOf(y)} · ${fmtTime(y.duration)}`); setText(why, y.error); } };
  });
  const retryAll = h('button.btn', { type: 'button', testid: 'queue-retry-all', on: { click: async () => {
    const r = await act(() => send('retry'), 'Nie udało się ponowić zadań');
    if (r?.done) toast(`Wróciło do kolejki: ${nTasks(r.done)}`, { type: 'ok' });
  } } }, icon('refresh'), 'Spróbuj ponownie wszystkie');
  const dismissAll = h('button.btn', { type: 'button', testid: 'queue-dismiss-all', on: { click: () => confirmDialog({ title: `Usunąć ${plural(state.failed.total, 'nieudane zadanie', 'nieudane zadania', 'nieudanych zadań')}?`, label: 'Usuń',
    text: 'Znikną tylko z tej listy. Każdy utwór możesz potem zlecić ponownie z jego strony.', run: () => change(() => send('remove')) }) } }, icon('trash'), 'Usuń wszystkie');
  const failedCard = h('section.card-panel', { testid: 'settings-queue-failed', hidden: true }, h('h2', { text: 'Nieudane' }), failedCount, failedList, h('div.set-actions', retryAll, dismissAll));

  // ---------- ostatnio ukończone ----------
  const recentList = h('ul.q-list', { testid: 'queue-recent-list' }), recentEmpty = h('p.muted', { text: 'Nic się jeszcze nie skończyło.' });
  const drawRecent = keyedList(recentList, (x) => {
    const info = h('div.q-sub'), when = h('div.q-when');
    return { el: h('li.q-done', { testid: 'queue-recent' }, art(x), h('div.q-main', title(x), info), when),
      update(y) { setText(info, `${kindOf(y)} · ${fmtTime(y.duration)} · trwało ${spent(y.seconds)}`); setText(when, fmtAgo(y.finished)); when.title = fmtDate(y.finished, true); } };
  }, (x) => `${refOf(x)}@${x.finished}`); // ten sam utwór mógł skończyć się dwa razy
  const recentCard = h('section.card-panel', { testid: 'settings-queue-recent', hidden: true }, h('h2', { text: 'Ostatnio ukończone' }), recentEmpty, recentList);

  // ---------- rysowanie ----------
  function drawTiles(s) {
    const w = s.worker, online = s.state === 'online', running = s.now.length > 0;
    tiles.state(s.state === 'outdated' ? 'Działa' : !online ? null : s.paused ? 'Wstrzymany' : 'Działa',
      s.state === 'outdated' ? 'wymaga aktualizacji' : s.paused ? (running ? 'kończy bieżące zadanie' : 'nie zaczyna nowych zadań') : running ? 'pracuje' : 'nic nie liczy');
    tiles.waiting(online ? fmtNum(s.waiting.total) : w ? fmtNum(w.queued) : null, online ? plural(s.waiting.total, 'zadanie', 'zadania', 'zadań').replace(/^[\d\s]+/, '') : 'w kontenerze');
    tiles.left(!online ? null : !s.waiting.total && !running ? '0 min' : s.seconds == null ? UNKNOWN : about(s.seconds),
      s.seconds == null ? 'po pierwszych ukończonych zadaniach' : s.paused ? 'pracy po wznowieniu' : s.waiting.total || running ? `koniec ${clock(s.seconds)}` : 'nic nie czeka');
    for (const id of ['stems', 'lyrics']) tiles[id](!online ? null : s.pace[id] == null ? UNKNOWN : spent(s.pace[id] * 60), s.pace[id] == null ? 'po pierwszym ukończonym zadaniu' : 'na minutę muzyki');
    tiles.cpu(w?.cpu != null ? `${Math.round(w.cpu * 100)}%` : w?.cpus ? `${w.threads ? Math.min(w.threads, w.cpus) : w.cpus} z ${w.cpus}` : null, w?.cpu != null ? 'zajęte' : 'rdzeni do tej pracy');
    const used = (total, free) => [`${Math.round(((total - free) / total) * 100)}%`, `${fmtSize(total - free)} z ${fmtSize(total)}`];
    tiles.memory(...(w?.memory?.total ? used(w.memory.total, w.memory.available) : [null]));
    tiles.disk(...(w?.disk?.total ? used(w.disk.total, w.disk.free) : [null]));
    kpis.hidden = [...kpis.children].every((x) => x.hidden);
  }

  function showNote(...parts) {
    const text = note.querySelector('span'), want = parts.map((p) => p.textContent ?? p).join('');
    note.hidden = !parts.length;
    if (text.textContent !== want) text.replaceChildren(...parts);
  }

  function draw(s) {
    state = s;
    loading.remove();
    const online = s.state === 'online', running = s.now.length > 0, { total, matched, items } = s.waiting;
    if (online) showNote();
    else if (s.state === 'not_installed') showNote('Kontener separacji nie jest zainstalowany. Instrukcja jest w Ustawieniach, w części ', h('a', { href: '#/settings/separacja', text: 'Kontener separacji' }), '.');
    else if (s.state === 'outdated') showNote('Kontener separacji wymaga aktualizacji, żeby pokazać kolejkę. Zaktualizujesz go w Ustawieniach: ', h('a', { href: '#/settings/system', text: 'System' }), '.');
    else showNote('Kontener separacji nie odpowiada. Lista pojawi się sama, gdy wróci.');
    for (const el of [summary, nowBox, actions]) el.hidden = !online;
    drawTiles(s);
    waitingCard.hidden = !online;
    failedCard.hidden = !online || !s.failed.total;
    recentCard.hidden = !online || !s.recent; // null: starszy kontener tego nie pamięta
    extra.hidden = !online || !s.library;
    if (!online) return;

    setText(summary, total || running || s.failed.total ? [
      s.paused ? (running ? 'Wstrzymana, kończy bieżący utwór' : 'Wstrzymana') : running ? 'Pracuje' : total ? 'Zaraz ruszy' : 'Nic nie jest teraz liczone',
      `czeka ${fmtNum(total)}`, s.failed.total ? `nieudane: ${fmtNum(s.failed.total)}` : ''].filter(Boolean).join(', ') + '.'
      : s.paused ? 'Wstrzymana i pusta.' : 'Pusta. Nic nie jest teraz liczone.');
    if (pause.dataset.paused !== String(s.paused)) { pause.dataset.paused = String(s.paused); pause.replaceChildren(icon(s.paused ? 'play' : 'pause'), s.paused ? 'Wznów' : 'Wstrzymaj'); }
    clear.hidden = !(total + s.failed.total);
    setText(nowEmpty, s.paused ? 'Kolejka jest wstrzymana.' : total ? 'Zaraz ruszy następne zadanie.' : 'Nic nie jest teraz liczone.');
    nowEmpty.hidden = running;
    drawNow(s.now);
    setText(extra, s.library ? `Na zapas czeka ${plural(s.library, 'tekst', 'teksty', 'tekstów')} z biblioteki${s.until ? `. Praca na zapas skończy się o ${s.until.slice(11, 16)} czasu serwera, a reszta poczeka na następny raz` : ''}.` : '');

    for (const x of s.now) picked.delete(refOf(x)); // właśnie ruszyły, więc już nie czekają
    drawRows(items);
    setText(count, !total ? '' : filtered() ? `Pasuje ${fmtNum(matched)} z ${fmtNum(total)}` : matched > PAGE ? `${nTasks(total)}, widoczne ${fmtNum(offset + 1)}–${fmtNum(offset + items.length)}` : nTasks(total));
    const pages = Math.ceil(matched / PAGE), empty = items.length ? '' : total ? 'filter' : 'none';
    if (none.dataset.empty !== empty) {
      none.dataset.empty = empty;
      none.replaceChildren(...(empty === 'filter' ? [emptyState('search', 'Nic nie znaleziono', 'Żadne czekające zadanie nie pasuje do wyszukiwania i filtra.')]
        : empty ? [h('p.muted', { text: 'Nic nie czeka.' })] : []));
    }
    tools.hidden = !total && !filtered();
    pager.hidden = pages < 2;
    prev.disabled = !offset;
    next.disabled = offset + PAGE >= matched;
    setText(where, `Strona ${fmtNum(offset / PAGE + 1)} z ${fmtNum(pages)}`);
    drawPicked();

    drawFailed(s.failed.items);
    setText(failedCount, s.failed.total > s.failed.items.length ? `${nTasks(s.failed.total)}, widoczne najnowsze ${fmtNum(s.failed.items.length)}` : nTasks(s.failed.total));
    retryAll.hidden = !s.failed.items.some((x) => x.retry);
    drawRecent(s.recent || []);
    recentEmpty.hidden = !!s.recent?.length;
  }

  // ---------- odświeżanie ----------
  const visible = () => !document.hidden && main.offsetParent !== null;
  /** Ukryta karta nie pyta serwera; wraca do pracy, gdy znów ją widać. */
  async function refresh() {
    clearTimeout(timer);
    if (signal.aborted || busy || !visible()) return;
    const mine = ++seq;
    let wait = IDLE_MS;
    try {
      const s = await api.stemsQueueView({ kind, q: search.value.trim(), limit: PAGE, offset }, signal);
      if (signal.aborted || mine !== seq) return;
      if (offset && offset >= s.waiting.matched && s.state === 'online') { // ostatnia strona właśnie zniknęła
        offset = Math.max(0, Math.ceil(s.waiting.matched / PAGE) - 1) * PAGE;
        await refresh();
        return;
      }
      draw(s);
      if (s.now.length || (s.waiting.total && !s.paused)) wait = s.waiting.total > LONG ? LONG_MS : BUSY_MS;
    } catch (e) {
      if (signal.aborted || mine !== seq) return;
      if (e.status === 401) { onUnauthorized(); return; }
      loading.remove();
      showNote(e.message); // ostatni znany stan zostaje na stronie
      if (!state) for (const el of [nowBox, actions, kpis]) el.hidden = true;
    }
    clearTimeout(timer);
    timer = setTimeout(refresh, wait);
  }

  document.addEventListener('visibilitychange', refresh, { signal });
  let shown = false;
  const watch = new ResizeObserver(() => { if (visible() !== shown) { shown = !shown; if (shown) refresh(); } });
  watch.observe(main);
  signal.addEventListener('abort', () => { clearTimeout(timer); watch.disconnect(); });
  for (const el of [nowBox, actions, kpis]) el.hidden = true; // do pierwszej odpowiedzi
  const cards = [main, waitingCard, failedCard, recentCard];
  for (const card of cards) card.querySelector('h2').tabIndex = -1; // tu wraca fokus po ostatnim wierszu listy
  return cards;
}
