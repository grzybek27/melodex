// Ustawienia → Biblioteka: podejrzane opisy z gotową poprawką. Nic nie zmienia się bez zgody administratora.
import { api } from '../api.js';
import { h, fmtDate, fmtNum, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { productHref } from '../components/product.js';
import { session } from '../session.js';

const PAGE = 50, MAX = 500; // tyle propozycji naraz przyjmuje serwer
const KINDS = { unknown: 'Bez wykonawcy', swapped: 'Zamienione', leftover: 'Dopiski' };
const name = (d) => `${d.artist} – ${d.title}`;

export function tidySettings(signal, onUnauthorized) {
  let kind = null, shown = [], busy = false; // shown: [{ item, box, el }]
  const choice = new Map(); // zaznaczenia zmienione ręcznie, żeby nie przepadły po odświeżeniu listy
  const count = h('p.muted', { testid: 'tidy-count', role: 'status', tabindex: '-1', text: 'Wczytywanie…' });
  const last = h('div.edit-last', { testid: 'tidy-last', hidden: true });
  const tabs = [null, ...Object.keys(KINDS)].map((k) => {
    const n = h('span.quality-n'), el = h('button', { type: 'button', testid: `tidy-kind-${k || 'all'}`, 'aria-pressed': String(k === kind) }, KINDS[k] || 'Wszystkie', ' ', n);
    el.addEventListener('click', () => { kind = k; tabs.forEach((t) => t.el.setAttribute('aria-pressed', String(t.k === k))); guard(reload); });
    return { k, el, n };
  });
  const all = h('input', { type: 'checkbox', testid: 'tidy-all' });
  const approve = h('button.btn.primary', { type: 'button', testid: 'tidy-approve' }, icon('check'), h('span'));
  const leave = h('button.btn', { type: 'button', testid: 'tidy-leave', text: 'Odrzuć zaznaczone' });
  const bar = h('div.tidy-bar', { hidden: true }, h('label.check-line', all, h('span', { text: 'Zaznacz pokazane' })), approve, leave);
  const list = h('ul.edit-list.tidy-list', { testid: 'tidy-list', 'aria-label': 'Propozycje poprawek' });
  const more = h('button.btn', { type: 'button', testid: 'tidy-more', text: 'Pokaż więcej', hidden: true });
  const skippedText = h('span.muted'), unskip = h('button.btn.ghost', { type: 'button', testid: 'tidy-unskip', text: 'Pokaż je znowu' });
  const skipped = h('div.tidy-skipped', { testid: 'tidy-skipped', hidden: true }, skippedText, unskip);

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const picked = () => shown.filter((r) => r.box.checked);

  function draw() {
    const n = picked().length, now = Math.min(n, MAX);
    all.checked = !!n && n === shown.length;
    all.indeterminate = !!n && n < shown.length;
    approve.lastChild.textContent = `Popraw zaznaczone (${fmtNum(now)}${now < n ? ` z ${fmtNum(n)}` : ''})`;
    approve.disabled = leave.disabled = busy || !n;
    list.querySelectorAll('button').forEach((b) => { b.disabled = busy; });
    more.disabled = unskip.disabled = busy;
  }

  /** Jedna zmiana naraz: drugie kliknięcie w trakcie nic nie robi. */
  async function guard(work, msg = 'Nie udało się wczytać propozycji') {
    if (busy) return;
    busy = true; draw();
    try { await work(); } catch (e) { failed(e, msg); } finally { busy = false; if (!signal.aborted) draw(); }
  }

  function row(item) {
    const box = h('input', { type: 'checkbox', testid: 'tidy-box', 'aria-label': `Zaznacz: ${name(item.new)}` });
    box.checked = choice.get(item.id) ?? item.sure;
    box.addEventListener('change', () => { choice.set(item.id, box.checked); draw(); });
    const line = (label, d, testid) => h('div.tidy-line', { testid }, h('span.muted', { text: label }), h('span', h('b', { text: d.artist }), ` – ${d.title}`));
    const fix = h('button.btn', { type: 'button', testid: 'tidy-fix', 'aria-label': `Popraw: ${name(item.new)}`, text: 'Popraw' });
    const no = h('button.btn.ghost', { type: 'button', testid: 'tidy-skip', 'aria-label': `Odrzuć propozycję: ${name(item.new)}`, text: 'Odrzuć' });
    const el = h('li', { testid: 'tidy-row' }, h('label.tidy-pick', box),
      h('div.t-text', line('Teraz', item.old, 'tidy-old'), line('Będzie', item.new, 'tidy-new'),
        h('div.tidy-note', item.sure ? null : h('span.badge.warn', { testid: 'tidy-doubt', text: 'Do sprawdzenia' }), h('a', { href: productHref(item), text: 'Otwórz utwór', 'aria-label': `Otwórz utwór: ${name(item.old)}` }))),
      h('div.tidy-buttons', fix, no));
    const r = { item, box, el };
    fix.addEventListener('click', () => guard(() => save([r]), 'Nie udało się poprawić opisu'));
    no.addEventListener('click', () => guard(() => skip([r]), 'Nie udało się odrzucić propozycji'));
    return r;
  }

  function apply(r, add = true) {
    const total = r.total;
    const sum = Object.values(r.counts).reduce((n, c) => n + c.total, 0);
    tabs.forEach((t) => { t.n.textContent = fmtNum(t.k ? r.counts[t.k].total : sum); });
    const fresh = !add ? [] : r.items.filter((i) => !shown.some((s) => s.item.id === i.id)).map(row);
    shown.push(...fresh);
    list.append(...fresh.map((s) => s.el));
    bar.hidden = !shown.length;
    more.hidden = shown.length >= total || (add && !fresh.length);
    count.textContent = total ? `Do przejrzenia: ${nTracks(total)}. Od razu zaznaczone są tylko te, których Melodex jest pewien.` : 'Nie ma podejrzanych opisów.';
    skipped.hidden = !r.skipped;
    skippedText.textContent = `Odrzucone propozycje: ${fmtNum(r.skipped)}`;
    last.hidden = !r.last;
    if (r.last) {
      const undo = h('button.btn', { type: 'button', testid: 'tidy-undo' }, icon('refresh'), 'Cofnij');
      undo.addEventListener('click', () => guard(() => revert(r.last.id), 'Nie udało się cofnąć'));
      last.replaceChildren(h('div.t-text', h('b', { text: 'Ostatnio poprawione' }), h('div.muted', { text: `${nTracks(r.last.tracks)} · ${fmtDate(r.last.at)}` })), undo);
    }
  }
  const query = (offset) => api.tidy({ ...(kind && { kind }), limit: PAGE, offset }, signal);

  async function reload() {
    const r = await query(0);
    if (signal.aborted) return;
    shown = [];
    list.replaceChildren();
    apply(r);
  }
  /** Po zmianie opisu inne widoki mają stare nazwy. */
  async function catalogueChanged() {
    api.invalidate();
    await session.refreshLibrary().catch(() => {});
    if (!signal.aborted) window.dispatchEvent(new Event('melodex:edits'));
  }

  /** Usuwa załatwione wiersze i dobiera następne. Fokus idzie na sąsiedni wiersz, bo kliknięty przycisk właśnie znika. */
  async function drop(rows) {
    const at = shown.indexOf(rows[0]);
    shown = shown.filter((s) => !rows.includes(s));
    rows.forEach((s) => s.el.remove());
    apply(await query(shown.length), shown.length < PAGE);
    if (signal.aborted) return;
    const next = rows.length === 1 && shown[Math.min(at, shown.length - 1)];
    setTimeout(() => (next ? next.el.querySelector('[data-testid="tidy-fix"]') : count).focus({ preventScroll: !!next }));
  }
  /** Drugi zapis tej samej pary „tytuł | wykonawca”: po poprawieniu pierwszego jest już dobry. */
  const settled = (rows) => {
    const done = new Set(rows.map((r) => name(r.item.new).toLowerCase()));
    return shown.filter((s) => s.item.kind === 'swapped' && !rows.includes(s) && done.has(name(s.item.old).toLowerCase()));
  };
  const body = (rows) => ({ items: rows.map(({ item }) => ({ id: item.id, old: item.old, new: item.new })) });

  async function save(rows) {
    const r = await api.approveTidy(body(rows));
    await catalogueChanged();
    if (signal.aborted) return;
    await drop([...rows, ...settled(rows)]);
    if (r.changed) toast(`Poprawiono opis: ${nTracks(r.changed)}${r.stale ? `. Pominięto ${fmtNum(r.stale)}, bo ich opis zmienił się w międzyczasie` : ''}`, { type: 'ok' });
    else toast('Opis zmienił się w międzyczasie, więc nic nie poprawiono', { type: 'info' });
  }
  async function skip(rows) {
    await api.skipTidy(body(rows));
    if (signal.aborted) return;
    await drop(rows);
    toast(`Odrzucono propozycje: ${fmtNum(rows.length)}`, { type: 'ok' });
  }
  async function revert(id) {
    const r = await api.undoTidy(id);
    await catalogueChanged();
    if (signal.aborted) return;
    await reload();
    toast(`Przywrócono poprzednie opisy: ${nTracks(r.restored)}${r.skipped ? `. Pominięto ${fmtNum(r.skipped)}, bo ktoś poprawił je później` : ''}`, { type: 'ok' });
    setTimeout(() => count.focus());
  }

  all.addEventListener('change', () => { shown.forEach((s) => { s.box.checked = all.checked; choice.set(s.item.id, all.checked); }); draw(); });
  approve.addEventListener('click', () => guard(() => save(picked().slice(0, MAX)), 'Nie udało się poprawić opisów'));
  leave.addEventListener('click', () => guard(() => skip(picked().slice(0, MAX)), 'Nie udało się odrzucić propozycji'));
  more.addEventListener('click', () => guard(async () => { const r = await query(shown.length); if (!signal.aborted) apply(r); }));
  unskip.addEventListener('click', () => guard(async () => { await api.unskipTidy(); if (signal.aborted) return; await reload(); setTimeout(() => count.focus()); }, 'Nie udało się przywrócić propozycji'));

  const el = h('section.card-panel', { testid: 'settings-tidy' }, h('h2', { text: 'Porządki w opisach' }),
    h('p.muted', { text: 'Melodex szuka opisów, które wyglądają na pomylone, i proponuje poprawkę. Nic nie zmienia się bez Twojej zgody, pliki na dysku zostają takie same, a zmianę można cofnąć przez dobę.' }),
    h('div.segmented.quality-tabs', { role: 'group', 'aria-label': 'Które propozycje pokazać' }, tabs.map((t) => t.el)), last, count, bar, list, h('div.set-actions', more), skipped);
  // Dopiero gdy ktoś dojdzie do tej karty: serwer porównuje wtedy całą bibliotekę.
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); guard(reload); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect());
  return el;
}
