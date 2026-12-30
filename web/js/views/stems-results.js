// Ustawienia → Kontener separacji → „Gotowe ścieżki”: co jest na dysku kontenera, usuwanie i rozdzielanie od nowa.
import { api } from '../api.js';
import { h, debounce, fmtAgo, fmtDate, fmtNum, fmtSize, fmtTime, nTracks, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { trackCover } from '../components/cover.js';
import { confirmDialog } from '../components/lists.js';
import { toast, toastError } from '../components/toast.js';
import { emptyState, spinner } from '../components/ui.js';

const PAGE = 25, BATCH_MAX = 200;
const nameOf = (x) => (x.artist ? `${x.title} – ${x.artist}` : x.title || 'Utwór usunięty z biblioteki');
const kindOf = (x) => (x.part ? 'fragment demo' : x.current ? null : x.track_id ? 'plik utworu zmienił się od rozdzielenia' : 'utworu nie ma już w bibliotece');

export function stemsResults(signal, onUnauthorized) {
  let state = null, offset = 0, seq = 0;
  const picked = new Map(); // klucz -> wpis
  const loading = h('div', spinner('Wczytywanie ścieżek…'));
  const summary = h('p.muted', { role: 'status', testid: 'results-summary' });
  const search = h('input.field', { type: 'search', id: 'results-search', testid: 'results-search', placeholder: 'Tytuł lub wykonawca', autocomplete: 'off', maxlength: 200 });
  const tools = h('div.q-tools', h('div', h('label.label', { for: 'results-search', text: 'Szukaj w gotowych ścieżkach' }), search));
  const all = h('input', { type: 'checkbox', testid: 'results-pick-page' });
  const allRow = h('label.check-line', all, h('span', { text: 'Zaznacz wszystkie na tej stronie' }));
  const list = h('ul.q-list', { testid: 'results-list' }), none = h('div');
  const sum = h('b', { role: 'status', testid: 'results-picked' });
  const error = h('p.field-error', { role: 'alert' });

  async function batch(action, items) {
    const r = await api.stemsResultsBatch({ action, keys: items.map((x) => x.key) });
    if (r.skipped && r.message) toast(r.message, { type: r.done ? 'info' : 'error', timeout: 8000 });
    if (r.done) toast(action === 'remove' ? `Usunięto ścieżki: ${fmtNum(r.done)}` : `Zlecono od nowa: ${nTracks(r.done)}`, { type: 'ok' });
    picked.clear();
    await load();
    title.focus({ preventScroll: true });
  }
  const askRemove = (items) => confirmDialog({ title: items.length === 1 ? 'Usunąć te ścieżki?' : `Usunąć ścieżki ${plural(items.length, 'utworu', 'utworów', 'utworów')}?`, label: 'Usuń',
    text: `${items.length === 1 ? `${nameOf(items[0])}. ` : ''}Wokal i podkład znikną ze strony utworu. Zawsze możesz rozdzielić go ponownie.`, run: () => batch('remove', items) });
  const askAgain = (items) => confirmDialog({ title: items.length === 1 ? 'Rozdzielić utwór od nowa?' : `Rozdzielić od nowa ${nTracks(items.length)}?`, label: 'Rozdziel od nowa', fields: [],
    text: 'Użyty będzie wybrany teraz model i obecne ustawienia. Dotychczasowe ścieżki zostaną zastąpione, gdy nowe będą gotowe.', run: () => batch('again', items) });
  const bulk = (testid, ico, text, run) => h('button.btn', { type: 'button', testid, on: { click: () => {
    if (picked.size > BATCH_MAX) { toast(`Naraz można zmienić najwyżej ${BATCH_MAX} utworów`, { type: 'error' }); return; }
    run([...picked.values()]);
  } } }, icon(ico), text);
  const bar = h('div.users-bulk', { role: 'group', 'aria-label': 'Zmiany zaznaczonych ścieżek', testid: 'results-bulk', hidden: true }, sum,
    h('button.btn.ghost', { type: 'button', text: 'Odznacz', testid: 'results-pick-clear', on: { click: () => { picked.clear(); draw(); search.focus({ preventScroll: true }); } } }),
    h('div.users-bulk-actions', bulk('results-bulk-again', 'refresh', 'Rozdziel od nowa', askAgain), bulk('results-bulk-remove', 'trash', 'Usuń', askRemove)));
  const turn = (by) => async () => { offset += by; await load(); summary.scrollIntoView({ block: 'start' }); };
  const prev = h('button.btn', { type: 'button', testid: 'results-prev', on: { click: turn(-PAGE) } }, icon('chevronLeft'), 'Poprzednia');
  const next = h('button.btn', { type: 'button', testid: 'results-next', on: { click: turn(PAGE) } }, 'Następna', icon('chevronRight'));
  const where = h('span');
  const pager = h('nav.users-pager', { 'aria-label': 'Strony gotowych ścieżek', hidden: true }, prev, where, next);
  const clear = h('button.btn', { type: 'button', testid: 'stems-clear', on: { click: () => confirmDialog({ title: 'Usunąć wszystkie gotowe ścieżki?', label: 'Usuń wszystkie',
    text: `Zwolni to ${fmtSize(state.size)}. Utwory trzeba będzie rozdzielić ponownie.`,
    run: async () => { const r = await api.stemsClearCache(); toast(`Usunięto ścieżki: ${fmtNum(r.removed)}`, { type: 'ok' }); picked.clear(); offset = 0; await load(); } }) } }, icon('trash'), 'Usuń wszystkie');
  const title = h('h2', { text: 'Gotowe ścieżki', tabindex: '-1' });
  const body = h('div', { hidden: true }, summary, tools, allRow, none, list, bar, pager, h('div.set-actions', clear));
  const el = h('section.card-panel', { testid: 'settings-stems-results' }, title, loading, error, body);

  const iconBtn = (testid, ico, label, x, run) => h('button.icon-btn', { type: 'button', testid, title: label, 'aria-label': `${label}: ${nameOf(x)}`, on: { click: run } }, icon(ico));
  function row(x) {
    const box = h('input', { type: 'checkbox', testid: 'results-pick', 'aria-label': `Zaznacz: ${nameOf(x)}`, checked: picked.has(x.key) });
    box.addEventListener('change', () => { if (box.checked) picked.set(x.key, x); else picked.delete(x.key); drawPicked(); });
    const facts = [kindOf(x), fmtTime(x.duration), fmtSize(x.size), x.model, x.model_id === 'scformer' ? null : x.level ? 'dwa podkłady' : 'jeden podkład', x.instruments && 'bez perkusji i basu'].filter(Boolean).join(' · ');
    return h('li.q-row.res-row', { testid: 'results-row', 'data-key': x.key }, h('label.u-pick', box), h('div.q-art', { 'aria-hidden': 'true' }, x.track_id ? trackCover({ ...x, id: x.track_id, has_cover: !!x.cover_url }, 64) : h('div.cover.ph', icon('note'))),
      h('div.q-main', x.track_id ? h('a.q-title', { href: `#/t/${x.track_id}`, text: nameOf(x), title: nameOf(x) }) : h('b.q-title', { text: nameOf(x) }), h('div.q-sub', { text: facts })),
      h('div.q-when', { title: `Rozdzielono: ${fmtDate(x.created, true)}`, text: fmtAgo(x.created) }),
      h('div.q-acts', x.current && !x.part ? iconBtn('results-again', 'refresh', 'Rozdziel od nowa', x, () => askAgain([x])) : null, iconBtn('results-remove', 'trash', 'Usuń ścieżki', x, () => askRemove([x]))));
  }
  const boxes = () => [...list.querySelectorAll('input')];
  function drawPicked() {
    const on = boxes().filter((b) => b.checked).length, n = boxes().length;
    all.checked = on > 0 && on === n;
    all.indeterminate = on > 0 && on < n;
    allRow.hidden = !n;
    bar.hidden = !picked.size;
    sum.textContent = `Zaznaczono: ${fmtNum(picked.size)}`;
  }
  all.addEventListener('change', () => { for (const x of state.items) if (all.checked) picked.set(x.key, x); else picked.delete(x.key); for (const b of boxes()) b.checked = all.checked; drawPicked(); });

  function draw() {
    const { total, matched, size, items } = state, filtered = !!search.value.trim();
    summary.textContent = total ? `${filtered ? `Pasuje ${fmtNum(matched)} z ${fmtNum(total)}` : nTracks(total)}, razem ${fmtSize(size)}. Od ostatnio używanych.` : 'Nie ma jeszcze gotowych ścieżek.';
    list.replaceChildren(...items.map(row));
    none.replaceChildren(...(total && !items.length ? [emptyState('search', 'Nic nie znaleziono', 'Żadna gotowa ścieżka nie pasuje do wyszukiwania.')] : []));
    tools.hidden = clear.hidden = !total;
    const pages = Math.ceil(matched / PAGE);
    pager.hidden = pages < 2;
    prev.disabled = !offset;
    next.disabled = offset + PAGE >= matched;
    where.textContent = `Strona ${fmtNum(offset / PAGE + 1)} z ${fmtNum(pages)}`;
    drawPicked();
  }
  async function load() {
    const mine = ++seq;
    try {
      const s = await api.stemsResults({ q: search.value.trim(), limit: PAGE, offset }, signal);
      if (signal.aborted || mine !== seq) return;
      loading.remove();
      error.textContent = '';
      el.hidden = s.state !== 'online'; // o braku kontenera mówi pierwsza karta
      if (el.hidden) return;
      if (offset && offset >= s.matched) { offset = Math.max(0, Math.ceil(s.matched / PAGE) - 1) * PAGE; await load(); return; }
      state = s;
      body.hidden = false;
      draw();
    } catch (e) {
      if (signal.aborted || mine !== seq) return;
      if (e.status === 401) { onUnauthorized(); return; }
      loading.remove();
      if (state) toastError(e, 'Nie udało się wczytać ścieżek'); else error.textContent = e.message;
    }
  }
  search.addEventListener('input', debounce(() => { offset = 0; picked.clear(); load(); }, 250));
  // Lista wczytuje się za każdym razem, gdy ktoś otwiera tę kategorię. Karta bywa ukryta, więc patrzymy na jej panel.
  let shown = false;
  const watch = new ResizeObserver(() => { const on = el.parentElement?.offsetParent !== null; if (on !== shown) { shown = on; if (on) load(); } });
  setTimeout(() => { if (el.parentElement && !signal.aborted) watch.observe(el.parentElement); });
  signal.addEventListener('abort', () => watch.disconnect());
  return el;
}
