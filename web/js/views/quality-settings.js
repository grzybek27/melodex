// Ustawienia → Biblioteka: powtórzone i podobne nagrania, ich scalanie, pliki uszkodzone, niski bitrate i fałszywa jakość. Plików nie zmienia.
import { api } from '../api.js';
import { h, fmtNum, fmtSize, fmtTime, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { copyText } from '../components/copy-field.js';
import { playButton, productHref } from '../components/product.js';
import { session } from '../session.js';
import { confirmDialog } from '../components/lists.js';
import { UNDO_MS } from '../components/list-tools.js';
import { compareCopies } from '../components/compare-copies.js';
import { checkBox } from './check-box.js';
import { SOUND_TABS, soundTabs } from './sound-settings.js';

const PAGE = 20;
const LOSSY = [128, 160, 192, 256, 320];
const PROBLEM = { unreadable: 'Nie odtwarza się', truncated: 'Ucięty', errors: 'Błędy w nagraniu', header: 'Nieczytelny nagłówek' };
const TABS = [['duplicates', 'Powtórzone'], SOUND_TABS[0], ['merged', 'Scalone'], ['damaged', 'Uszkodzone'], ['low', 'Niski bitrate'], SOUND_TABS[1]];
const nFiles = (n) => plural(n, 'plik', 'pliki', 'plików');

export function qualitySettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const body = h('div', spinner('Wczytywanie…'));
  const tabs = TABS.map(([id, name]) => h('button', { type: 'button', testid: `quality-${id}`, on: { click: () => open(id) } }, name, h('span.quality-n')));
  const info = h('p.muted', { role: 'status', testid: 'quality-info', tabindex: '-1' });
  const list = h('ul.quality-list', { testid: 'quality-list' });
  const every = h('button.btn', { type: 'button', testid: 'quality-merge-identical', hidden: true });
  const kept = h('button.btn.ghost', { type: 'button', testid: 'quality-kept', hidden: true });
  const groupOf = new WeakMap(); // wiersz -> grupa powtórzonych plików
  const more = h('button.btn', { type: 'button', testid: 'quality-more', text: 'Pokaż więcej', hidden: true });
  const save = h('button.btn.ghost', { type: 'button', testid: 'quality-csv' }, icon('download'), 'Pobierz listę (CSV)');
  const below = h('select.field', { id: 'quality-below', testid: 'quality-below' }, LOSSY.map((n) => h('option', { value: String(n), text: `Poniżej ${n} kb/s` })));
  below.value = '192';
  const threshold = h('div.set-field', h('label.label', { for: 'quality-below', text: 'Pokaż pliki stratne' }), below);
  let tab = 'duplicates', summary = null, shown = 0, groups = 0, turn = 0;

  // ---------- wiersze ----------
  function file({ track: t, path }, { name = true, badge = null, detail = null, action = null } = {}) {
    const label = `${t.artist} – ${t.title}`;
    const specs = [t.format.toUpperCase(), t.bitrate && `${fmtNum(t.bitrate)} kb/s`, fmtSize(t.size), t.duration != null && fmtTime(t.duration)].filter(Boolean).join(' · ');
    const copy = h('button.btn.sm', { type: 'button', testid: 'quality-copy', text: 'Kopiuj ścieżkę', 'aria-label': `Kopiuj ścieżkę: ${path}` });
    copy.addEventListener('click', async () => {
      if (await copyText(path)) toast('Skopiowano ścieżkę', { type: 'ok' }); else toast('Nie udało się skopiować. Zaznacz ścieżkę i skopiuj ją ręcznie.', { type: 'error' });
    });
    return h('div.quality-file', { testid: 'quality-file' }, playButton(t, { cls: 'icon-btn', testid: 'quality-play', label: `${label} (${specs})` }),
      h('div.quality-text', name ? h('a.quality-name', { href: productHref(t), text: label }) : null,
        h('div.quality-specs', badge, h('span', { text: specs })), detail ? h('div.quality-detail', { text: detail }) : null, h('code', { text: path })), h('div.quality-acts', action, copy));
  }
  const ROW = {
    duplicates(g) {
      const t = g.files[0].track, same = g.match === 'content', equal = !g.files.some((f) => f.best);
      const name = `keep-${++groups}`;
      const picks = g.files.map((f, i) => h('input', { type: 'radio', name, value: String(f.track.id), checked: i === 0, testid: 'quality-keep', 'aria-label': `Zostaje: ${f.path}` }));
      const join = h('button.btn.sm', { type: 'button', testid: 'quality-merge', text: 'Scal', 'aria-label': `Scal w jeden utwór: ${t.artist} – ${t.title}` });
      const li = h('li', { testid: 'quality-group' });
      join.addEventListener('click', () => {
        const keep = Number(picks.find((p) => p.checked).value), copies = g.files.map((f) => f.track.id).filter((id) => id !== keep);
        change(join, li, async () => {
          await api.mergeTracks(keep, copies);
          toast(`Scalono: ${t.artist} – ${t.title}`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: () => undo(copies) } });
        }, 'Nie udało się scalić');
      });
      const hear = h('button.btn.sm.primary', { type: 'button', testid: 'quality-compare', 'aria-haspopup': 'dialog', 'aria-label': `Porównaj pliki: ${t.artist} – ${t.title}`, on: { click: () => compare([...list.children].indexOf(li)) } }, icon('play'), 'Porównaj');
      groupOf.set(li, g);
      li.append(h('div.quality-head', h('a.quality-name', { href: productHref(t), text: `${t.artist} – ${t.title}` }),
        h('span.muted', { text: `${nFiles(g.files.length)}${same ? ' o identycznej zawartości' : equal ? ' tej samej jakości' : ''}` })),
      ...g.files.map((f, i) => file(f, { name: false, badge: f.best ? h('span.badge.new', { testid: 'quality-best', text: 'Najlepsza jakość' }) : null,
        action: h('label.quality-pick', picks[i], 'Zostaje') })), h('div.set-actions', hear, join));
      return li;
    },
    merged(g) {
      const li = h('li', { testid: 'quality-merged' });
      li.append(h('div.quality-head', h('a.quality-name', { href: productHref(g.track), text: `${g.track.artist} – ${g.track.title}` }), h('span.muted', { text: plural(g.copies.length, 'kopia', 'kopie', 'kopii') })),
        file({ track: g.track, path: g.path }, { name: false, badge: h('span.badge.new', { text: 'W sklepie' }) }),
        ...g.copies.map((c) => {
          const label = `${c.artist} – ${c.title}`, off = h('button.btn.sm', { type: 'button', testid: 'quality-split', text: 'Rozdziel', 'aria-label': `Rozdziel: ${label}, ${c.path}` });
          off.addEventListener('click', () => change(off, li, async () => { await api.splitTrack(c.id); toast(`Znowu osobny utwór: ${label}`, { type: 'ok' }); }, 'Nie udało się rozdzielić'));
          return h('div.quality-file', { testid: 'quality-file' }, h('span.quality-copy-mark', icon('copy')), h('div.quality-text',
            h('div.quality-specs', h('span', { text: [c.format.toUpperCase(), c.bitrate && `${fmtNum(c.bitrate)} kb/s`, fmtSize(c.size), c.duration != null && fmtTime(c.duration)].filter(Boolean).join(' · ') })),
            h('code', { text: c.path })), h('div.quality-acts', off));
        }));
      return li;
    },
    damaged: (i) => h('li', { testid: 'quality-row' }, file(i, { badge: h('span.badge.warn', { text: PROBLEM[i.problem] || i.problem }), detail: i.detail })),
    low: (i) => h('li', { testid: 'quality-row' }, file(i)),
  };

  // ---------- porównywanie ----------
  /** Okno z grupą numer `at` na liście; po decyzji albo „Pomiń” otwiera się następna. */
  async function compare(at) {
    if (at >= list.children.length && !more.hidden) { try { await load(true); } catch (e) { failed(e, 'Nie udało się wczytać plików'); return; } }
    const li = list.children[at], g = tab === 'duplicates' && li && groupOf.get(li);
    if (signal.aborted) return;
    if (!g) { info.focus(); if (at) toast('To już wszystkie powtórzone nagrania z listy', { type: 'ok' }); return; }
    const back = () => { if (!signal.aborted) (list.children[Math.min(at, list.children.length - 1)]?.querySelector('[data-testid="quality-compare"]') || info).focus(); };
    compareCopies(g, { writes: summary.writes, place: `Nagranie ${fmtNum(at + 1)} z ${fmtNum(summary.duplicates.groups)}`, closed: back,
      async after(decided) { if (decided) await redraw(); if (!signal.aborted) compare(decided ? at : at + 1); },
      undone: () => { if (!signal.aborted) redraw(); } });
  }
  kept.addEventListener('click', async () => {
    kept.disabled = true;
    try { await api.showKept(); await redraw(); if (!signal.aborted) info.focus(); } catch (e) { failed(e, 'Nie udało się przywrócić'); } finally { kept.disabled = false; }
  });

  // ---------- scalanie ----------
  /** Zmienia i wczytuje listę od nowa; fokus trafia do sąsiedniego wiersza. */
  async function change(b, li, run, msg, refresh = redraw) {
    b.disabled = true;
    const place = li ? [...list.children].indexOf(li) : 0;
    try { await run(); } catch (e) { b.disabled = false; failed(e, msg); return; }
    await refresh();
    if (!signal.aborted) (list.children[Math.min(place, list.children.length - 1)]?.querySelector('[data-testid="quality-merge"], [data-testid="quality-split"], [data-testid="sound-dismiss"]') || info).focus();
  }
  async function redraw() {
    api.invalidate(); // liczby utworów i wykonawców na innych stronach
    window.dispatchEvent(new Event('melodex:catalogue'));
    session.refreshLibrary().catch(() => {}); // ulubione i oceny mogły przejść na inny utwór
    try {
      const [fresh] = await Promise.all([api.qualitySummary(below.value, signal), sound.load()]);
      summary = { ...fresh, check: summary.check };
      if (!signal.aborted) await load(false, Math.max(shown, PAGE));
    } catch (e) { failed(e, 'Nie udało się odświeżyć listy'); }
  }
  async function undo(copies) {
    try { for (const id of copies) await api.splitTrack(id); } catch (e) { failed(e, 'Nie udało się cofnąć'); return; }
    toast('Cofnięto scalenie', { type: 'ok' });
    if (!signal.aborted) await redraw();
  }
  every.addEventListener('click', () => confirmDialog({
    title: 'Scalić identyczne pliki?', label: 'Scal wszystkie', fields: [],
    text: `${plural(summary.duplicates.identical, 'nagranie ma', 'nagrania mają', 'nagrań ma')} kopie o identycznej zawartości. W sklepie zostanie po jednym utworze. Pliki się nie zmienią, a każdą kopię rozdzielisz w zakładce „Scalone”.`,
    async run() {
      const { merged } = await api.mergeIdentical();
      toast(merged ? `Scalono ${plural(merged, 'kopię', 'kopie', 'kopii')}` : 'Nie było już czego scalać', { type: 'ok' });
      await redraw();
    },
  }));

  // ---------- listy ----------
  function describe(total) {
    const d = summary.duplicates, c = summary.check;
    if (sound.owns(tab)) return sound.describe(tab, total);
    if (tab === 'duplicates') {
      return total ? `${plural(d.groups, 'powtórzone nagranie', 'powtórzone nagrania', 'powtórzonych nagrań')}, razem ${nFiles(d.files)}. Dodatkowe kopie zajmują ${fmtSize(d.bytes)}. Remiksy, wersje na żywo i nagrania o innej długości się nie liczą.`
        : 'Nie ma powtórzonych nagrań.';
    }
    if (tab === 'merged') return total ? `${plural(total, 'utwór', 'utwory', 'utworów')} ze scalonymi kopiami. Kopii nikt w sklepie nie widzi, a ich pliki zostają na dysku.` : 'Nie ma jeszcze scalonych utworów. Zrobisz to w zakładce „Powtórzone”.';
    if (tab === 'low') return total ? `${nFiles(total)}. Przy zmiennym bitrate (VBR) liczy się średnia, więc taki plik może brzmieć lepiej, niż wskazuje liczba.` : 'Nie ma plików poniżej tego progu.';
    if (total) return `${nFiles(total)} do sprawdzenia lub wymiany.`;
    return c.checked < c.tracks ? 'Na razie nic nie znaleziono, ale nie wszystkie pliki są sprawdzone.' : 'Nie ma uszkodzonych plików.';
  }
  function drawTabs() {
    const n = { duplicates: summary.duplicates.groups, similar: sound.count('similar'), fake: sound.count('fake'), merged: summary.merged, damaged: summary.check.damaged, low: summary.low };
    TABS.forEach(([id], i) => { tabs[i].setAttribute('aria-pressed', String(id === tab)); tabs[i].lastElementChild.textContent = n[id] == null ? '' : ` ${fmtNum(n[id])}`; });
  }
  async function load(append = false, limit = PAGE) {
    const my = ++turn, p = { limit: Math.min(limit, 100), offset: append ? shown : 0, ...(tab === 'low' ? { below: below.value } : {}) };
    const r = await (tab === 'merged' ? api.merges(p, signal) : sound.owns(tab) ? sound.list(tab, p) : api.quality(tab, p, signal));
    if (my !== turn || signal.aborted) return;
    if (tab === 'low') summary.low = r.total;
    if (tab === 'merged') summary.merged = r.total;
    if (sound.owns(tab)) sound.setCount(tab, r.total);
    if (!append) list.replaceChildren();
    list.append(...r.items.map(ROW[tab]));
    shown = p.offset + r.items.length;
    more.hidden = !r.items.length || shown >= r.total;
    save.hidden = !r.total || tab === 'merged';
    every.hidden = tab !== 'duplicates' || !summary.duplicates.identical;
    kept.hidden = tab !== 'duplicates' || !summary.duplicates.kept;
    kept.textContent = `Pokaż znowu te, w których wszystko zostało (${fmtNum(summary.duplicates.kept || 0)})`;
    every.textContent = `Scal wszystkie identyczne (${fmtNum(summary.duplicates.identical)})`;
    sound.show(tab);
    info.textContent = describe(r.total);
    drawTabs();
  }
  async function open(id) {
    tab = id;
    drawTabs();
    threshold.hidden = id !== 'low';
    check.el.hidden = id !== 'damaged';
    sound.show(id);
    more.hidden = save.hidden = every.hidden = kept.hidden = true;
    info.textContent = 'Wczytywanie…';
    list.replaceChildren();
    try { await load(); } catch (e) { if (!signal.aborted && tab === id) info.textContent = 'Nie udało się wczytać listy.'; failed(e, 'Nie udało się wczytać listy'); }
  }
  below.addEventListener('change', () => open('low'));
  more.addEventListener('click', async () => { more.disabled = true; try { await load(true); } catch (e) { failed(e, 'Nie udało się wczytać plików'); } finally { more.disabled = false; } });
  save.addEventListener('click', async () => {
    save.disabled = true;
    try { await (sound.owns(tab) ? api.soundCsv(tab) : api.qualityCsv(tab, below.value)); } catch (e) { failed(e, 'Nie udało się pobrać listy'); } finally { save.disabled = false; }
  });

  // ---------- sprawdzanie uszkodzeń i porównywanie dźwięku ----------
  const check = checkBox({
    id: 'quality', signal, failed, onUnauthorized, calls: { get: api.qualityCheck, start: api.qualityStart, stop: api.qualityStop },
    words: {
      note: 'Sprawdzanie odczytuje każdy plik w całości, po jednym i w tle. Przy dużej bibliotece trwa to nawet kilka godzin. Możesz zamknąć stronę.',
      bar: 'Postęp sprawdzania plików', start: 'Sprawdź pliki', again: 'Sprawdź wszystko od nowa', last: 'Ostatnie sprawdzanie',
    },
    async onChange(was, c) {
      summary.check = c;
      drawTabs();
      // Lista odświeża się sama, dopóki ktoś nie rozwinął jej dalej.
      if (tab === 'damaged' && (was.damaged !== c.damaged || (was.running && !c.running)) && shown <= PAGE) await load();
    },
  });
  const reload = () => load(false, Math.max(shown, PAGE));
  let refreshed = 0;
  const sound = soundTabs({
    signal, failed, onUnauthorized, file, change, undoMerge: undo, writes: () => summary.writes, reload: async () => { await sound.load(); await reload(); }, refresh: async () => { await sound.load(); drawTabs(); },
    // W trakcie przebiegu lista rośnie, ale nie pod ręką kogoś, kto właśnie z niej korzysta.
    async changed() {
      if (!sound.owns(tab) || shown > PAGE || (shown && (Date.now() - refreshed < 15000 || list.contains(document.activeElement)))) return;
      refreshed = Date.now();
      await load();
    },
  });
  Object.assign(ROW, sound.ROW);

  // ---------- start ----------
  async function init() {
    try {
      [summary] = await Promise.all([api.qualitySummary(below.value, signal), sound.load()]);
      if (signal.aborted) return;
      body.replaceChildren(h('div.segmented.quality-tabs', { role: 'group', 'aria-label': 'Co pokazać' }, tabs), threshold, check.el, sound.el, info, h('div.set-actions', every, kept, sound.back), list, h('div.set-actions', more, save));
      check.draw(summary.check);
      await open(tab);
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }
  const el = h('section.card-panel', { testid: 'settings-quality' }, h('h2', { text: 'Duplikaty i jakość' }),
    h('p.muted', { text: 'To samo nagranie w kilku plikach możesz scalić w jeden utwór. Przejmie on ulubione, miejsca na listach, oceny i statystyki kopii. Scalenie zawsze da się cofnąć i nie rusza plików. Przycisk „Porównaj” pozwala posłuchać każdego pliku i zdecydować, który zostaje, a który trafia do kosza.' }), body);
  // Porównanie całej biblioteki dopiero, gdy ktoś dojdzie do tej karty, a nie przy każdym wejściu w Ustawienia.
  const seen = new IntersectionObserver((entries) => { if (entries.some((x) => x.isIntersecting)) { seen.disconnect(); init(); } }, { rootMargin: '200px' });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect());
  // Zapis w plikach włączony albo wyłączony w karcie wyżej: od niego zależy „Do kosza” w porównywaniu.
  window.addEventListener('melodex:files', async () => { if (summary) try { summary.writes = (await api.qualitySummary(below.value, signal)).writes; } catch { /* zostaje poprzedni stan */ } }, { signal });
  return el;
}
