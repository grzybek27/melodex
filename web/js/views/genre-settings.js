// Ustawienia → Biblioteka: podpowiedzi gatunku dla utworów, które go nie mają (docs/API.md, /api/settings/genres). Gatunek wybiera administrator.
import { api } from '../api.js';
import { h, fmtDate, fmtNum, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { playButton, productHref } from '../components/product.js';
import { session } from '../session.js';

const PAGE = 50, FAST_MS = 2_000, SLOW_MS = 15_000;
const mb = (bytes) => fmtNum(Math.round(bytes / 1e6));

export function genreSettings(signal, onUnauthorized) {
  let shown = [], busy = false, timer = 0, state = null; // shown: [{ item, el }]
  const on = h('input', { type: 'checkbox', testid: 'genres-on', disabled: true });
  const text = h('p', { testid: 'genres-state', role: 'status' });
  const fill = h('i'), bar = h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp', hidden: true }, fill);
  const run = h('button.btn', { type: 'button', testid: 'genres-run' });
  const work = h('div.genre-work', { hidden: true }, text, bar, run);
  const last = h('div.edit-last', { testid: 'genres-last', hidden: true });
  const count = h('p.muted', { testid: 'genres-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list.genre-list', { testid: 'genres-list', 'aria-label': 'Utwory bez gatunku' });
  const more = h('button.btn', { type: 'button', testid: 'genres-more', text: 'Pokaż więcej', hidden: true });
  const skippedText = h('span.muted'), unskip = h('button.btn.ghost', { type: 'button', testid: 'genres-unskip', text: 'Pokaż je znowu' });
  const skipped = h('div.tidy-skipped', { testid: 'genres-skipped', hidden: true }, skippedText, unskip);

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const lock = () => [on, run, more, unskip, ...list.querySelectorAll('[data-act]'), ...last.querySelectorAll('button')].forEach((b) => { b.disabled = busy; });

  /** Jedna zmiana naraz: drugie kliknięcie w trakcie nic nie robi. */
  async function guard(todo, msg = 'Nie udało się wczytać podpowiedzi') {
    if (busy) return;
    busy = true; lock();
    try { await todo(); } catch (e) { failed(e, msg); } finally { busy = false; if (!signal.aborted) lock(); }
  }

  // ---------- pobieranie modelu i liczenie ----------
  function describe(s) {
    const { ready, loaded, bytes, error } = s.model, hours = `${s.from}:00–${s.until}:00`;
    if (error) return { text: `${error}.`, run: 'Spróbuj ponownie' };
    if (!ready) return { text: loaded == null ? 'Za chwilę zacznie się pobieranie modelu.' : `Pobieranie modelu: ${mb(loaded)} z ${mb(bytes)} MB.`, pct: Math.floor(((loaded || 0) / bytes) * 100) };
    const bad = s.failed ? ` Nie udało się sprawdzić: ${fmtNum(s.failed)}.` : '';
    if (!s.waiting) return { text: `Wszystkie utwory bez gatunku są sprawdzone.${bad}`, run: s.failed ? 'Spróbuj ponownie' : null };
    const left = `Do sprawdzenia: ${nTracks(s.waiting)}.${bad}`;
    if (s.now) return { text: `${left} Liczy się teraz, po jednym utworze, gdy serwer nie robi nic ważniejszego.`, stop: 'Poczekaj do nocy' };
    return { text: `${left} ${s.night ? 'Liczy się teraz' : 'Liczy się w nocy'}, w godzinach ${hours}.`, run: s.night ? null : 'Policz teraz' };
  }

  function draw(s) {
    const fresh = state && s.enabled && (s.waiting < state.waiting);
    state = s;
    on.checked = s.enabled;
    work.hidden = !s.enabled;
    const d = describe(s);
    if (text.textContent !== d.text) text.textContent = d.text; // bez powtarzania czytnikowi ekranu
    bar.hidden = d.pct == null;
    fill.style.width = `${d.pct || 0}%`;
    bar.setAttribute('aria-valuenow', String(d.pct || 0));
    run.hidden = !d.run && !d.stop;
    run.textContent = d.run || d.stop || '';
    skipped.hidden = !s.skipped;
    skippedText.textContent = `Pominięte utwory: ${fmtNum(s.skipped)}`;
    clearTimeout(timer);
    if (s.enabled && !signal.aborted) timer = setTimeout(poll, s.model.ready || s.model.error ? SLOW_MS : FAST_MS);
    return fresh;
  }
  async function poll() {
    try {
      const s = await api.genreState(signal);
      if (signal.aborted || busy) { if (!signal.aborted) timer = setTimeout(poll, FAST_MS); return; }
      if (draw(s) && shown.length < PAGE) await guard(fillUp);
    } catch (e) {
      if (e.status === 401) failed(e); else if (!signal.aborted) timer = setTimeout(poll, SLOW_MS);
    }
  }
  signal.addEventListener('abort', () => clearTimeout(timer));

  // ---------- lista ----------
  function row(item) {
    const name = `${item.artist} – ${item.title}`;
    const pick = item.genres.map((g) => {
      const b = h('button.btn', { type: 'button', testid: 'genres-pick', dataset: { act: '1' }, 'aria-label': `Ustaw gatunek ${g}: ${name}`, text: g });
      b.addEventListener('click', () => guard(() => save(r, g), 'Nie udało się zapisać gatunku'));
      return b;
    });
    const no = h('button.btn.ghost', { type: 'button', testid: 'genres-skip', dataset: { act: '1' }, 'aria-label': `Pomiń: ${name}`, text: 'Pomiń' });
    no.addEventListener('click', () => guard(() => skip(r), 'Nie udało się pominąć utworu'));
    const el = h('li', { testid: 'genres-row' }, playButton(item, { testid: 'genres-play' }),
      h('div.t-text', h('a', { href: productHref(item), 'aria-label': `Otwórz utwór: ${name}` }, h('b', { text: item.title })), h('div.muted', { text: item.artist })),
      h('div.genre-buttons', { role: 'group', 'aria-label': `Gatunek: ${name}` }, pick, no));
    const r = { item, el };
    return r;
  }

  function apply(r, add = true) {
    draw(r);
    const fresh = add ? r.items.filter((i) => !shown.some((s) => s.item.id === i.id)).map(row) : [];
    shown.push(...fresh);
    list.append(...fresh.map((s) => s.el));
    more.hidden = shown.length >= r.total || (add && !fresh.length);
    count.textContent = r.total ? `Do wyboru: ${nTracks(r.total)}. Kliknij gatunek, który pasuje. Inny wpiszesz na stronie utworu.`
      : r.without > r.skipped ? 'Podpowiedzi pojawią się tutaj, gdy Melodex posłucha utworów.' : 'Nie ma utworów bez gatunku.';
    count.hidden = !r.enabled && !r.total;
    last.hidden = !r.last;
    if (r.last) {
      const undo = h('button.btn', { type: 'button', testid: 'genres-undo' }, icon('refresh'), 'Cofnij');
      undo.addEventListener('click', () => guard(() => revert(r.last.id), 'Nie udało się cofnąć'));
      last.replaceChildren(h('div.t-text', h('b', { text: 'Ostatnio wybrany gatunek' }), h('div.muted', { text: `${r.last.title || nTracks(r.last.tracks)} · ${fmtDate(r.last.at)}` })), undo);
    }
  }
  const query = (offset) => api.genreProposals({ limit: PAGE, offset }, signal);
  const fillUp = async () => { const r = await query(shown.length); if (!signal.aborted) apply(r); };

  async function reload() {
    const r = await query(0);
    if (signal.aborted) return;
    shown = [];
    list.replaceChildren();
    apply(r);
  }
  async function catalogueChanged() {
    api.invalidate();
    await session.refreshLibrary().catch(() => {});
    if (!signal.aborted) window.dispatchEvent(new Event('melodex:edits'));
  }
  /** Usuwa załatwiony wiersz i dobiera następny. Fokus idzie na sąsiedni, bo kliknięty przycisk właśnie znika. */
  async function drop(r) {
    const at = shown.indexOf(r);
    shown = shown.filter((s) => s !== r);
    r.el.remove();
    apply(await query(shown.length), shown.length < PAGE);
    if (signal.aborted) return;
    const next = shown[Math.min(at, shown.length - 1)];
    setTimeout(() => (next ? next.el.querySelector('[data-testid="genres-pick"]') : count).focus({ preventScroll: !!next }));
  }
  async function save(r, genre) {
    const done = await api.approveGenres({ items: [{ id: r.item.id, genre }] });
    await catalogueChanged();
    if (signal.aborted) return;
    await drop(r);
    if (done.changed) toast(`${r.item.title}: ${genre}`, { type: 'ok' });
    else toast('Ten utwór ma już gatunek albo zniknął, więc nic nie zmieniono', { type: 'info' });
  }
  async function skip(r) {
    await api.skipGenres([r.item.id]);
    if (!signal.aborted) await drop(r);
  }
  async function revert(id) {
    const r = await api.undoGenres(id);
    await catalogueChanged();
    if (signal.aborted) return;
    await reload();
    toast(r.restored ? `Cofnięto gatunek: ${nTracks(r.restored)}` : 'Gatunek zmieniono później na stronie utworu, więc został', { type: r.restored ? 'ok' : 'info' });
    setTimeout(() => count.focus());
  }

  on.addEventListener('change', () => guard(async () => {
    try { draw(await api.switchGenres(on.checked)); } catch (e) { on.checked = !!state?.enabled; throw e; }
    if (signal.aborted) return;
    await reload();
    toast('Zapisano', { type: 'ok' });
    setTimeout(() => on.focus({ preventScroll: true }));
  }, 'Nie udało się zapisać'));
  run.addEventListener('click', () => guard(async () => {
    const s = await (describe(state).stop ? api.waitGenres() : api.runGenres());
    if (signal.aborted) return;
    draw(s);
    setTimeout(() => (run.hidden ? on : run).focus({ preventScroll: true }));
  }, 'Nie udało się zmienić pory liczenia'));
  more.addEventListener('click', () => guard(fillUp));
  unskip.addEventListener('click', () => guard(async () => { await api.unskipGenres(); if (signal.aborted) return; await reload(); setTimeout(() => count.focus()); }, 'Nie udało się przywrócić utworów'));

  const el = h('section.card-panel', { testid: 'settings-genres' }, h('h2', { text: 'Podpowiedzi gatunku' }),
    h('p.muted', { text: 'Melodex słucha utworów, które nie mają gatunku, i podpowiada dwa do wyboru. Nic nie ustawia się samo: Ty klikasz, pliki na dysku zostają takie same, a wybór można cofnąć przez dobę.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Podpowiadaj gatunek' }), h('span.muted', { text: 'Po włączeniu serwer raz pobierze model (258 MB). Potem liczy w nocy, sam, i nie wysyła utworów do internetu.' }))),
    work, last, count, list, h('div.set-actions', more), skipped,
    h('p.note', icon('info'), h('span', { text: 'W próbie dobry gatunek był jedną z dwóch podpowiedzi w 88% utworów. Melodex uczy się z tego, co wybierzesz. Najczęściej myli pokrewne gatunki taneczne. Model: CLAP2, LAION.' })));
  // Dopiero gdy ktoś dojdzie do tej karty.
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); guard(reload); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect());
  return el;
}
