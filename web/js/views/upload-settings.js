// Ustawienia → Biblioteka → „Wgrywanie utworów”: włącznik, folder, wysyłanie plików i to, co już wgrano.
// Samo przesyłanie prowadzi uploads.js i trwa dalej, gdy tej karty nie ma na ekranie. Kontrakt: docs/API.md, „Wgrywanie utworów”.
import { api } from '../api.js';
import { h, fmtAgo, fmtNum, fmtSize, fmtTime, plural, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { trackCover } from '../components/cover.js';
import { productHref } from '../components/product.js';
import { confirmDialog } from '../components/lists.js';
import { editTrackButton, editsChanged } from '../components/edit-track.js';
import { hiddenBadge } from '../components/visibility.js';
import { withEta } from '../eta.js';
import { session } from '../session.js';
import { render } from '../router.js';
import { uploads, uploadsApi } from '../uploads.js';

const PAGE = 10, QUEUED = 6;
const room = (bytes) => (bytes > 0 ? `Zmieści się jeszcze ${fmtSize(bytes)}.` : 'Nie ma już miejsca na nowe pliki.');
const names = (list) => (list.length > 4 ? `${list.slice(0, 3).join(', ')} i jeszcze ${fmtNum(list.length - 3)}` : list.join(', '));
const specs = (t) => [t.format.toUpperCase(), t.bitrate && `${fmtNum(t.bitrate)} kb/s`, t.duration != null && fmtTime(t.duration)].filter(Boolean).join(', ');

/** `pickFolder(onPick)` otwiera przeglądarkę folderów kontenera, `foldersChanged()` odświeża listę folderów biblioteki. Zwraca {el, reload()}. */
export function uploadSettings(signal, onUnauthorized, { pickFolder, foldersChanged }) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  let s = null; // ustawienia z serwera
  let choosing = false;
  let saves = 0; // odpowiedź na pytanie sprzed zapisu cofnęłaby włącznik

  // ---------- włącznik i folder ----------
  const on = h('input', { type: 'checkbox', testid: 'upload-on' });
  const power = h('label.check-row', on, h('span', h('b', { text: 'Wgrywanie przez stronę' }), h('span.muted', { text: 'Pliki dodaje tylko administrator. Po wyłączeniu wgrane utwory zostają w sklepie.' })));
  const setup = h('div');
  const problem = h('div', { role: 'alert', testid: 'upload-problem' });
  on.addEventListener('change', async () => {
    const want = on.checked;
    on.disabled = true;
    try {
      await save({ on: want });
      toast(want ? 'Wgrywanie jest włączone' : 'Wgrywanie jest wyłączone, utwory zostają w sklepie', { type: 'ok' });
    } catch (e) { on.checked = !want; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });

  async function save(changes) {
    saves++;
    try { s = await uploadsApi.save(changes); } finally { saves++; }
    if (signal.aborted) return;
    choosing = false;
    draw();
    loadOlder();
    foldersChanged();
  }

  function where() {
    const change = h('button.btn.sm', { type: 'button', testid: 'upload-change', text: 'Zmień folder', on: { click: () => { choosing = true; draw(); setup.querySelector('input:checked[type=radio]').focus(); } } });
    return h('div.dir-item.upload-where', icon('folder'), h('div.dir-text', h('code', { testid: 'upload-folder', text: s.folder }),
      h('span.muted', { testid: 'upload-room', text: `${s.room_bytes == null ? '' : `${room(s.room_bytes)} `}Kopia zapasowa Melodexa nie obejmuje tych plików.` })), change);
  }

  /** Wybór folderu: przed pierwszym włączeniem i po „Zmień folder”. */
  function chooser() {
    const first = !s.folder;
    let picked = first || s.folder === s.own_folder ? null : s.folder;
    const radio = (testid, checked) => h('input', { type: 'radio', name: 'upload-folder', testid, checked });
    const own = radio('upload-own', !picked), other = radio('upload-other', !!picked);
    const path = h('code', { testid: 'upload-picked', text: picked || '' }), about = h('span.muted', { text: s.room_bytes == null ? '' : room(s.room_bytes) });
    const chosen = h('div.dir-text.upload-chosen', { hidden: !picked }, path, about);
    const pick = h('button.btn.sm', { type: 'button', testid: 'upload-pick' }, icon('folder'), 'Wybierz folder');
    const err = h('p.field-error', { role: 'alert', testid: 'upload-folder-error' });
    const ok = h('button.btn.primary', { type: 'submit', testid: 'upload-save' }, icon('check'), first ? 'Włącz wgrywanie' : 'Zapisz');
    pick.addEventListener('click', () => pickFolder(async (p) => {
      other.checked = true;
      err.textContent = '';
      try {
        const c = await uploadsApi.check(p);
        picked = path.textContent = c.folder;
        about.textContent = `${room(c.room_bytes)}${c.has_audio ? ' Są tu już pliki z muzyką. Po zapisaniu pojawią się w sklepie.' : ''}`;
      } catch (e) {
        picked = null;
        if (e.status === 401) onUnauthorized(); else err.textContent = e.message;
      }
      chosen.hidden = !picked;
    }));
    const form = h('form.upload-choice', { novalidate: true, testid: 'upload-choice' },
      h('fieldset.plain', h('legend', { text: 'Gdzie zapisywać wgrane pliki?' }),
        h('label.check-row', own, h('span', h('b', { text: 'W kontenerze Melodexa' }), h('span.muted', { testid: 'upload-own-room', text: `Działa od razu. ${room(s.own_room_bytes)}` }))),
        h('label.check-row', other, h('span', h('b', { text: 'W innym folderze' }), h('span.muted', { text: 'Na przykład na dużym dysku. Musi to być osobny folder, bez Twojej muzyki, w którym Melodex może zapisywać.' }))),
        h('div.upload-other', chosen, pick)),
      h('p.note', icon('info'), h('span', { text: `Kopia zapasowa Melodexa nie obejmuje wgranych plików, więc zachowaj oryginały. ${first ? 'Folder z dysku hosta dodasz skryptem melodex.sh (»Dodaj folder na wgrane utwory«).' : 'Pliki wgrane wcześniej zostaną w dotychczasowym folderze i w sklepie, ale usuniesz je już tylko z dysku.'}` })),
      err, h('div.set-actions', ok, first ? null : h('button.btn.ghost', { type: 'button', testid: 'upload-keep', text: 'Anuluj', on: { click: () => { choosing = false; draw(); setup.querySelector('[data-testid="upload-change"]').focus(); } } })));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const folder = own.checked ? s.own_folder : picked;
      err.textContent = folder ? '' : 'Wybierz folder.';
      if (!folder) { pick.focus(); return; }
      ok.disabled = true;
      try {
        await save({ on: true, folder });
        toast(first ? 'Wgrywanie jest włączone' : 'Zapisano folder na wgrane utwory', { type: 'ok' });
        choose.focus({ preventScroll: true });
      } catch (ex) { if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message; } finally { ok.disabled = false; }
    });
    return form;
  }

  // ---------- wybór plików ----------
  const file = h('input', { type: 'file', multiple: true, hidden: true, tabindex: '-1', testid: 'upload-input' });
  const choose = h('button.btn.primary', { type: 'button', testid: 'upload-choose', on: { click: () => file.click() } }, icon('plus'), 'Wybierz pliki');
  const limits = h('p.hint');
  const zone = h('div.upload-zone', { testid: 'upload-zone' }, icon('upload'), h('b.upload-drop', { text: 'Upuść tu pliki albo cały folder' }), choose, limits, file);
  const notice = h('div', { role: 'status', testid: 'upload-notice' });
  file.addEventListener('change', () => { const files = [...file.files]; file.value = ''; take(files); }); // ten sam plik można wybrać jeszcze raz

  async function take(files) {
    if (!files.length) return;
    notice.replaceChildren();
    try {
      const { other, known } = await uploads.add(files);
      const text = [other.length && `Pominięto ${plural(other.length, 'plik', 'pliki', 'plików')} w nieobsługiwanym formacie: ${names(other)}.`, known.length && `Już na liście: ${names(known)}.`].filter(Boolean).join(' ');
      if (text) notice.replaceChildren(h('p.note', icon('info'), h('span', { text })));
    } catch (e) { failed(e, 'Nie udało się dodać plików'); if (e.status !== 401) reload(); }
  }

  const drags = (e) => e.dataTransfer?.types.includes('Files') && zone.offsetParent && !document.querySelector('.backdrop');
  addEventListener('dragover', (e) => { if (drags(e)) { e.preventDefault(); zone.classList.add('over'); } }, { signal }); // bez tego przeglądarka otworzyłaby upuszczony plik zamiast strony
  addEventListener('dragleave', (e) => { if (!e.relatedTarget) zone.classList.remove('over'); }, { signal });
  addEventListener('drop', async (e) => {
    if (!drags(e)) return;
    e.preventDefault();
    zone.classList.remove('over');
    try { take(await dropped(e.dataTransfer)); } catch { toast('Nie udało się odczytać upuszczonych plików', { type: 'error' }); }
  }, { signal });

  // ---------- pliki w drodze i ich wyniki ----------
  const halted = h('div', { role: 'alert', testid: 'upload-halted' });
  const text = h('div.scan-text', { testid: 'upload-total' });
  const bar = progressBar('Postęp wszystkich plików');
  const stop = h('button.btn.sm', { type: 'button', testid: 'upload-stop', text: 'Przerwij wszystko' });
  stop.addEventListener('click', () => {
    const n = uploads.items.filter((i) => ['waiting', 'sending'].includes(i.status)).length;
    confirmDialog({ title: 'Przerwać wgrywanie?', text: `Dodane już utwory zostaną w sklepie. ${n === 1 ? 'Plik, który nie dotarł, trzeba' : `Pliki, które nie dotarły (${fmtNum(n)}), trzeba`} będzie wybrać jeszcze raz.`, label: 'Przerwij',
      run: () => { uploads.dropAll(); setTimeout(() => choose.focus()); } });
  });
  const total = h('div.scan-box.upload-total', h('div.upload-head', text, stop), bar.el);
  const again = h('button.btn.sm', { type: 'button', testid: 'upload-retry-all', on: { click: () => { uploads.retry(uploads.items.filter((i) => i.status === 'failed' && !i.final)); choose.focus({ preventScroll: true }); } } }, icon('refresh'), 'Ponów nieudane');
  const clear = (id, label) => h('button.btn.sm.ghost', { type: 'button', testid: `upload-${id}-clear`, text: 'Wyczyść', 'aria-label': label,
    on: { click: () => { uploads.drop(uploads.items.filter((i) => i.status === id)); choose.focus({ preventScroll: true }); if (id === 'added') loadOlder(); } } });
  const groups = {
    open: group('open', 'W kolejce', QUEUED),
    failed: group('failed', 'Nie udało się', PAGE, again, clear('failed', 'Wyczyść listę nieudanych plików')),
    added: group('added', 'Dodane teraz', PAGE, clear('added', 'Wyczyść listę dodanych teraz; utwory zostają w sklepie')),
    duplicate: group('duplicate', 'Były już w sklepie', PAGE, clear('duplicate', 'Wyczyść listę plików, które były już w sklepie')),
  };
  const kindOf = (i) => (i.status in groups ? i.status : 'open');

  /** Nagłówek z liczbą, przyciski dla całej grupy i wiersze; z długiej listy widać początek. */
  function group(id, title, max, ...actions) {
    const head = h('h3.set-h3', { testid: `upload-${id}-title` }), list = h('ul.upload-list', { testid: `upload-${id}` });
    const more = h('button.btn.sm', { type: 'button', testid: `upload-${id}-more` });
    let all = false;
    more.addEventListener('click', () => { all = true; drawWork(); list.children[max]?.querySelector('a, button')?.focus({ preventScroll: true }); });
    const el = h('div', { hidden: true }, h('div.upload-head', head, h('div.upload-tools', actions)), list, more);
    return { el, show(items) {
      el.hidden = !items.length;
      head.textContent = `${title} (${fmtNum(items.length)})`;
      arrange(list, items.slice(0, all ? undefined : max).map(rowOf));
      more.hidden = all || items.length <= max;
      more.textContent = `Pokaż wszystkie (${fmtNum(items.length)})`;
      if (items.length <= max) all = false;
    } };
  }

  const rows = new Map(); // klucz pliku -> {kind, track, el, draw}: wiersz zostaje ten sam, dopóki plik nie zmieni grupy
  function rowOf(item) {
    const kind = kindOf(item);
    let r = rows.get(item.key);
    if (r?.kind !== kind || r.track !== item.track) rows.set(item.key, r = { kind, track: item.track, ...ROW[kind](item) });
    r.draw?.();
    return r.el;
  }
  /** Po tej czynności wiersz znika: fokus dostaje taki sam przycisk obok. */
  function leave(b, act) {
    const li = b.closest('li'), near = li.nextElementSibling || li.previousElementSibling;
    act();
    ((near?.isConnected && near.querySelector(`[data-testid="${b.dataset.testid}"]:not([hidden])`)) || choose).focus({ preventScroll: true });
  }
  const ROW = {
    open(item) {
      const state = h('div.t-sub', { testid: 'upload-state' }), line = progressBar(`Postęp: ${item.name}`);
      const cancel = h('button.icon-btn', { type: 'button', testid: 'upload-cancel', title: 'Przerwij', 'aria-label': `Przerwij: ${item.name}` }, icon('close'));
      cancel.addEventListener('click', () => { if (item.status !== 'checking') leave(cancel, () => uploads.drop([item])); });
      return { el: h('li', { testid: 'upload-item' }, h('div.t-text', h('div.t-title', { text: item.name }), state, line.el), cancel), draw() {
        const t = item.status === 'sending' && uploads.total();
        line.el.hidden = !item.sent && item.status === 'waiting';
        line.set(item.sent / item.size);
        cancel.setAttribute('aria-disabled', String(item.status === 'checking')); // zostaje, żeby nie zgubić fokusu
        state.textContent = item.note || (item.status === 'checking' ? 'Sprawdzanie pliku…' : item.status === 'waiting' ? `Czeka, ${fmtSize(item.size)}`
          : withEta(`${fmtSize(item.sent)} z ${fmtSize(item.size)}`, t.count > 1 ? '' : t.left));
      } };
    },
    failed(item) {
      const retry = h('button.btn.sm', { type: 'button', testid: 'upload-retry', 'aria-label': `Ponów: ${item.name}` }, icon('refresh'), 'Ponów');
      const hide = h('button.icon-btn', { type: 'button', testid: 'upload-dismiss', title: 'Usuń z listy', 'aria-label': `Usuń z listy: ${item.name}` }, icon('close'));
      const why = h('p.field-error', { testid: 'upload-error' });
      retry.addEventListener('click', () => leave(retry, () => uploads.retry([item])));
      hide.addEventListener('click', () => leave(hide, () => uploads.drop([item])));
      return { el: h('li', { testid: 'upload-item' }, h('div.t-text', h('div.t-title', { text: item.name }), why), h('div.upload-actions', retry, hide)),
        draw() { why.textContent = item.error; retry.hidden = item.final; } };
    },
    added: (item) => ({ el: trackRow({ track: item.track, file: item.saved, versions: item.versions }) }),
    duplicate({ name, track: t }) {
      return { el: h('li', { testid: 'upload-item' }, t && h('span.row-cover', trackCover(t, 64)), h('div.t-text', h('div.t-title', { text: name }),
        h('p.upload-note', { text: t ? `Dokładnie ten plik jest już w sklepie: ${trackLabel(t)}. Nie dodano go drugi raz.` : 'Dokładnie ten plik był już w sklepie.' }), t && hiddenBadge(t)),
      t && h('div.upload-actions', look(t))) };
    },
  };

  function drawWork() {
    if (signal.aborted) return;
    const held = work.contains(document.activeElement), t = uploads.total();
    halted.replaceChildren(...(uploads.halted ? [h('div.note.warn', icon('error'), h('span', { text: s.problem ? 'Pozostałe pliki czekają, aż folder znowu będzie dostępny.' : uploads.halted }), h('button.btn.sm', { type: 'button', testid: 'upload-resume', text: 'Wznów wgrywanie', on: { click: () => { uploads.resume(); choose.focus({ preventScroll: true }); } } }))] : []));
    total.hidden = !uploads.busy || t.count < 2;
    drawTotal(t);
    const by = { open: [], failed: [], added: [], duplicate: [] };
    for (const i of uploads.items) by[kindOf(i)].push(i);
    by.added.reverse(); // ostatnio dodany na górze, jak na liście wgranych wcześniej
    for (const [id, g] of Object.entries(groups)) g.show(by[id]);
    again.hidden = by.failed.filter((i) => !i.final).length < 2; // jeden ma własne „Ponów”
    for (const key of rows.keys()) if (!uploads.items.some((i) => i.key === key)) rows.delete(key);
    drawOlder();
    if (held && document.activeElement === document.body) (work.querySelector('[data-testid="upload-cancel"]') || choose).focus({ preventScroll: true });
  }
  function drawTotal(t) {
    text.textContent = withEta(`Plik ${fmtNum(Math.min(t.done + 1, t.count))} z ${fmtNum(t.count)} · ${Math.floor(t.share * 100)}%`, t.left);
    bar.set(t.share);
  }

  // ---------- wgrane utwory ----------
  const look = (t) => h('a.btn.sm', { href: productHref(t), testid: 'upload-view', text: 'Zobacz', 'aria-label': `Zobacz: ${trackLabel(t)}` });
  function trackRow({ track: t, file: name, at = null, versions = [] }) {
    const del = h('button.icon-btn', { type: 'button', testid: 'upload-delete', title: 'Usuń plik', 'aria-label': `Usuń plik: ${trackLabel(t)}`, on: { click: () => remove(t, name, del) } }, icon('trash'));
    return h('li', { testid: 'upload-track', dataset: { track: String(t.id) } }, h('span.row-cover', trackCover(t, 64)),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', hiddenBadge(t), [t.artist, at && fmtAgo(at)].filter(Boolean).join(' · ')), h('div.t-sub.upload-file', { text: name }),
        versions.length ? h('p.upload-note', { testid: 'upload-versions' }, 'W sklepie jest już inna wersja tego utworu: ', versions.flatMap((v, i) => [i ? ', ' : null, h('a', { href: productHref(v), text: v.title }), ` (${specs(v)})`]), '.') : null),
      h('div.upload-actions', look(t), editTrackButton(t, edited), del));
  }
  const button = (id, testid) => el.querySelector(`[data-track="${id}"] [data-testid="${testid}"]`);

  /** Po zapisaniu poprawionego opisu. */
  async function edited(id) {
    await editsChanged(id);
    await loadOlder();
    button(id, 'edit-open')?.focus({ preventScroll: true });
  }

  const remove = (t, name, del) => confirmDialog({
    title: 'Usunąć ten plik?', text: `Plik „${name}” zostanie skasowany z dysku serwera, a utwór „${trackLabel(t)}” zniknie ze sklepu, także z list i ulubionych. Tego nie da się cofnąć.`, label: 'Usuń plik',
    run: async () => {
      const li = del.closest('li'), near = (li.nextElementSibling || li.previousElementSibling)?.dataset.track;
      try { await uploadsApi.remove(t.id); } catch (e) {
        if (e.status === 401) { onUnauthorized(); return; }
        if (e.status !== 404) throw e; // 404: ktoś usunął go przed chwilą
      }
      api.invalidate();
      uploads.forget([t.id]);
      window.dispatchEvent(new Event('melodex:catalogue'));
      session.refreshLibrary().catch(() => {}); // znika też z ulubionych i list
      toast('Usunięto plik i utwór', { type: 'ok' });
      await Promise.all([loadOlder(), reload()]);
      setTimeout(() => (button(near, 'upload-delete') || choose).focus({ preventScroll: true })); // po zamknięciu okna, którego przycisk zniknął
    },
  });

  const olderTitle = h('h3.set-h3', { testid: 'upload-older-title' }), olderList = h('ul.upload-list', { testid: 'upload-older' });
  const olderMore = h('button.btn', { type: 'button', testid: 'upload-more', text: 'Pokaż więcej' });
  const olderBox = h('div', { hidden: true }, olderTitle, olderList, olderMore);
  let older = { total: 0, items: [] }, want = PAGE, turn = 0;

  /** Wgrane wcześniej, czyli bez tych z bieżącej listy. Tamte przy okazji odświeża, bo ich opis mógł się zmienić, a plik zniknąć. */
  async function loadOlder() {
    const mine = ++turn, now = new Map(uploads.items.filter((i) => i.status === 'added').map((i) => [i.track.id, i])), items = [], seen = new Set();
    let at = 0, all = 0;
    try {
      do {
        const r = await uploadsApi.list(100, at, signal);
        if (mine !== turn || signal.aborted) return;
        for (const x of r.items) {
          if (now.has(x.track.id)) { now.get(x.track.id).track = x.track; seen.add(x.track.id); } else items.push({ ...x, el: null });
        }
        all = r.total;
        at = r.items.length ? at + r.items.length : all;
      } while (at < all && (items.length < want || seen.size < now.size));
    } catch (e) { failed(e, 'Nie udało się wczytać wgranych utworów'); return; }
    older = { total: all - seen.size, items };
    if (s.on && !s.problem) uploads.forget([...now.keys()].filter((id) => !seen.has(id)));
    drawWork();
  }
  function drawOlder() {
    const now = new Set(uploads.items.filter((i) => i.status === 'added').map((i) => i.track.id));
    const left = older.items.filter((x) => !now.has(x.track.id)), n = older.total - (older.items.length - left.length);
    olderBox.hidden = !left.length;
    olderTitle.textContent = `Wgrane wcześniej (${fmtNum(n)})`;
    arrange(olderList, left.slice(0, want).map((x) => (x.el ||= trackRow(x))));
    olderMore.hidden = n <= want;
  }
  olderMore.addEventListener('click', async () => {
    const shown = olderList.children.length;
    olderMore.disabled = true;
    want += 2 * PAGE;
    await loadOlder();
    olderMore.disabled = false;
    olderList.children[shown]?.querySelector('a')?.focus({ preventScroll: true });
  });

  // ---------- całość ----------
  const work = h('div', { testid: 'upload-work' }, halted, total, Object.values(groups).map((g) => g.el));
  const body = h('div', spinner('Wczytywanie…'));
  const el = h('section.card-panel', { testid: 'settings-upload' }, h('h2', { text: 'Wgrywanie utworów' }),
    h('p.muted', { text: 'Dodawaj pliki z przeglądarki, bez kopiowania ich na serwer. Trafiają do osobnego folderu, a Twoje foldery z muzyką zostają nietknięte.' }), body);

  function draw() {
    on.checked = s.on;
    setup.replaceChildren(...[s.folder && power, s.folder && !choosing ? where() : chooser()].filter(Boolean));
    problem.replaceChildren(...(s.problem ? [h('p.note.warn', icon('error'), h('span', { text: s.problem }))] : []));
    zone.hidden = !s.on || !!s.problem;
    file.accept = ['audio/*', ...s.formats].join(','); // sam „audio/*” na części telefonów chowa FLAC
    limits.textContent = `${s.formats.map((f) => f.slice(1).toUpperCase()).join(', ')}. Jeden plik do ${fmtSize(s.max_bytes)}.`;
    if (!body.contains(work)) body.replaceChildren(setup, problem, zone, notice, work, olderBox);
  }

  async function reload() {
    try {
      const before = saves;
      const fresh = await uploadsApi.settings(signal);
      if (signal.aborted || before !== saves) return;
      s = fresh;
      if (!setup.querySelector('form')) draw(); // inaczej ktoś właśnie wybiera folder
      drawWork();
    } catch (e) { failed(e, 'Nie udało się odświeżyć wgrywania'); }
  }

  let busy = uploads.busy;
  uploads.addEventListener('change', () => {
    if (!s) return;
    if (!session.isAdmin) { render(); return; } // sesja wygasła w trakcie
    drawWork();
    if (busy && !uploads.busy) reload(); // zmieniło się wolne miejsce, a po zatrzymaniu powód
    busy = uploads.busy;
  }, { signal });
  uploads.addEventListener('progress', () => {
    if (!s) return;
    drawTotal(uploads.total());
    for (const r of rows.values()) if (r.kind === 'open') r.draw();
  }, { signal });
  addEventListener('melodex:visibility', () => { if (s) loadOlder(); }, { signal }); // wgrany utwór ukryty albo pokazany w karcie „Ukryte i premiery”
  uploads.card = el;

  uploadsApi.settings(signal).then((fresh) => {
    if (signal.aborted) return;
    s = fresh;
    draw();
    drawWork();
    loadOlder();
  }, (e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return { el, reload };
}

function progressBar(label) {
  const el = h('div.progress', { role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i'));
  return { el, set(share) { const pct = Math.floor(share * 100); el.firstChild.style.width = `${pct}%`; el.setAttribute('aria-valuenow', String(pct)); } };
}

/** Ustawia wiersze w liście, nie ruszając tych, które są już na miejscu: przeniesiony element traci fokus. */
function arrange(list, els) {
  for (const el of [...list.children]) if (!els.includes(el)) el.remove();
  els.forEach((el, i) => { if (list.children[i] !== el) list.insertBefore(el, list.children[i] || null); });
}

/** Pliki z upuszczonych rzeczy, także z wnętrza folderów. */
async function dropped(data) {
  const out = [], ask = (fn) => new Promise((ok, no) => fn(ok, no));
  const walk = async (x) => {
    if (x instanceof File) out.push(x);
    else if (x?.isFile) out.push(await ask((ok, no) => x.file(ok, no)));
    else if (x?.isDirectory) {
      const reader = x.createReader();
      for (let some; (some = await ask((ok, no) => reader.readEntries(ok, no))).length;) for (const e of some) await walk(e); // przeglądarka daje je po sto
    }
  };
  // Zebrane od razu, bo po pierwszym await przeglądarka czyści listę.
  for (const x of [...data.items].filter((i) => i.kind === 'file').map((i) => i.webkitGetAsEntry?.() || i.getAsFile())) await walk(x);
  return out;
}
