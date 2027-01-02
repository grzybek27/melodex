// Ustawienia → Biblioteka: ten sam album pod kilkoma nazwami, różne okładki i złe numery utworów (docs/API.md, /api/settings/albums).
// Nic nie zmienia się bez zgody administratora.
import { api } from '../api.js';
import { h, fmtDate, fmtNum, nTracks, plural, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { trackCover } from '../components/cover.js';
import { toast, toastError } from '../components/toast.js';
import { playButton, productHref } from '../components/product.js';
import { session } from '../session.js';

const PAGE = 20, POLL_MS = 2000, BULK = 100; // tyle poprawek naraz przyjmuje serwer
const KINDS = { spelling: 'Nazwy', covers: 'Okładki', numbers: 'Numery' };
const some = (list, max = 12) => `${list.slice(0, max).join(', ')}${list.length > max ? ` i ${fmtNum(list.length - max)} innych` : ''}`;
let uid = 0;

export function albumsSettings(signal, onUnauthorized) {
  let kind = null, shown = [], busy = false, timer = 0, state = null, started = false; // shown: [{ item, el, value() }]
  const on = h('input', { type: 'checkbox', testid: 'albums-on', disabled: true });
  const count = h('p.muted', { testid: 'albums-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const last = h('div.edit-last', { testid: 'albums-last', hidden: true });
  const tabs = [null, ...Object.keys(KINDS)].map((k) => {
    const n = h('span.quality-n'), el = h('button', { type: 'button', testid: `albums-kind-${k || 'all'}`, 'aria-pressed': String(k === kind) }, KINDS[k] || 'Wszystko', ' ', n);
    el.addEventListener('click', () => guard(async () => { kind = k; tabs.forEach((t) => t.el.setAttribute('aria-pressed', String(t.k === k))); await reload(); }));
    return { k, el, n };
  });
  const text = h('p', { testid: 'albums-compare', role: 'status' });
  const fill = h('i'), bar = h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Porównywanie okładek', hidden: true }, fill);
  const run = h('button.btn', { type: 'button', testid: 'albums-run' });
  const compare = h('div.genre-work', text, bar, run);
  const every = h('button.btn.albums-every', { type: 'button', testid: 'albums-every', hidden: true }, icon('check'), h('span'));
  const list = h('ul.edit-list.albums-list', { testid: 'albums-list', 'aria-label': 'Albumy do przejrzenia' });
  const more = h('button.btn', { type: 'button', testid: 'albums-more', text: 'Pokaż więcej', hidden: true });
  const skippedText = h('span.muted'), unskip = h('button.btn.ghost', { type: 'button', testid: 'albums-unskip', text: 'Pokaż je znowu' });
  const skipped = h('div.tidy-skipped', { testid: 'albums-skipped', hidden: true }, skippedText, unskip);
  const body = h('div', { hidden: true }, h('div.segmented.quality-tabs', { role: 'group', 'aria-label': 'Co pokazać' }, tabs.map((t) => t.el)), compare, last, count, every, list, h('div.set-actions', more), skipped);

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const sure = () => shown.filter((r) => r.item.kind === 'spelling' && r.item.sure).slice(0, BULK);
  function lock() {
    [on, run, more, unskip, every, ...body.querySelectorAll('[data-act]')].forEach((b) => { b.disabled = busy; });
    if (!busy) shown.forEach((r) => r.sync());
    const n = sure().length;
    every.hidden = n < 2;
    every.lastChild.textContent = `Popraw wszystkie pewne nazwy (${fmtNum(n)})`;
  }
  /** Jedna zmiana naraz: drugie kliknięcie w trakcie nic nie robi. */
  async function guard(todo, msg = 'Nie udało się wczytać albumów') {
    if (busy) return;
    busy = true; lock();
    try { await todo(); } catch (e) { failed(e, msg); } finally { busy = false; if (!signal.aborted) lock(); }
  }

  // ---------- jeden album ----------
  const tracksOf = (item) => h('details.albums-tracks', h('summary', { text: `Zobacz ${nTracks(item.total)}` }),
    h('ul', item.tracks.map((t) => h('li', playButton(t, { cls: 'icon-btn', testid: 'albums-play' }), h('div.t-text', h('a', { href: productHref(t), text: t.title }), h('span.muted', { text: [t.artist, item.kind === 'spelling' && t.album].filter(Boolean).join(' · ') }))))));

  const PARTS = {
    spelling(item) {
      const id = `album-name-${++uid}`, input = h('input.field', { id, testid: 'albums-name', maxlength: 300, autocomplete: 'off' });
      input.value = item.album;
      const names = item.names.map((n) => h('button.gap-hint', { type: 'button', testid: 'albums-pick', dataset: { act: '1' }, on: { click: () => { input.value = n.name; input.focus(); r.sync(); } } }, h('b', { text: n.name }), h('span', { text: nTracks(n.count) })));
      input.addEventListener('input', () => r.sync());
      const r = { say: 'Ten sam album ma kilka nazw.', el: h('div', h('div.gap-hints', { role: 'group', 'aria-label': 'Obecne nazwy' }, names), h('label.label', { for: id, text: 'Nazwa po poprawce' }), input),
        value: () => input.value.trim() && { name: input.value.trim() }, more: true };
      return r;
    },
    covers(item) {
      const name = `album-cover-${++uid}`;
      const picks = item.covers.map((c, i) => {
        const t = item.tracks.find((x) => x.id === c.track_id), box = h('input', { type: 'radio', name, value: String(c.track_id), checked: i === 0, testid: 'albums-cover' });
        box.setAttribute('aria-label', `Okładka, którą ma teraz ${nTracks(c.count)}${t ? `, np. ${t.title}` : ''}`);
        return { box, el: h('label.albums-pick', t ? trackCover(t, 150) : null, h('span', box, nTracks(c.count))) };
      });
      const bare = item.bare ? ` ${plural(item.bare, 'utwór', 'utwory', 'utworów')} bez okładki też ${item.bare === 1 ? 'ją dostanie' : 'ją dostaną'}.` : '';
      return { say: `Utwory z tego albumu mają różne okładki. Wybierz tę, która ma być wszędzie.${bare}`, el: h('div.albums-covers', { role: 'radiogroup', 'aria-label': 'Okładka albumu' }, picks.map((p) => p.el)),
        value: () => ({ track_id: Number(picks.find((p) => p.box.checked).box.value) }), more: true };
    },
    numbers(item) {
      const without = item.tracks.filter((t) => !t.track_no).length;
      const say = [item.repeated.length && `Powtórzony numer: ${some(item.repeated)}.`, without && `Bez numeru: ${nTracks(without)}.`, item.missing.length && `Brakuje numerów: ${some(item.missing)}.`,
        !item.repeated.length && !without && 'Możliwe, że w bibliotece nie ma całego albumu.'].filter(Boolean).join(' ');
      const rows = item.tracks.map((t) => {
        const guess = item.suggested[t.id], input = h('input.field', { type: 'text', inputmode: 'numeric', maxlength: 4, testid: 'albums-number', 'aria-label': `Numer: ${trackLabel(t)}` });
        input.value = guess ?? t.track_no ?? '';
        input.addEventListener('input', () => r.sync());
        const flag = guess ? 'propozycja z nazwy pliku' : !t.track_no ? 'bez numeru' : item.repeated.includes(t.track_no) ? 'powtórzony' : '';
        return { t, input, el: h('li', input, h('div.t-text', h('a', { href: productHref(t), text: t.title }), h('span.muted', { text: [t.artist, flag].filter(Boolean).join(' · ') })), playButton(t, { cls: 'icon-btn', testid: 'albums-play' })) };
      });
      const read = ({ input }) => { const v = input.value.trim(); return !v ? null : /^\d{1,4}$/.test(v) && Number(v) ? Number(v) : undefined; };
      const r = { say, el: h('ol.albums-numbers', rows.map((x) => x.el)), value: () => {
        const all = rows.map((x) => [x.t, read(x)]);
        rows.forEach((x, i) => { if (all[i][1] === undefined) x.input.setAttribute('aria-invalid', 'true'); else x.input.removeAttribute('aria-invalid'); });
        const due = all.filter(([t, v]) => v !== (t.track_no ?? null));
        return due.length && !all.some(([, v]) => v === undefined) && { numbers: Object.fromEntries(due.map(([t, v]) => [t.id, v])) };
      } };
      return r;
    },
  };

  function row(item) {
    const part = PARTS[item.kind](item);
    const who = item.artist_count > item.artists.length ? `${item.artists.join(', ')} i ${fmtNum(item.artist_count - item.artists.length)} innych` : item.artists.join(', ');
    const fix = h('button.btn.primary', { type: 'button', testid: 'albums-fix', dataset: { act: '1' }, 'aria-label': `Popraw album ${item.album}`, text: 'Popraw' });
    const no = h('button.btn.ghost', { type: 'button', testid: 'albums-skip', dataset: { act: '1' }, 'aria-label': `To nie pomyłka: ${item.album}`, text: 'To nie pomyłka' });
    const el = h('li', { testid: 'albums-row', dataset: { kind: item.kind } },
      h('div.albums-head', h('b', { text: item.album }), h('span.badge', { text: KINDS[item.kind] }), item.sure ? null : h('span.badge.warn', { testid: 'albums-doubt', text: 'Do sprawdzenia' }), h('span.muted', { text: `${who} · ${nTracks(item.total)}` })),
      h('p', { testid: 'albums-say', text: part.say }), part.el, part.more ? tracksOf(item) : null, h('div.set-actions', fix, no));
    const r = { item, el, value: part.value, sync: () => { fix.disabled = busy || !part.value(); } };
    part.sync = r.sync;
    fix.addEventListener('click', () => guard(() => save([r]), 'Nie udało się poprawić albumu'));
    no.addEventListener('click', () => guard(() => skip(r), 'Nie udało się odrzucić'));
    r.sync();
    return r;
  }

  // ---------- lista ----------
  function apply(r, add = true) {
    if (!r.enabled) { draw(r); return; }
    draw(r);
    const sum = Object.values(r.counts).reduce((n, c) => n + c.total, 0);
    tabs.forEach((t) => { t.n.textContent = fmtNum(t.k ? r.counts[t.k].total : sum); });
    const fresh = add ? r.items.filter((i) => !shown.some((s) => s.item.id === i.id)).map(row) : [];
    shown.push(...fresh);
    list.append(...fresh.map((s) => s.el));
    more.hidden = shown.length >= r.total || (add && !fresh.length);
    count.textContent = r.total ? `Do przejrzenia: ${fmtNum(r.total)}.` : 'Nic tu nie czeka.';
    skipped.hidden = !r.skipped;
    skippedText.textContent = `Uznane za „to nie pomyłka”: ${fmtNum(r.skipped)}`;
    last.hidden = !r.last;
    if (r.last) {
      const undo = h('button.btn', { type: 'button', testid: 'albums-undo', dataset: { act: '1' } }, icon('refresh'), 'Cofnij');
      undo.addEventListener('click', () => guard(() => revert(r.last.id), 'Nie udało się cofnąć'));
      last.replaceChildren(h('div.t-text', h('b', { text: 'Ostatnio poprawione' }), h('div.muted', { text: `${nTracks(r.last.tracks)} · ${fmtDate(r.last.at)}` })), undo);
    }
  }
  const query = (offset) => api.albumIssues({ ...(kind && { kind }), limit: PAGE, offset }, signal);
  async function reload() {
    const r = await query(0);
    if (signal.aborted) return;
    shown = [];
    list.replaceChildren();
    apply(r);
  }
  /** Po zmianie albumu inne jego kłopoty wyglądają inaczej, więc lista wczytuje się od nowa. Fokus idzie na to samo miejsce. */
  async function refresh(at) {
    await reload();
    if (signal.aborted) return;
    const next = shown[Math.min(at, shown.length - 1)];
    setTimeout(() => { (next ? next.el.querySelector('[data-testid="albums-skip"]') : count).focus({ preventScroll: true }); next?.el.scrollIntoView({ block: 'nearest' }); });
  }
  async function catalogueChanged(covers) {
    api.invalidate();
    await Promise.allSettled([session.refreshLibrary(), ...covers.slice(0, 40).map((id) => api.refreshCover(id))]);
    if (!signal.aborted) window.dispatchEvent(new Event('melodex:edits'));
  }
  const coversOf = (rows) => rows.filter((r) => r.item.kind === 'covers').flatMap((r) => r.item.tracks.map((t) => t.id));

  async function save(rows) {
    const at = shown.indexOf(rows[0]), r = await api.fixAlbums(rows.map((x) => ({ id: x.item.id, ...x.value() })));
    await catalogueChanged(coversOf(rows));
    if (signal.aborted) return;
    await refresh(at);
    if (r.changed) toast(`Poprawiono: ${nTracks(r.changed)}${r.stale ? `. Pominięto ${plural(r.stale, 'album', 'albumy', 'albumów')}, bo zmieniły się w międzyczasie` : ''}`, { type: 'ok' });
    else toast(r.stale ? 'Album zmienił się w międzyczasie, więc nic nie poprawiono' : 'Nic się nie zmieniło', { type: 'info' });
  }
  async function skip(r) {
    const at = shown.indexOf(r);
    await api.skipAlbum(r.item.id);
    if (!signal.aborted) await refresh(at);
  }
  async function revert(id) {
    const r = await api.undoAlbums(id);
    await catalogueChanged([]);
    if (signal.aborted) return;
    await reload();
    toast(`Przywrócono poprzednie opisy: ${nTracks(r.restored)}${r.skipped ? `. Pominięto ${fmtNum(r.skipped)}, bo ktoś poprawił je później` : ''}`, { type: 'ok' });
    setTimeout(() => count.focus());
  }

  // ---------- włącznik i porównywanie okładek ----------
  function draw(s) {
    const was = state?.compare;
    state = { ...state, ...s };
    on.checked = state.enabled;
    body.hidden = !state.enabled;
    clearTimeout(timer);
    const c = state.compare;
    if (!state.enabled || !c) return false;
    const words = c.running ? `Porównywanie okładek: ${fmtNum(c.done)} z ${fmtNum(c.total)}.`
      : c.waiting ? `Okładki do porównania: ${fmtNum(c.waiting)}. Melodex przeczyta je z plików w tle, a potem także z nowych utworów.`
        : `Wszystkie okładki albumów są porównane.${c.failed ? ` Nie udało się odczytać: ${fmtNum(c.failed)}.` : ''}`;
    if (text.textContent !== words) text.textContent = words;
    bar.hidden = !c.running;
    const pct = c.total ? Math.floor((c.done / c.total) * 100) : 0;
    fill.style.width = `${pct}%`;
    bar.setAttribute('aria-valuenow', String(pct));
    run.hidden = !c.running && !c.waiting && !c.failed;
    run.textContent = c.running ? 'Przerwij' : c.waiting ? 'Porównaj okładki' : 'Spróbuj ponownie';
    if (c.running && !signal.aborted) timer = setTimeout(poll, POLL_MS);
    return !!was?.running && !c.running;
  }
  async function poll() {
    try {
      const c = await api.albumCompare(signal);
      if (signal.aborted) return;
      if (busy) { timer = setTimeout(poll, POLL_MS); return; }
      // Lista wczytuje się sama tylko wtedy, gdy nikt z niej nie korzysta: inaczej zniknęłoby to, co ktoś właśnie wpisuje.
      if (draw({ compare: c }) && !list.contains(document.activeElement)) await guard(reload);
    } catch (e) { if (e.status === 401) failed(e); else if (!signal.aborted) timer = setTimeout(poll, POLL_MS * 4); }
  }
  on.addEventListener('change', () => guard(async () => {
    try { await api.switchAlbums(on.checked); } catch (e) { on.checked = !!state?.enabled; throw e; }
    if (signal.aborted) return;
    await reload();
    toast('Zapisano', { type: 'ok' });
    setTimeout(() => on.focus({ preventScroll: true }));
  }, 'Nie udało się zapisać'));
  run.addEventListener('click', () => guard(async () => {
    const c = await (state.compare.running ? api.stopAlbumCompare() : api.startAlbumCompare());
    if (signal.aborted) return;
    draw({ compare: c });
    if (!c.running) await reload(); // mała biblioteka: gotowe, zanim przyszła odpowiedź
    setTimeout(() => (run.hidden ? count : run).focus({ preventScroll: true }));
  }, 'Nie udało się porównać okładek'));
  every.addEventListener('click', () => guard(() => save(sure()), 'Nie udało się poprawić albumów'));
  more.addEventListener('click', () => guard(async () => { const r = await query(shown.length); if (!signal.aborted) apply(r); }));
  unskip.addEventListener('click', () => guard(async () => { await api.unskipAlbums(); if (signal.aborted) return; await reload(); setTimeout(() => count.focus()); }, 'Nie udało się przywrócić'));
  // Opis poprawiony w innej karcie (np. na liście braków) zmienia i albumy; własna zmiana odświeża listę sama.
  window.addEventListener('melodex:edits', () => { if (started && !busy && !list.contains(document.activeElement)) guard(reload); }, { signal });

  const el = h('section.card-panel', { testid: 'settings-albums' }, h('h2', { text: 'Porządek w albumach' }),
    h('p.muted', { text: 'Ten sam album zapisany na kilka sposobów, różne okładki w jednym albumie i złe numery utworów. Nic nie zmienia się bez Twojej zgody, a zmianę można cofnąć przez dobę.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Szukaj bałaganu w albumach' }), h('span.muted', { text: 'Widzisz to tylko Ty. Po wyłączeniu poprawki zostają.' }))), body);
  // Dopiero gdy ktoś dojdzie do tej karty: serwer porównuje wtedy wszystkie albumy.
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); started = true; guard(reload); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => { seen.disconnect(); clearTimeout(timer); });
  return el;
}
