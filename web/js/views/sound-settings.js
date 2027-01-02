// Zakładki „Podobne nagrania” i „Fałszywa jakość” w karcie „Duplikaty i jakość” (docs/API.md, /api/settings/sound). Do kosza trafia tylko plik wybrany w oknie „Porównaj”.
import { api } from '../api.js';
import { h, fmtNum, fmtTime, plural } from '../util.js';
import { toast } from '../components/toast.js';
import { UNDO_MS } from '../components/list-tools.js';
import { icon } from '../components/icons.js';
import { compareCopies } from '../components/compare-copies.js';
import { checkBox } from './check-box.js';

export const SOUND_TABS = [['similar', 'Podobne nagrania'], ['fake', 'Fałszywa jakość']];
const MATCH = { same: ['Prawdopodobnie to samo', 'new'], version: ['Może być inna wersja', 'warn'], part: ['Wspólny fragment', 'warn'] };
const WHY = {
  same: '', version: 'W opisie albo nazwie pliku jest inna wersja lub inny gość, więc posłuchaj obu.',
  part: 'To może być skrócona wersja, miks albo utwór z cudzym fragmentem.',
};
const SWITCH = {
  similar: ['Szukaj podobnych nagrań', 'Powtórki z inną pisownią albo długością, poznane po dźwięku. Melodex sam niczego nie łączy.'],
  fake: ['Szukaj fałszywej jakości', 'Pliki FLAC i MP3 320, które wyglądają na zrobione ze słabszych.'],
};
const NOTE = {
  similar: ['Serwer słucha po kolei wszystkich plików.', 'Postęp szukania podobnych nagrań'],
  fake: ['Serwer słucha po kolei plików bezstratnych i MP3 320 kb/s, bo tylko one obiecują najlepszą jakość.', 'Postęp szukania fałszywej jakości'],
};
const khz = (hz) => (hz / 1000).toLocaleString('pl', { maximumFractionDigits: 1 });

