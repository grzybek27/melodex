// Ustawienia: logowanie administratora, foldery biblioteki (przeglądarka folderów), skanowanie, wylogowanie.
// Nową kartę dopisz do kategorii w settingsShell(), a jej pola do settings-index.js (wyszukiwarka).
import { api, ApiError } from '../api.js';
import { h, fmtNum, fmtDate, fmtAgo, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { openModal } from '../components/modal.js';
import { spinner, emptyState } from '../components/ui.js';
import { onScan, refreshScan, expectScan } from '../components/scan.js';
import { render } from '../router.js';
import { dashboardSettings } from './dashboard.js';
import { pitchSettings } from './pitch-settings.js';
import { uploadSettings } from './upload-settings.js';
import { keysSettings } from './keys-settings.js';
import { qualitySettings } from './quality-settings.js';
import { labelsSettings } from './labels-settings.js';
import { artistMergesSettings } from './artist-merges-settings.js';
import { stemsCards } from './stems-control.js';
import { queueSettings } from './stems-queue.js';
import { lyricsSettings } from './lyrics-asr.js';
import { processingSettings } from './processing-settings.js';
import { demoSettings } from './demo-settings.js';
import { demoVersionsSettings } from './demo-versions-settings.js';
import { bpmSettings } from './bpm-settings.js';
import { contentSettings } from './content-settings.js';
import { reviewSettings } from './review-settings.js';
import { wordsSettings } from './words-settings.js';
import { editsSettings } from './edits-settings.js';
import { filesSettings } from './files-settings.js';
import { filenamesSettings } from './filenames-settings.js';
import { tidySettings } from './tidy-settings.js';
import { genreSettings } from './genre-settings.js';
import { gapsSettings } from './gaps-settings.js';
import { albumsSettings } from './albums-settings.js';
import { visibilitySettings } from './visibility-settings.js';
import { navidromeSettings } from './navidrome-settings.js';
import { statsSettings } from './stats-settings.js';
import { claimCard } from './auth.js';
import { usersSettings } from './users.js';
import { commentsSettings } from './comments-settings.js';
import { requestsSettings } from './requests-settings.js';
import { mailSettings } from './mail-settings.js';
import { messagesSettings } from './messages-settings.js';
import { inboxSettings, digestSettings } from './inbox-settings.js';
import { updateSettings } from './update-settings.js';
import { backupSettings } from './backup-settings.js';
import { brandSettings } from './brand-settings.js';
import { personalSettings } from './personal-settings.js';
import { packsSettings } from './packs-settings.js';
import { pagesSettings } from './pages-settings.js';
import { liveSettings } from './live-settings.js';
import { listTrashSettings } from './list-trash-settings.js';
import { watchSettings } from './watch-settings.js';
import { trackLinksSettings } from './track-links-settings.js';
import { journalSettings } from './journal-settings.js';
import { homeSettings } from './home-settings.js';
import { linkPreviewSettings } from './link-preview-settings.js';
import { trackPageSettings } from './track-page-settings.js';
import { serverStatus } from './server-status.js';
import { noticesSettings } from './notices-settings.js';
import { loginHref } from '../components/track-actions.js';
import { session } from '../session.js';
import { settingsShell } from './settings-shell.js';
import { createEta, withEta } from '../eta.js';

const INTERVALS = [
  [0, 'Wyłączone'], [15, 'Co 15 minut'], [30, 'Co 30 minut'], [60, 'Co godzinę'], [360, 'Co 6 godzin'], [1440, 'Raz dziennie'],
];

export async function settingsView(root, { signal, params }) {
  root.append(h('div.page-head', h('div', h('h1', { text: 'Ustawienia' }), h('div.sub', { text: 'Biblioteka, dźwięk, statystyki, użytkownicy i konto administratora.' }))));
  if (session.setup === 'claim') { root.append(claimCard(render)); return; }
  if (!session.isAdmin) {
    root.append(emptyState('lock', 'Tylko dla administratora', session.user ? 'Twoje konto nie ma dostępu do ustawień.' : 'Zaloguj się kontem administratora.',
      session.desk ? h('a.btn.primary', { href: '#/obsluga', testid: 'settings-desk', text: 'Przejdź do obsługi' }) : session.user ? null : h('a.btn.primary', { href: loginHref(), testid: 'settings-login', text: 'Zaloguj się' })));
    return;
  }
  return adminPanel(root, signal, params.cat);
}

// ---------- panel administratora ----------
async function adminPanel(root, signal, cat) {
  const [settings, health] = await Promise.all([api.settings(), api.health().catch(() => null)]);
  let dirs = [...settings.library_dirs];
  let interval = settings.scan_interval;
  const roots = settings.allowed_roots || [];
  const dirty = () => JSON.stringify(dirs) !== JSON.stringify(settings.library_dirs) || interval !== settings.scan_interval;

  // --- Biblioteka ---
  const dirList = h('ul.dir-list', { testid: 'library-dirs' });
  const dirErr = h('p.field-error', { role: 'alert', testid: 'dirs-error' });
  const uploadsOff = h('p.note.warn', { testid: 'library-uploads-off', hidden: true }, icon('error'), h('span', { text: 'Usuwasz folder na wgrane utwory. Po zapisaniu znikną one ze sklepu, a wgrywanie się wyłączy. Pliki zostaną na dysku.' }));
  const addBtn = h('button.btn', { type: 'button', testid: 'add-folder' }, icon('plus'), 'Dodaj folder');
  addBtn.addEventListener('click', () => folderPicker(roots, (p) => {
    if (dirs.includes(p)) { toast('Ten folder już jest na liście'); return; }
    dirs.push(p);
    dirErr.textContent = '';
    drawDirs();
  }));
  function drawDirs() {
    dirList.replaceChildren(...(dirs.length ? dirs.map((d) => {
      const rm = h('button.icon-btn.sm', { type: 'button', 'aria-label': `Usuń folder ${d}`, title: 'Usuń z biblioteki', testid: 'remove-folder' }, icon('trash'));
      rm.addEventListener('click', () => { dirs = dirs.filter((x) => x !== d); drawDirs(); });
      const uploaded = d === settings.uploads_folder && h('span.muted', { testid: 'library-uploads', text: 'Tu trafiają utwory wgrane przez stronę' });
      return h('li.dir-item', icon('folder'), h('div.dir-text', h('code', { text: d }), uploaded), rm);
    }) : [h('li.dir-empty', { text: 'Brak folderów — biblioteka będzie pusta. Dodaj co najmniej jeden folder.' })]));
    uploadsOff.hidden = !settings.uploads_folder || dirs.includes(settings.uploads_folder);
    sync();
  }

  // --- Skanowanie ---
  const select = h('select.field', { id: 'scan-interval', testid: 'scan-interval' },
    INTERVALS.map(([v, l]) => h('option', { value: String(v), text: l, selected: v === interval })));
  if (!INTERVALS.some(([v]) => v === interval)) select.prepend(h('option', { value: String(interval), text: `Co ${interval} min`, selected: true }));
  const intErr = h('p.field-error', { role: 'alert' });
  select.addEventListener('change', () => { interval = Number(select.value); intErr.textContent = ''; sync(); });

  const scanBtn = h('button.btn', { type: 'button', testid: 'scan-now' }, icon('refresh'), 'Skanuj teraz');
  const bar = h('div.progress', { role: 'progressbar', 'aria-label': 'Postęp skanowania', 'aria-valuemin': '0' }, h('i', { style: { width: '0%' } }));
  const scanText = h('div.scan-text', { testid: 'scan-status', 'aria-live': 'polite' });
  const scanSummary = h('div.scan-summary');
  scanBtn.addEventListener('click', async () => {
    scanBtn.disabled = true;
    try {
      await api.startScan();
      toast('Rozpoczęto skanowanie biblioteki');
      expectScan();
    } catch (e) {
      if (e.status === 409) { toast('Skanowanie już trwa'); expectScan(); }
      else if (e.status === 401) { toast('Sesja wygasła — zaloguj się ponownie', { type: 'error' }); render(); }
      else { toastError(e, 'Nie udało się uruchomić skanowania'); scanBtn.disabled = false; }
    }
  });
  const eta = createEta();
  const unsub = onScan((s) => {
    const left = eta(s.running && s.total ? s.processed / s.total : 0);
    const pct = s.total ? Math.round((s.processed / s.total) * 100) : 0;
    bar.hidden = !s.running;
    bar.classList.toggle('indeterminate', s.running && !s.total);
    bar.firstChild.style.width = `${pct}%`;
    bar.setAttribute('aria-valuenow', String(pct));
    scanBtn.disabled = !!s.running;
    if (s.error && !s.running) scanText.textContent = `Nie można odczytać stanu skanowania: ${s.error}`;
    else if (s.running) scanText.textContent = s.total ? withEta(`Skanowanie… ${fmtNum(s.processed)} z ${fmtNum(s.total)} plików (${pct}%)`, left) : 'Skanowanie… liczenie plików';
    else scanText.textContent = s.last_scan ? `Ostatnie skanowanie: ${fmtDate(s.last_scan, true)} (${fmtAgo(s.last_scan)})` : 'Biblioteka nie była jeszcze skanowana.';
    scanSummary.replaceChildren(...(!s.running && s.last_scan ? [
      stat('Z tekstem piosenki', s.with_lyrics), stat('Dodane', s.added), stat('Zaktualizowane', s.updated), stat('Usunięte', s.removed), s.errors ? stat('Błędy', s.errors, true) : null,
    ].filter(Boolean) : []));
    if (s.last_error && !s.running) scanSummary.append(h('p.field-error', { text: `Ostatni błąd: ${s.last_error}` }));
  });
  refreshScan();

  // --- Zapis ---
  const saveBtn = h('button.btn.primary', { type: 'button', testid: 'settings-save' }, icon('check'), 'Zapisz zmiany');
  const resetBtn = h('button.btn.ghost', { type: 'button', text: 'Odrzuć zmiany' });
  const saveBar = h('div.save-bar', h('span', { text: 'Masz niezapisane zmiany.' }), resetBtn, saveBtn);
  function sync() { saveBar.hidden = !dirty(); shell.setUnsaved(dirty()); }
  resetBtn.addEventListener('click', () => { dirs = [...settings.library_dirs]; interval = settings.scan_interval; select.value = String(interval); dirErr.textContent = intErr.textContent = ''; drawDirs(); });
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    dirErr.textContent = intErr.textContent = '';
    try {
      const out = await api.saveSettings({ library_dirs: dirs, scan_interval: interval });
      Object.assign(settings, out);
      dirs = [...out.library_dirs];
      interval = out.scan_interval;
      drawDirs();
      upload.reload();
      api.invalidate();
      toast('Zapisano ustawienia — trwa ponowne skanowanie', { type: 'ok' });
      expectScan();
    } catch (e) {
      if (e.status === 422) {
        (/interwał/i.test(e.message) ? intErr : dirErr).textContent = e.message;
      } else if (e.status === 401) {
        toast('Sesja wygasła — zaloguj się ponownie', { type: 'error' });
        render();
      } else toastError(e, 'Nie udało się zapisać');
    } finally { saveBtn.disabled = false; }
  });

  const logoutBtn = h('button.btn', { type: 'button', testid: 'logout' }, icon('logout'), 'Wyloguj');
  logoutBtn.addEventListener('click', async () => {
    try { await session.logout(); toast('Wylogowano'); render(); } catch (e) { toastError(e); }
  });

  const expired = () => { session.expire(); toast('Sesja wygasła — zaloguj się ponownie', { type: 'error' }); render(); };
  const upload = uploadSettings(signal, expired, { pickFolder: (onPick) => folderPicker(roots, onPick, 'Wybierz folder na wgrane utwory'), foldersChanged: async () => {
    const out = await api.settings().catch(() => settings); // nowy folder dochodzi do listy, a niezapisane zmiany zostają
    dirs.push(...out.library_dirs.filter((d) => !settings.library_dirs.includes(d) && !dirs.includes(d)));
    Object.assign(settings, out);
    drawDirs();
  } });
  const library = [
    h('section.card-panel', { testid: 'settings-library' },
      h('div.panel-head', h('div', h('h2', { text: 'Foldery biblioteki' }),
        h('p.muted', { text: health ? `W bibliotece: ${nTracks(health.tracks)}` : '' })), addBtn),
      dirList, uploadsOff, dirErr,
      h('p.note', icon('info'), h('span', { text: 'Foldery z hosta Proxmox montuje skrypt instalacyjny (uruchom go ponownie na hoście i wybierz »Zmień folder biblioteki«). Tutaj wybierasz spośród folderów widocznych w kontenerze.' }))),
    upload.el,
    h('section.card-panel', { testid: 'settings-scan' },
      h('div.panel-head', h('div', h('h2', { text: 'Skanowanie' }), h('p.muted', { text: 'Melodex wykrywa nowe, zmienione i usunięte pliki.' })), scanBtn),
      h('label.label', { for: 'scan-interval', text: 'Automatyczne skanowanie' }), select, intErr,
      h('div.scan-box', scanText, bar, scanSummary),
      h('p.note', { testid: 'lyrics-note', tabindex: '-1' }, icon('info'), h('span', { text: 'Aby szukać po słowach piosenki, połóż obok utworu plik .lrc lub .txt o tej samej nazwie i uruchom skanowanie. Tekst możesz też wkleić na stronie utworu, w części „Tekst piosenki”.' }))),
    ...(session.features.has('navidrome') ? [navidromeSettings(signal, expired)] : []),
    visibilitySettings(signal, expired),
    editsSettings(signal, expired),
    labelsSettings(signal, expired),
    artistMergesSettings(signal, expired),
    tidySettings(signal, expired),
    genreSettings(signal, expired),
    gapsSettings(signal, expired),
    albumsSettings(signal, expired),
    filesSettings(signal, expired, (onPick) => folderPicker(roots, onPick, 'Wybierz folder na kosz')),
    filenamesSettings(signal, expired),
    qualitySettings(signal, expired), // na końcu: lista wczytuje się później i zsunęłaby kartę pod sobą
    saveBar,
  ];
  const shell = settingsShell({
    pulpit: [dashboardSettings(signal, expired, (target) => shell.reveal(target))],
    biblioteka: library,
    dzwiek: [...processingSettings(signal, expired, (target) => shell.reveal(target)), demoSettings(signal, expired), demoVersionsSettings(signal, expired), pitchSettings(signal, expired, (onPick) => folderPicker(roots, onPick, 'Wybierz folder na pliki tonacji')), lyricsSettings(signal, expired), ...(session.features.has('content') ? [contentSettings(signal, expired), reviewSettings(signal, expired), wordsSettings(signal, expired)] : []), ...(session.features.has('bpm') ? [bpmSettings(signal, expired)] : [])],
    separacja: stemsCards(signal, expired),
    kolejka: queueSettings(signal, expired),
    tonacje: [keysSettings(signal, expired)],
    statystyki: statsSettings(signal, expired),
    zgloszenia: session.features.has('ratings') ? requestsSettings(signal, expired) : [], // jak komentarze: karta zostaje po wyłączeniu
    wiadomosci: messagesSettings(signal, expired, (target) => shell.reveal(target)),
    uzytkownicy: usersSettings(signal, expired),
    sklep: [brandSettings(signal, expired), ...homeSettings(signal, expired), linkPreviewSettings(signal, expired, (target) => shell.reveal(target)), trackPageSettings(signal, expired), packsSettings(signal, expired), pagesSettings(signal, expired)],
    klienci: [personalSettings(signal, expired), liveSettings(signal, expired), listTrashSettings(signal, expired), watchSettings(signal, expired), trackLinksSettings(signal, expired)],
    system: [serverStatus(signal, expired, (target) => shell.reveal(target)), ...(session.features.has('mail') ? [noticesSettings(signal, expired, (target) => shell.reveal(target))] : []), updateSettings(signal, expired), backupSettings(signal, expired), journalSettings(signal, expired)],
    konto: [
      ...(session.features.has('ratings') ? [commentsSettings(signal, expired)] : []), // razem z ocenami, bo wyłączone komentarze znikają z listy funkcji
      ...(session.features.has('mail') ? [mailSettings(signal, expired), inboxSettings(signal, expired), digestSettings(signal, expired, (target) => shell.reveal(target))] : []),
      h('section.card-panel.row', { testid: 'settings-account' },
        h('div', h('h2', { text: 'Administrator' }), h('p.muted', { text: `Zalogowano. Wersja serwera: ${health?.version || '—'}` })), logoutBtn),
    ],
  }, cat);
  root.append(shell.el);
  drawDirs();
  const drawAlert = () => shell.setAlert(session.alert);
  session.addEventListener('alert', drawAlert);
  drawAlert();
  return Object.assign(() => { unsub(); session.removeEventListener('alert', drawAlert); }, { update: shell.update });
}

