// Uzupełnianie braków po kolei, bez otwierania każdego utworu: odtwórz, wpisz, zapisz i następny. Otwiera je karta „Lista braków” (views/gaps-settings.js).
// Zapis idzie tymi samymi drogami, co „Popraw opis”, więc każda wartość jest zwykłą poprawką (docs/API.md, „Lista braków”).
import { api } from '../api.js';
import { h, fmtNum, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { cover, trackCover } from './cover.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { field } from './form.js';
import { playButton } from './product.js';
import { fitCover, IMAGE_TYPES } from './edit-track.js';
import { decode } from './lyrics-editor.js';
import { holds, player } from '../player.js';
import { session } from '../session.js';

/** title: nagłówek okna, leave: decyzja na stałe, empty: gdy nic nie wpisano */
export const GAPS = {
  cover: { name: 'Bez okładki', title: 'Uzupełnianie okładek', leave: 'Zostaw bez okładki', empty: 'Wybierz obraz.' },
  album: { name: 'Bez albumu', title: 'Uzupełnianie albumów', label: 'Album', leave: 'Zostaw bez albumu', empty: 'Wpisz nazwę albumu.' },
  year: { name: 'Bez roku', title: 'Uzupełnianie lat', label: 'Rok', leave: 'Zostaw bez roku', empty: 'Wpisz rok czterema cyframi, np. 1998.' },
  genre: { name: 'Bez gatunku', title: 'Uzupełnianie gatunków', label: 'Gatunek', leave: 'Zostaw bez gatunku', empty: 'Wpisz gatunek.' },
  lyrics: { name: 'Bez tekstu', title: 'Uzupełnianie tekstów', label: 'Tekst piosenki', leave: 'Zostaw bez tekstu', empty: 'Wklej tekst albo wczytaj plik.' },
};
const MAX_FILE = 256 * 1024;
const drafts = new Map(); // „rodzaj:id” -> wpisane, ale niezapisane; zostaje po zamknięciu okna, do odświeżenia strony

/** `ids`: utwory do uzupełnienia, `after(zapisane)`: po zamknięciu. */
export function openFiller(kind, ids, { after, expired }) {
  const K = GAPS[kind], saved = new Set(), left = new Set();
  let at = 0, turn = 0, busy = false, control = null, track = null;

  const where = h('p.gap-where', { role: 'status', testid: 'gap-where' });
  const fill = h('i'), bar = h('div.progress', { 'aria-hidden': 'true' }, fill);
  const stage = h('div.gap-stage', { testid: 'gap-stage' });
  const err = h('p.field-error', { role: 'alert', testid: 'gap-error' });
  const button = (label, testid, run, cls = 'btn', ic = null) => h(`button.${cls}`, { type: 'button', testid, on: { click: run } }, ic ? icon(ic) : null, label);
  const prev = button('Poprzedni', 'gap-prev', () => go(-1));
  const leave = button(K.leave, 'gap-leave', () => work(async () => { await api.skipGap(kind, track.id); left.add(track.id); drafts.delete(key()); go(1); }), 'btn.ghost');
  const skip = button('Pomiń', 'gap-skip', () => go(1));
  const save = h('button.btn.primary', { type: 'submit', testid: 'gap-save' }, icon('check'), h('span'));
  const foot = h('div.edit-foot.gap-foot', err, prev, leave, skip, save);
  const form = h('form.gap-form', { testid: 'gap-form', novalidate: true }, bar, where, stage, foot);
  const key = () => `${kind}:${track.id}`;

  function lock() { [prev, leave, skip, save, ...stage.querySelectorAll('button')].forEach((b) => { b.disabled = busy; }); if (!busy) prev.disabled = at === 0; }
  async function work(run) {
    if (busy || !track) return;
    busy = true; lock(); err.textContent = '';
    try { await run(); } catch (e) {
      if (e.status === 401) { m.close(); expired(); return; }
      err.textContent = e.message;
    } finally { busy = false; lock(); }
  }

  function go(by) {
    if (track && holds(track) && player.playing) player.pause();
    at += by;
    return load(by);
  }

  async function load(by = 1) {
    const my = ++turn;
    err.textContent = '';
    track = control = null;
    stage.inert = true; // do wczytania następnego nikt nie wpisze nic w pole poprzedniego
    if (at >= ids.length) { stage.inert = false; finish(); return; }
    where.textContent = `${fmtNum(at + 1)} z ${fmtNum(ids.length)}`;
    fill.style.width = `${(at / ids.length) * 100}%`;
    foot.hidden = false;
    lock();
    const late = setTimeout(() => { if (my === turn) stage.replaceChildren(spinner('Wczytywanie…')); }, 250);
    let info;
    try { info = await api.gap(kind, ids[at]); } catch (e) {
      if (my !== turn || !m.el.isConnected) return;
      if (e.status === 401) { m.close(); expired(); return; }
      if (e.status === 404 && by > 0) { at++; load(by); return; } // utwór zniknął z biblioteki
      stage.inert = false;
      stage.replaceChildren(h('p', { text: 'Nie udało się wczytać utworu.' }), button('Spróbuj ponownie', 'gap-again', () => load(by)));
      return;
    } finally { clearTimeout(late); }
    if (my !== turn || !m.el.isConnected) return;
    if (!info.missing && !saved.has(ids[at]) && by > 0) { at++; load(by); return; } // ktoś uzupełnił go w międzyczasie
    track = info.track;
    control = (kind === 'cover' ? coverControl : kind === 'lyrics' ? lyricsControl : textControl)(info);
    const done = saved.has(track.id);
    save.lastChild.textContent = at === ids.length - 1 ? 'Zapisz i zakończ' : 'Zapisz i następny';
    leave.hidden = done;
    stage.replaceChildren(...[head(info.track), done && savedNote(), control.el].filter(Boolean));
    stage.inert = false;
    lock();
    control.focus();
  }

  function head(t) {
    const more = [kind !== 'album' && t.album, kind !== 'year' && t.year, kind !== 'genre' && t.genre].filter(Boolean).join(' · ');
    return h('div.gap-track', { testid: 'gap-track' }, h('span.row-cover', trackCover(t, 64)),
      h('div.t-text', h('b', { text: t.title }), h('span', { text: t.artist }), more ? h('span.muted', { text: more }) : null), playButton(t, { testid: 'gap-play' }));
  }

  function savedNote() {
    return h('div.gap-saved', h('span', icon('check'), 'Zapisane'), button('Cofnij zapis', 'gap-undo', () => work(async () => {
      if (kind === 'lyrics') await api.removeLyrics(track.id); else await api.saveTrackEdits(track.id, { reset: [kind] });
      if (kind === 'cover') await api.refreshCover(track.id);
      saved.delete(track.id);
      changed = true;
      await load(0);
    }), 'btn', 'refresh'));
  }

  // ---------- pole ----------
  const hintChips = (list, run) => (list.length ? h('div.gap-hints', { role: 'group', 'aria-label': 'Podpowiedzi z biblioteki', testid: 'gap-hints' },
    list.map((x) => h('button.gap-hint', { type: 'button', testid: 'gap-hint', on: { click: () => run(x) } }, h('b', { text: String(x.value ?? x.title) }), h('span', { text: x.why })))) : null);

  function textControl({ track: t, hints, known }) {
    const year = kind === 'year', list = h('datalist', { id: 'gap-known' });
    const f = field('gap-value', K.label, { value: drafts.get(key2(t)) ?? t[kind] ?? '', autocomplete: 'off', maxlength: year ? 4 : kind === 'genre' ? 100 : 300, inputmode: year ? 'numeric' : null, list: year ? null : 'gap-known' });
    if (kind === 'album') list.append(...known.map((value) => h('option', { value })));
    if (kind === 'genre') api.genres().then(({ items }) => list.append(...items.map((g) => h('option', { value: g.name })))).catch(() => { /* zostaje zwykłe pole */ });
    const text = () => f.value.trim().replace(/\s+/g, ' ');
    f.input.addEventListener('input', () => remember(t, text()));
    return { el: h('div', hintChips(hints, (x) => { f.input.value = x.value; f.setError(''); remember(t, String(x.value)); save.focus(); }), f.el, list), focus: () => f.input.focus(),
      check: () => { const bad = !text() || (year && !/^[12]\d{3}$/.test(text())); if (bad) { f.setError(K.empty); f.input.focus(); } return !bad; },
      send: () => api.saveTrackEdits(t.id, { [kind]: year ? Number(text()) : text() }) };
  }

  function lyricsControl({ track: t, from }) {
    const area = h('textarea.field.gap-lyrics', { id: 'gap-value', testid: 'gap-value', rows: 10, maxlength: 100000, spellcheck: 'false' });
    area.value = drafts.get(key2(t)) ?? '';
    const had = saved.has(t.id);
    if (had) api.lyrics(t.id).then(({ lyrics }) => { if (!area.value && track === t) area.value = lyrics?.text || ''; }).catch(() => { /* puste pole i tak niczego nie zapisze */ });
    const put = (text) => { if (area.value.trim() && !window.confirm('Zastąpić wpisany tekst?')) return; area.value = text; remember(t, text); err.textContent = ''; area.focus(); };
    area.addEventListener('input', () => { err.textContent = ''; remember(t, area.value); });
    const file = h('input', { type: 'file', accept: '.lrc,.txt,text/plain', hidden: true, testid: 'gap-file' });
    file.addEventListener('change', async () => {
      const f = file.files[0];
      file.value = '';
      if (!f) return;
      if (f.size > MAX_FILE) { err.textContent = 'Ten plik jest za duży na tekst piosenki.'; return; }
      put(decode(await f.arrayBuffer()));
    });
    const chips = hintChips(from, (x) => work(async () => { const { lyrics } = await api.lyrics(x.id); if (track === t) put(lyrics?.text || ''); }));
    return { el: h('div', chips, h('label.label', { for: 'gap-value', text: K.label }), area,
      h('p.hint', { text: 'Każdy wers w osobnej linijce. Plik .lrc ma już czasy wersów.' }), button('Wczytaj plik', 'gap-file-open', () => file.click(), 'btn', 'upload'), file),
    focus: () => area.focus(), check: () => { if (area.value.trim()) return true; err.textContent = K.empty; area.focus(); return false; }, send: () => api.saveLyrics(t.id, area.value) };
  }

  function coverControl({ track: t, from }) {
    let picked = null; // {blob, url} | {source}
    const pic = h('div.edit-pic', { testid: 'gap-cover' }), note = h('p.hint', { role: 'status' });
    const file = h('input', { type: 'file', accept: IMAGE_TYPES.join(','), hidden: true, testid: 'gap-file' });
    const pick = button('Wybierz obraz', 'gap-file-open', () => file.click(), 'btn', 'upload');
    const options = from.map((x) => {
      const b = h('button.gap-cover', { type: 'button', testid: 'gap-hint', 'aria-pressed': 'false', 'aria-label': `Okładka z utworu ${trackLabel(x)}: ${x.why}` }, cover({ url: x.cover_url, size: 150, seed: x.artist, label: x.artist }), h('span', { text: x.why }));
      b.addEventListener('click', () => { picked = { source: x.id, url: x.cover_url }; draw(); save.focus(); });
      return { id: x.id, b };
    });
    function draw() {
      pic.replaceChildren(picked ? cover({ url: picked.url, size: 300, seed: t.artist, label: t.artist }) : trackCover(t, 300));
      note.textContent = picked ? 'Jeszcze niezapisana.' : 'JPG, PNG albo WebP.';
      options.forEach((o) => o.b.setAttribute('aria-pressed', String(picked?.source === o.id)));
      err.textContent = '';
    }
    async function take(f) {
      if (!f) return;
      try {
        const blob = await fitCover(f);
        if (track !== t) return;
        picked = { blob, url: URL.createObjectURL(blob) };
        draw();
        save.focus();
      } catch (e) { err.textContent = e.message; }
    }
    file.addEventListener('change', () => { take(file.files[0]); file.value = ''; });
    const el = h('div', options.length ? h('div.gap-covers', { role: 'group', 'aria-label': 'Podpowiedzi z biblioteki', testid: 'gap-hints' }, options.map((o) => o.b)) : null,
      h('div.edit-cover', pic, h('div', h('div.label', { text: 'Okładka' }), note, h('div.actions-inline', pick, file))));
    draw();
    return { el, drop: take, focus: () => (options[0]?.b || pick).focus(), check: () => { if (picked) return true; err.textContent = K.empty; pick.focus(); return false; },
      send: async () => { await (picked.blob ? api.saveTrackCover(t.id, picked.blob) : api.copyCover(t.id, picked.source)); if (picked.blob) setTimeout(URL.revokeObjectURL, 10000, picked.url); await api.refreshCover(t.id); } };
  }
  const key2 = (t) => `${kind}:${t.id}`;
  const remember = (t, value) => { if (value.trim()) drafts.set(key2(t), value); else drafts.delete(key2(t)); };

  // ---------- koniec ----------
  function finish() {
    fill.style.width = '100%';
    const waiting = ids.filter((id) => !saved.has(id) && !left.has(id)).length;
    where.textContent = 'To już wszystkie utwory z tej listy.';
    foot.hidden = true;
    const close = button('Zamknij', 'gap-done', () => m.close(), 'btn.primary');
    stage.replaceChildren(h('p', { testid: 'gap-summary', text: `Uzupełnione: ${fmtNum(saved.size)}. Pominięte: ${fmtNum(waiting)}.${waiting ? ' Pominięte zostają na liście braków.' : ''}` }),
      h('div.set-actions', close, button('Wróć do ostatniego', 'gap-back', () => go(-1))));
    close.focus();
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (!control?.check()) return;
    work(async () => { await control.send(); saved.add(track.id); changed = true; drafts.delete(key()); go(1); });
  });
  // Obraz można też upuścić na okno albo wkleić ze schowka.
  const image = (data) => [...(data?.files || [])].find((f) => f.type.startsWith('image/'));
  form.addEventListener('dragover', (e) => { if (kind === 'cover') e.preventDefault(); });
  form.addEventListener('drop', (e) => { if (kind === 'cover') { e.preventDefault(); control?.drop(image(e.dataTransfer)); } });
  const paste = (e) => { const f = kind === 'cover' && image(e.clipboardData); if (f) { e.preventDefault(); control?.drop(f); } };
  document.addEventListener('paste', paste);

  let changed = false;
  const m = openModal({ title: K.title, body: form, testid: 'gap-dialog', wide: true, onClose: async () => {
    turn++;
    document.removeEventListener('paste', paste);
    if (track && holds(track) && player.playing) player.pause();
    if (changed) { api.invalidate(); await session.refreshLibrary().catch(() => {}); window.dispatchEvent(new Event('melodex:edits')); }
    after(saved.size);
  } });
  load();
}