/** `reload()` wczytuje otwartą listę od nowa, `refresh()` same liczby przy zakładkach, `changed()` po nowych wynikach w tle. */
export function soundTabs({ signal, failed, onUnauthorized, file, change, undoMerge, reload, refresh, changed, writes }) {
  let s = null, kind = 'similar';
  const check = Object.fromEntries(Object.entries(NOTE).map(([id, [note, bar]]) => [id, checkBox({
    id, signal, failed, onUnauthorized, calls: { get: (sig) => api.soundCheck(id, sig), start: (full) => api.soundStart(id, full), stop: () => api.soundStop(id) },
    words: { note: `${note} Liczy się to powoli, w tle i na jednym rdzeniu procesora. Możesz zamknąć stronę.`, bar, start: 'Sprawdź bibliotekę', again: 'Sprawdź wszystko od nowa', last: 'Ostatnie sprawdzanie' },
    async onChange(was, c) {
      s[id].check = c;
      const open = id === kind && !el.hidden;
      if (was.running && !c.running) await (open ? reload() : refresh()); else if (was.checked !== c.checked && open) await changed();
    },
  })]));
  const on = h('input', { type: 'checkbox', testid: 'sound-on', on: { change: flip } });
  const title = h('b'), hint = h('span.muted');
  const back = h('button.btn.ghost', { type: 'button', testid: 'sound-restore', on: { click: restore } });
  const el = h('div', { testid: 'sound-box', hidden: true }, h('label.check-row', on, h('span', title, hint)), Object.values(check).map((c) => c.el));

  async function load() { s = await api.sound(signal); for (const id in check) check[id].draw(s[id].check); }
  function show(id) {
    el.hidden = id !== 'similar' && id !== 'fake';
    back.hidden = el.hidden || !s[id].on || !s[id].skipped;
    if (el.hidden) return;
    kind = id;
    [title.textContent, hint.textContent] = SWITCH[id];
    on.checked = s[id].on;
    for (const k in check) check[k].el.hidden = k !== id || !s[k].on;
    back.textContent = `Przywróć odrzucone (${fmtNum(s[id].skipped)})`;
  }
  async function flip() {
    on.disabled = true;
    try { s = await api.saveSound({ [kind]: on.checked }); toast('Zapisano', { type: 'ok' }); } catch (e) { failed(e, 'Nie udało się zapisać'); }
    on.disabled = false;
    if (signal.aborted) return;
    await reload();
    on.focus({ preventScroll: true });
  }
  async function restore() {
    back.disabled = true;
    try { await api.restoreSound(kind); await load(); await reload(); on.focus({ preventScroll: true }); } catch (e) { failed(e, 'Nie udało się przywrócić'); } finally { back.disabled = false; }
  }
  /** Odrzuca wiersz na stałe, z cofnięciem. */
  function dismiss(label, text, done, li, ids) {
    const b = h('button.btn.sm', { type: 'button', testid: 'sound-dismiss', text: label, 'aria-label': `${label}: ${text}` }), of = kind;
    const again = async () => { await load(); await reload(); };
    b.addEventListener('click', () => change(b, li, async () => {
      await api.skipSound(of, ids);
      toast(done, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: async () => { try { await api.restoreSound(of, ids); if (!signal.aborted) await again(); } catch (e) { failed(e, 'Nie udało się cofnąć'); } } } });
    }, 'Nie udało się zapisać', again));
    return b;
  }

  let n = 0;
  const ROW = {
    similar(g) {
      const name = `similar-${++n}`, [a, b] = g.files.map((f) => f.track), li = h('li', { testid: 'sound-pair' });
      const label = (t) => `${t.artist} – ${t.title}`, both = `${label(a)} i ${label(b)}`, [badge, look] = MATCH[g.match];
      const picks = g.files.map((f, i) => h('input', { type: 'radio', name, value: String(f.track.id), checked: i === 0, testid: 'quality-keep', 'aria-label': `Zostaje: ${f.path}` }));
      const join = h('button.btn.sm', { type: 'button', testid: 'quality-merge', text: 'Scal', 'aria-label': `Scal w jeden utwór: ${both}` });
      join.addEventListener('click', () => {
        const keep = Number(picks.find((p) => p.checked).value), copies = [a.id, b.id].filter((id) => id !== keep);
        change(join, li, async () => {
          await api.mergeTracks(keep, copies);
          toast(`Scalono: ${label(keep === a.id ? a : b)}`, { type: 'ok', timeout: UNDO_MS, action: { label: 'Cofnij', run: () => undoMerge(copies) } });
        }, 'Nie udało się scalić');
      });
      const again = async () => { if (!signal.aborted) { await load(); await reload(); } };
      const hear = h('button.btn.sm.primary', { type: 'button', testid: 'sound-compare', 'aria-haspopup': 'dialog', 'aria-label': `Porównaj: ${both}` }, icon('play'), 'Porównaj');
      hear.addEventListener('click', () => compareCopies(g, { title: 'Czy to samo nagranie?', writes: writes(), closed: () => hear.focus(), undone: again,
        keepAll: () => api.skipSound('similar', [a.id, b.id]), keepText: 'Oba utwory zostaną, a Melodex nie pokaże już tej pary.',
        async after(decided) { if (!decided) { hear.focus(); return; } try { await again(); on.focus({ preventScroll: true }); } catch (e) { failed(e, 'Nie udało się wczytać listy'); } } }));
      const gap = Math.abs((a.duration ?? 0) - (b.duration ?? 0));
      const why = [`Zgadza się ${Math.round(g.share * 100)}% krótszego nagrania.`, gap >= 3 ? `Długość różni się o ${fmtTime(gap)}.` : '', WHY[g.match]].filter(Boolean).join(' ');
      li.append(h('div.quality-head', h(`span.badge.${look}`, { testid: 'sound-match', text: badge }), h('span.muted', { text: why })),
        ...g.files.map((f, i) => file(f, { action: h('label.quality-pick', picks[i], 'Zostaje') })),
        h('div.set-actions', hear, join, dismiss('To różne nagrania', both, 'Zapamiętano: to różne nagrania', li, [a.id, b.id])));
      return li;
    },
    fake(i) {
      const li = h('li', { testid: 'sound-fake' }), name = `${i.track.artist} – ${i.track.title}`;
      li.append(file(i, {
        badge: h('span.badge.warn', { text: `Jak ${i.source}` }), detail: `Dźwięk kończy się nagle przy ${khz(i.hz)} kHz, a pełna jakość sięga ponad 20 kHz.`,
        action: dismiss('Plik jest dobry', name, `Zapamiętano: ${name} to dobry plik`, li, [i.track.id]),
      }));
      return li;
    },
  };
  const ALL = { similar: 'Nie ma podobnych nagrań.', fake: 'Nie ma plików, które wyglądają na zrobione ze słabszych.' };
  function describe(id, total) {
    if (!s[id].on) return 'Wyłączone.';
    if (!total) return s[id].check.checked < s[id].check.tracks ? 'Na razie nic nie znaleziono, ale nie wszystkie pliki są sprawdzone.' : ALL[id];
    return id === 'similar' ? `${plural(total, 'para', 'pary', 'par')} do odsłuchania. Remiks, wersja na żywo i cover brzmią czasem podobnie, więc przed scaleniem posłuchaj obu.`
      : `${plural(total, 'plik', 'pliki', 'plików')} do sprawdzenia. To wskazówka, a nie pewność: tak samo wyglądają nagrania z radia i niektóre stare płyty.`;
  }
  return {
    el, back, ROW, load, show, describe,
    owns: (id) => id in ROW,
    list: (id, p) => api.soundList(id, p, signal),
    count: (id) => (s[id].on ? s[id].total : null),
    setCount(id, total) { s[id].total = total; },
  };
}
