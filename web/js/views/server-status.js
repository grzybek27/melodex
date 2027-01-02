// Ustawienia → System → „Stan serwera”: czy wszystko działa, a jeśli nie, co z tym zrobić (docs/API.md, /api/settings/status).
import { api } from '../api.js';
import { h, fmtNum, fmtAgo, fmtDate, fmtLong, fmtSize, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { session } from '../session.js';

const POLL_MS = 10000;
const NONE = 'brak danych';
const FOLDERS = { ok: 'dostępny', empty: 'pusty', missing: 'nie istnieje', unreadable: 'nie daje się odczytać', timeout: 'nie odpowiada' };
const STEMS = { online: 'działa', offline: 'nie odpowiada', not_installed: 'niepodłączony' };

const size = (n) => (n == null ? NONE : fmtSize(n));
const ago = (iso) => (iso ? fmtAgo(iso) : 'jeszcze nie było');
const tile = (id, label, value, warn = false) => h('div.scan-stat', { testid: `status-${id}`, class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));
const group = (title, id, ...kids) => [h('h3.set-h3', { text: title }), h('div.scan-summary', { testid: `status-${id}-tiles` }, kids)];

/** `open(target)` prowadzi do ustawienia o tym `target` (settings-index.js). */
export function serverStatus(signal, onUnauthorized, open) {
  const head = h('div', { testid: 'status-summary', role: 'status' });
  const data = h('div');
  const logTitle = h('summary', { testid: 'status-log-toggle' });
  const logBody = h('div');
  const log = h('details.missing.status-log', { testid: 'status-log' }, logTitle, logBody);
  const body = h('div', spinner('Sprawdzanie serwera…'));
  const root = h('section.card-panel', { testid: 'settings-status' }, h('h2', { text: 'Stan serwera' }),
    h('p.muted', { text: 'Miejsce, pamięć, foldery z muzyką i praca w tle w jednym miejscu.' }), body);
  let timer = 0, visible = false, busy = false, drawn = null;

  function drawHead(problems) {
    const mark = JSON.stringify(problems);
    if (mark === drawn) return; // bez ponownego ogłaszania i bez zabierania fokusu z przycisku
    drawn = mark;
    if (!problems.length) { head.replaceChildren(h('p.note', { testid: 'status-ok' }, icon('check'), h('span', { text: 'Wszystko działa.' }))); return; }
    head.replaceChildren(h('ul.queue-list', { 'aria-label': 'Problemy' }, problems.map((p) => h('li.queue-row.failed.status-problem', { testid: `status-problem-${p.id}`, class: p.level === 'error' ? 'serious' : '' },
      icon('error'), h('div.queue-main', h('b', { text: p.title }), h('span.muted', { text: p.hint })),
      p.target ? h('button.icon-btn', { type: 'button', testid: 'status-open', title: 'Przejdź do ustawienia', 'aria-label': `Przejdź do ustawienia: ${p.title}`, on: { click: () => open(p.target) } }, icon('chevronRight')) : null))));
  }

  function drawData(s) {
    const bad = (...ids) => s.problems.some((p) => ids.includes(p.id));
    const { cpu, memory: ram, disk, sizes, database: base, stems, scan, update, queues: q, processing: { run, next } } = s;
    const waiting = [q.lyrics && `teksty: ${fmtNum(q.lyrics)}`, q.pitch && `tonacje: ${fmtNum(q.pitch)}`, q.demo && `dema: ${fmtNum(q.demo)}`].filter(Boolean).join(', ');
    data.replaceChildren(
      ...group('Serwer', 'server',
        tile('version', 'Wersja', s.commit ? `${s.version} (${s.commit})` : s.version),
        tile('uptime', 'Działa bez przerwy', fmtLong(s.uptime)),
        tile('cpu', cpu ? `Procesor (${fmtNum(cpu.cpus)} rdz.)` : 'Procesor', !cpu ? NONE : cpu.percent == null ? 'mierzę…' : `${cpu.percent}%`),
        tile('memory', 'Wolna pamięć', ram ? `${fmtSize(ram.available)} z ${fmtSize(ram.total)}` : NONE, bad('memory'))),
      ...group('Miejsce na dysku', 'disk',
        tile('disk', 'Wolne', disk ? `${fmtSize(disk.free)} z ${fmtSize(disk.total)}` : NONE, bad('disk')),
        tile('used', 'Zajęte', size(disk?.used)),
        tile('demo', 'Dema', size(sizes.demo)),
        tile('pitch', s.pitch_own_disk ? 'Tonacje (na innym dysku)' : 'Tonacje', size(sizes.pitch)),
        tile('covers', 'Okładki', size(sizes.covers)),
        sizes.undo ? tile('undo', 'Cofanie zapisów w plikach', size(sizes.undo)) : null,
        tile('database', 'Baza danych', size(base.bytes)),
        tile('backups', base.backups ? `Kopie bazy (${fmtNum(base.backups)})` : 'Kopie bazy', size(sizes.backups))),
      ...group('Praca', 'work',
        tile('backup', 'Ostatnia kopia bazy', base.backups == null ? NONE : ago(base.last_backup)),
        tile('scan', 'Ostatnie skanowanie', scan.running ? 'trwa' : ago(scan.last_scan), bad('scan')),
        tile('update', 'Ostatnia aktualizacja z panelu', !update ? 'jeszcze nie było' : update.state === 'running' ? 'trwa' : `${update.state === 'error' ? 'nieudana, ' : ''}${fmtAgo(update.at)}`, update?.state === 'error'),
        tile('stems', stems.version ? `Kontener separacji ${stems.version}` : 'Kontener separacji', STEMS[stems.state] || NONE, bad('stems', 'stems_model')),
        stems.state === 'online' ? tile('stems-queue', 'Kolejka kontenera separacji', stems.active ? `pracuje, czeka ${fmtNum(stems.queued)}` : stems.queued ? `czeka ${fmtNum(stems.queued)}` : 'pusta') : null,
        tile('queues', 'Czeka w Melodexie', waiting || 'nic'),
        tile('processing', 'Przygotowywanie na zapas', run ? `trwa, gotowe ${fmtNum(run.done)}${run.failed ? `, nieudane ${fmtNum(run.failed)}` : ''}` : next ? `start ${fmtDate(next, true)}` : 'nie trwa')),
      h('h3.set-h3', { text: 'Foldery z muzyką' }),
      h('ul.dir-list', { testid: 'status-folders' }, s.folders.length
        ? s.folders.map((f) => h('li.dir-item', icon('folder'), h('code', { text: f.path }), h('span', { class: ['missing', 'unreadable', 'timeout'].includes(f.state) ? 'field-error' : 'muted', text: FOLDERS[f.state] || NONE })))
        : h('li.dir-empty', { text: 'Nie wybrano żadnego folderu.' })));
  }

  function drawLog({ errors, warnings, last }) {
    logTitle.textContent = `Błędy i ostrzeżenia usługi z ostatniej doby: ${errors || warnings ? `${plural(errors, 'błąd', 'błędy', 'błędów')}, ${plural(warnings, 'ostrzeżenie', 'ostrzeżenia', 'ostrzeżeń')}` : 'brak'}`;
    logBody.replaceChildren(...(last.length ? [h('ul', last.map((e) => h('li', { class: e.level === 'error' ? 'bad' : '' },
      h('span.muted', { text: `${fmtDate(e.at, true)}, ${e.level === 'error' ? 'błąd' : 'ostrzeżenie'}${e.count > 1 ? `, razem ${fmtNum(e.count)}` : ''}` }), h('span', { text: e.message }))))] : []),
    h('p.hint', { text: 'Liczone od ostatniego uruchomienia usługi. Adresy, e-maile i hasła są usuwane z komunikatów.' }));
  }

  function draw(s) {
    drawHead(s.problems);
    drawData(s);
    drawLog(s.log);
    if (body.firstChild !== head) body.replaceChildren(head, data, log);
    session.setAlert(s.problems.some((p) => p.level === 'error'));
  }

  function failed(e) {
    drawn = null; // po powrocie serwera podsumowanie ma się narysować od nowa
    const note = h('p.note.warn', { testid: 'status-failed' }, icon('error'), h('span', { text: `Nie udało się sprawdzić stanu: ${e.message}. Spróbuję ponownie za chwilę.` }));
    if (body.firstChild === head) head.replaceChildren(note); else body.replaceChildren(note);
  }

  async function load() {
    clearTimeout(timer);
    if (busy || !visible || signal.aborted) return;
    if (!document.hidden) {
      busy = true;
      try { const s = await api.serverStatus(signal); if (!signal.aborted) draw(s); } catch (e) {
        if (signal.aborted) return;
        if (e.status === 401) { onUnauthorized(); return; }
        failed(e);
      } finally { busy = false; }
    }
    clearTimeout(timer);
    if (visible && !signal.aborted) timer = setTimeout(load, POLL_MS);
  }

  // Karta w ukrytej kategorii nie zajmuje miejsca: pytamy serwer tylko wtedy, gdy ją widać.
  const watch = new ResizeObserver(() => {
    const now = root.offsetParent !== null;
    if (now === visible) return;
    visible = now;
    if (visible) load(); else clearTimeout(timer);
  });
  watch.observe(root);
  document.addEventListener('visibilitychange', load);
  signal.addEventListener('abort', () => { clearTimeout(timer); watch.disconnect(); document.removeEventListener('visibilitychange', load); });
  return root;
}
