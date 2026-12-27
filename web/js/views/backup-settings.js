// Ustawienia → System → „Kopia zapasowa” (docs/API.md, /api/settings/backup).
import { req } from '../api.js';
import { h, fmtAgo, fmtDate, fmtSize } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { openModal } from '../components/modal.js';
import { bindForm, currentPassword, required } from '../components/form.js';
import { session } from '../session.js';

const URL_ = '/api/settings/backup';
const KINDS = { manual: 'Ręczna', nightly: 'Nocna', before_restore: 'Sprzed przywrócenia' };
const SHOWN = 6;
const POLL_MS = 2000, GIVE_UP_MS = 5 * 60e3;
const send = (path, method, body) => req(URL_ + path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
const sentence = (s) => `${s.replace(/\.$/, '')}.`;

export function backupSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  let all = false; // rozwinięta lista

  const load = async () => { const s = await req(URL_, { signal }); if (!signal.aborted) draw(s); };
  const lost = (e) => { if (signal.aborted || e.name === 'AbortError') return true; if (e.status === 401) { onUnauthorized(); return true; } return false; };

  function draw(s) {
    const err = h('p.field-error', { role: 'alert', testid: 'backup-error' });
    const create = h('button.btn.primary', { type: 'button', testid: 'backup-create' }, icon('plus'), 'Utwórz kopię teraz');
    const file = h('input', { type: 'file', accept: '.zip,application/zip', hidden: true, testid: 'backup-file', 'aria-label': 'Plik kopii zapasowej', tabindex: '-1' });
    const upload = h('button.btn', { type: 'button', testid: 'backup-upload' }, icon('folderOpen'), 'Przywróć z pliku');
    const work = h('p.muted', { role: 'status', testid: 'backup-work' });

    /** Długie działanie: przyciski czekają, a wynik albo błąd zostaje pod nimi. */
    async function during(btn, text, run) {
      create.disabled = upload.disabled = true;
      err.textContent = '';
      work.textContent = text;
      try { await run(); } catch (e) { if (!lost(e)) err.textContent = sentence(e.message); } finally {
        create.disabled = upload.disabled = false;
        work.textContent = '';
        if (btn.isConnected && document.activeElement === document.body) btn.focus();
      }
    }
    create.addEventListener('click', () => during(create, 'Tworzę kopię…', async () => {
      try {
        const next = await send('', 'POST');
        if (signal.aborted) return;
        draw(next);
        toast('Kopia gotowa', { type: 'ok' });
        body.querySelector('[data-testid="backup-create"]').focus();
      } catch (e) {
        if (e.status === 500) load().catch(() => {}); // powód jest też w stanie karty
        throw e;
      }
    }));
    upload.addEventListener('click', () => file.click());
    file.addEventListener('change', () => {
      const picked = file.files[0];
      file.value = ''; // ten sam plik da się wybrać ponownie
      if (picked) during(upload, 'Wysyłam i sprawdzam plik…', async () => {
        let info;
        try { info = await req(`${URL_}/upload`, { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: picked }); } catch (e) {
          if (e.status === 413) e.message = 'Plik jest za duży: dla Melodexa, dla dysku serwera albo dla pośrednika, np. Cloudflare';
          throw e;
        }
        if (!signal.aborted) restoreDialog('upload', info.created_at, [h('p.muted', { text: `Plik: ${picked.name} (${fmtSize(picked.size)}), Melodex ${info.version}` })]);
      });
    });

    const shown = all ? s.items : s.items.slice(0, SHOWN);
    const more = s.items.length > shown.length
      ? h('button.btn.ghost', { type: 'button', testid: 'backup-more', text: `Pokaż wszystkie (${s.items.length})`, on: { click: () => { all = true; draw(s); body.querySelectorAll('.backup-list button')[SHOWN * 3]?.focus(); } } }) : null;
    body.replaceChildren(...[
      state(s), s.restore && restored(s.restore),
      h('div.set-actions', create, upload, file), work, err,
      s.items.length ? h('ul.backup-list', { testid: 'backup-list' }, shown.map(row)) : null, more,
      nightly(s),
    ].filter(Boolean));
  }

  const state = (s) => h('div.scan-box', { testid: 'backup-state' },
    h('p', { text: s.last ? `Ostatnia kopia: ${fmtAgo(s.last.created_at)} (${fmtDate(s.last.created_at, true)}).` : 'Nie ma jeszcze żadnej kopii.' }),
    s.error ? h('p.field-error', { testid: 'backup-failed', text: `Ostatnia próba się nie udała (${fmtDate(s.error.at, true)}): ${sentence(s.error.message)}` }) : null);

  const restored = (r) => (r.ok
    ? h('p.note', { testid: 'backup-restored' }, icon('check'), h('span', { text: `Przywrócono kopię z ${fmtDate(r.created_at, true)}. Poprzedni stan jest na liście jako „Sprzed przywrócenia”.` }))
    : h('p.note.warn', { testid: 'backup-restored' }, icon('error'), h('span', { text: `Nie udało się przywrócić kopii z ${fmtDate(r.created_at, true)}. ${r.error}` })));

  function row(x) {
    const date = fmtDate(x.created_at, true);
    const btn = (testid, label, ic, run) => h('button.btn.sm', { type: 'button', testid, 'aria-label': `${label} kopię z ${date}`, on: { click: run } }, icon(ic), label);
    return h('li', { testid: 'backup-row' },
      h('div.backup-what', h('b', { text: date }), h('span.muted', { text: `${KINDS[x.kind] || x.kind}, ${fmtSize(x.size)}` })),
      h('div.backup-actions', btn('backup-download', 'Pobierz', 'download', () => downloadDialog(x, date)),
        btn('backup-restore', 'Przywróć', 'refresh', () => restoreDialog(x.name, x.created_at)),
        btn('backup-delete', 'Usuń', 'trash', () => deleteDialog(x, date))));
  }

  function nightly(s) {
    const on = h('input', { type: 'checkbox', id: 'backup-enabled', testid: 'backup-enabled', checked: s.enabled });
    const at = h('input.field', { type: 'time', id: 'backup-at', testid: 'backup-at', value: s.at, required: true });
    const keep = h('input.field', { type: 'number', id: 'backup-keep', testid: 'backup-keep', min: '1', max: String(s.max_keep), step: '1', inputmode: 'numeric', value: String(s.keep), 'aria-describedby': 'backup-keep-hint' });
    const save = h('button.btn', { type: 'submit', testid: 'backup-save' }, icon('check'), 'Zapisz');
    const sync = () => { at.disabled = keep.disabled = !on.checked; };
    on.addEventListener('change', sync);
    sync();
    const form = h('form', { testid: 'backup-form', novalidate: true }, h('h3.set-h3', { text: 'Kopia nocna' }),
      h('label.check-row', on, h('span', h('b', { text: 'Twórz kopię co noc' }),
        h('span.muted', { text: 'Gdy serwer jest wtedy wyłączony, kopia powstanie zaraz po jego włączeniu.' }))),
      h('div.set-grid',
        h('div.set-field', h('label.label', { for: 'backup-at', text: 'Godzina (czas serwera)' }), at),
        h('div.set-field', h('label.label', { for: 'backup-keep', text: 'Ile nocnych kopii trzymać' }), keep,
          h('p.muted', { id: 'backup-keep-hint', text: `Starsze nocne znikają same. Ręcznych może być ${s.max_manual} i usuwasz je samodzielnie.` }))),
      h('div.set-actions', save));
    bindForm(form, save, {
      send: async () => {
        const n = Number(keep.value);
        if (!/^\d\d:\d\d$/.test(at.value)) { at.focus(); throw new Error('Podaj godzinę.'); }
        if (!Number.isInteger(n) || n < 1 || n > s.max_keep) { keep.focus(); throw new Error(`Podaj liczbę kopii od 1 do ${s.max_keep}.`); }
        try {
          const next = await send('', 'PUT', { enabled: on.checked, at: at.value, keep: n });
          if (signal.aborted) return;
          draw(next);
          toast(next.enabled ? 'Zapisano. Kopia będzie powstawać co noc.' : 'Kopia nocna wyłączona', { type: 'ok' });
          body.querySelector('[data-testid="backup-save"]').focus();
        } catch (e) { if (!lost(e)) throw e; }
      },
    });
    return form;
  }

  // ---------- okna z hasłem ----------
  /** Hasło idzie w treści żądania. `run(hasło, okno)` rzuca wyjątek przy niepowodzeniu; okno zostaje wtedy otwarte. */
  function passwordDialog({ title, testid, info, label, ic, danger = false, run }) {
    const pass = currentPassword('backup-password', 'Twoje hasło');
    const submit = h(`button.btn${danger ? '.danger' : '.primary'}`, { type: 'submit', testid: `${testid}-submit` }, icon(ic), label);
    const cancel = h('button.btn.ghost', { type: 'button', text: 'Anuluj', on: { click: () => m.close() } });
    const form = h('form.dialog-form', { testid: `${testid}-form`, novalidate: true }, info,
      h('input', { type: 'text', name: 'username', autocomplete: 'username', value: session.user?.email || '', hidden: true }), pass.el, h('div.actions-inline', submit, cancel));
    const actions = form.lastElementChild;
    const m = openModal({ title, body: form, testid });
    signal.addEventListener('abort', () => m.close(), { once: true });
    bindForm(form, submit, {
      check: () => [required(pass, 'Wpisz swoje hasło.')],
      send: async () => {
        try { await run(pass.value, m); } catch (e) {
          if (e.status === 401) { m.close(); lost(e); return; }
          if (!m.el.isConnected) { if (!signal.aborted) toast(e.message, { type: 'error', timeout: 6000 }); return; }
          throw e;
        }
      },
      onError: (e) => (e.status === 403 ? [pass, e.message] : null),
    });
    actions.before(form.querySelector(`[data-testid="${testid}-form-error"]`)); // błąd nad przyciskami, nie między nimi
    pass.input.focus();
  }

  const downloadDialog = (x, date) => passwordDialog({
    title: 'Pobierz kopię', testid: 'backup-download-dialog', label: 'Pobierz', ic: 'download',
    info: [h('p', { text: `Kopia z ${date}, ${fmtSize(x.size)}.` }),
      h('p.note.warn', icon('lock'), h('span', { text: 'W pliku są e-maile, zaszyfrowane hasła wszystkich kont i dane do poczty. Trzymaj go w bezpiecznym miejscu i nikomu nie wysyłaj.' }))],
    run: async (password, m) => {
      const { url } = await send(`/${x.name}/link`, 'POST', { password });
      m.close();
      const a = h('a', { href: url, download: x.name, rel: 'noopener', hidden: true });
      document.body.append(a);
      a.click();
      a.remove();
      toast('Pobieranie rozpoczęte', { type: 'ok' });
    },
  });

  const deleteDialog = (x, date) => passwordDialog({
    title: 'Usunąć kopię?', testid: 'backup-delete-dialog', label: 'Usuń', ic: 'trash', danger: true,
    info: [h('p', { text: `Kopia z ${date} zniknie na stałe.` })],
    run: async (password, m) => {
      const next = await send(`/${x.name}/delete`, 'POST', { password });
      m.close();
      if (signal.aborted) return;
      draw(next);
      toast('Usunięto kopię', { type: 'ok' });
      body.querySelector('[data-testid="backup-create"]').focus();
    },
  });

  function restoreDialog(name, created, extra = []) {
    const date = fmtDate(created, true);
    passwordDialog({
      title: 'Przywrócić kopię?', testid: 'backup-restore-dialog', label: 'Przywróć', ic: 'refresh', danger: true,
      info: [h('p', { text: `Konta, listy, liczniki i ustawienia wrócą do stanu z ${date}. Wszystko, co zmieniło się później, zniknie ze strony.` }), ...extra,
        h('ul.backup-points',
          h('li', { text: 'Obecny stan zapisze się najpierw jako osobna kopia „Sprzed przywrócenia”.' }),
          h('li', { text: 'Strona przez chwilę nie będzie działać, a wszyscy zostaną wylogowani.' }),
          h('li', h('b', { text: `Zalogujesz się e-mailem i hasłem, które obowiązywały ${date}.` }))),
        h('p.muted', { text: 'Przywracaj tylko pliki, które pochodzą z Twojego Melodexa.' })],
      run: async (password, m) => {
        await send(`/${name}/restore`, 'POST', { password });
        m.close();
        waitDialog(date);
      },
    });
  }

  /** Usługa startuje od nowa. 401 = działa już baza z kopii (stare sesje przepadły); działająca sesja = wrócił poprzedni stan. */
  function waitDialog(date) {
    const text = h('div', { role: 'status', testid: 'backup-wait-text' }, spinner('Przywracam kopię. To może potrwać kilka minut…'));
    const foot = h('div.actions-inline');
    const started = Date.now();
    let timer = 0, done = false;
    const m = openModal({ title: 'Przywracanie kopii', testid: 'backup-wait', body: [text, foot], onClose: () => { if (done) location.reload(); } });
    const end = (kids, label) => {
      const ok = h('button.btn.primary', { type: 'button', testid: 'backup-wait-ok', text: label, on: { click: () => m.close() } });
      text.replaceChildren(...kids);
      foot.replaceChildren(ok);
      if (m.el.isConnected) ok.focus();
    };
    const poll = async () => {
      let s = null;
      try { s = await req(URL_); } catch (e) {
        if (e.status === 401) {
          done = true;
          session.expire();
          if (!m.el.isConnected) { location.reload(); return; }
          end([h('p', h('b', { text: 'Kopia została przywrócona.' })), h('p', { text: `Zaloguj się e-mailem i hasłem, które obowiązywały ${date}.` })], 'Przejdź do logowania');
          return;
        }
      }
      if (s && !s.restoring) {
        end([h('p.field-error', { role: 'alert', text: s.restore?.error || 'Kopia nie została przywrócona. Konta, listy i ustawienia są bez zmian.' })], 'Zamknij');
        if (!signal.aborted) draw(s);
        return;
      }
      if (Date.now() - started > GIVE_UP_MS) {
        end([h('p.field-error', { role: 'alert', text: 'Melodex nie odpowiada od kilku minut. Odśwież stronę za chwilę, a jeśli to nie pomoże, uruchom ponownie kontener. Poprzedni stan jest zachowany.' })], 'Zamknij');
        return;
      }
      timer = setTimeout(poll, POLL_MS);
    };
    clearTimeout(timer);
    timer = setTimeout(poll, POLL_MS);
  }

  load().catch((e) => { if (!lost(e)) body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); });
  return h('section.card-panel', { testid: 'settings-backup' }, h('h2', { text: 'Kopia zapasowa' }),
    h('p.muted', { text: 'Konta, hasła, zdjęcia profilowe, listy, ulubione, oceny, liczniki, teksty piosenek, poprawione opisy z okładkami i ustawienia w jednym pliku.' }),
    h('p.muted', { text: 'Bez muzyki, dem, plików zmienionych tonacji i ścieżek z separacji: muzyka zostaje w swoich folderach, a resztę Melodex przygotuje ponownie.' }),
    h('p.note.warn', { testid: 'backup-disk' }, icon('info'), h('span', { text: 'Kopie leżą na tym samym dysku co Melodex, więc przy awarii dysku przepadną razem z nim. Pobierz kopię i trzymaj ją na innym urządzeniu.' })),
    body);
}