const stat = (label, n, warn = false) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: fmtNum(n) }), h('span', { text: label }));

// ---------- przeglądarka folderów (modal) ----------
function folderPicker(roots, onPick, title = 'Wybierz folder z muzyką') {
  let cur = null; // null = lista dozwolonych lokalizacji
  const crumbs = h('nav.crumbs', { 'aria-label': 'Ścieżka' });
  const list = h('ul.fs-list', { testid: 'fs-list' });
  const err = h('p.field-error', { role: 'alert' });
  const pick = h('button.btn.primary', { type: 'button', testid: 'fs-pick', disabled: true }, icon('check'), 'Wybierz ten folder');
  const cancel = h('button.btn.ghost', { type: 'button', text: 'Anuluj' });
  const m = openModal({ title, body: [crumbs, list, err], footer: [cancel, pick], testid: 'folder-picker', wide: true });
  cancel.addEventListener('click', () => m.close());
  pick.addEventListener('click', () => { if (cur) { onPick(cur); m.close(); } });

  async function go(path) {
    err.textContent = '';
    list.replaceChildren(h('li', spinner('Wczytywanie folderów…')));
    try {
      const r = await api.fs(path);
      cur = r.path;
      pick.disabled = !cur;
      drawCrumbs(r.path);
      list.replaceChildren();
      if (r.parent) list.append(fsItem('..', r.parent, 'Folder nadrzędny', 'chevronLeft'));
      if (!r.dirs.length) list.append(h('li.dir-empty', { text: cur ? 'Brak podfolderów. Możesz wybrać ten folder.' : 'Brak dostępnych lokalizacji w kontenerze.' }));
      for (const d of r.dirs) list.append(fsItem(d.name, d.path));
      list.querySelector('button')?.focus();
    } catch (e) {
      list.replaceChildren();
      err.textContent = e instanceof ApiError && e.status === 401 ? 'Sesja wygasła — zaloguj się ponownie.' : e.message;
    }
  }
  function fsItem(name, path, label, ic = 'folder') {
    return h('li', h('button.fs-item', { type: 'button', testid: 'fs-item', 'aria-label': label || `Otwórz ${name}`, on: { click: () => go(path) } },
      icon(ic), h('span', { text: name }), ic === 'folder' ? icon('chevronRight') : null));
  }
  function drawCrumbs(path) {
    const parts = [h('button.crumb', { type: 'button', text: 'Lokalizacje', on: { click: () => go(null) } })];
    if (path) {
      const root = [...roots].sort((a, b) => b.length - a.length).find((r) => path === r || path.startsWith(r.endsWith('/') ? r : r + '/')) || '/';
      parts.push(h('button.crumb', { type: 'button', text: root, on: { click: () => go(root) } }));
      let acc = root;
      for (const seg of path.slice(root.length).split('/').filter(Boolean)) {
        acc = acc.endsWith('/') ? acc + seg : `${acc}/${seg}`;
        const target = acc;
        parts.push(h('button.crumb', { type: 'button', text: seg, on: { click: () => go(target) } }));
      }
    }
    crumbs.replaceChildren(...parts.flatMap((p, i) => (i ? [h('span.crumb-sep', { 'aria-hidden': 'true', text: '/' }), p] : [p])));
    crumbs.lastElementChild?.setAttribute('aria-current', 'location');
  }
  go(null);
}
