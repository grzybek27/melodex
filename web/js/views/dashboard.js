// Ustawienia → „Pulpit”: sprawy do załatwienia i skrót tego, co się dzieje (docs/API.md, /api/settings/dashboard).
import { api } from '../api.js';
import { h, fmtNum, fmtAgo, fmtLong, nTracks, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { firstSteps } from './first-steps.js';

const POLL_MS = 10000; // jak spokojna kolejka separacji
/** Rodzaj sprawy: [zdanie, napis na przycisku, kategoria, `target` z settings-index.js]. */
const TODO = {
  folders: [(n) => `Brak dostępu do ${plural(n, 'folderu', 'folderów', 'folderów')} z muzyką.`, 'Sprawdź foldery', 'biblioteka', 'add-folder'],
  scan_errors: [(n) => `${plural(n, 'pliku', 'plików', 'plików')} nie udało się odczytać przy skanowaniu.`, 'Zobacz skanowanie', 'biblioteka', 'scan-now'],
  scan: [() => 'Ostatnie skanowanie biblioteki się nie udało.', 'Zobacz skanowanie', 'biblioteka', 'scan-now'],
  update: [() => 'Ostatnia aktualizacja Melodexa się nie udała.', 'Zobacz przebieg', 'system', 'update-log-toggle'],
  update_stems: [() => 'Ostatnia aktualizacja kontenera separacji się nie udała.', 'Zobacz przebieg', 'system', 'update-log-toggle'],
  queue: [(n) => `${plural(n, 'nieudane zadanie', 'nieudane zadania', 'nieudanych zadań')} w kolejce separacji.`, 'Otwórz kolejkę', 'kolejka', 'queue-retry-all'],
  processing: [(n) => `${plural(n, 'błąd', 'błędy', 'błędów')} w ostatnim przygotowywaniu biblioteki.`, 'Zobacz przygotowywanie', 'dzwiek', 'prepare-now'],
  access: [(n) => `${plural(n, 'osoba prosi', 'osoby proszą', 'osób prosi')} o pełny dostęp.`, 'Odpowiedz', 'uzytkownicy', 'access-requests'],
  ending: [(n) => `${plural(n, 'osobie', 'osobom', 'osobom')} pełny dostęp kończy się w ciągu 7 dni.`, 'Przedłuż', 'uzytkownicy', 'ending-list'],
  sharing: [(n) => `${plural(n, 'konto wygląda na dzielone', 'konta wyglądają na dzielone', 'kont wygląda na dzielone')} z innymi.`, 'Sprawdź konta', 'uzytkownicy', 'sharing-list'],
  support: [(n) => `${plural(n, 'rozmowa z klientem czeka', 'rozmowy z klientami czekają', 'rozmów z klientami czeka')} na odpowiedź.`, 'Odpowiedz', 'wiadomosci', 'support-threads'],
  requests: [(n) => `${plural(n, 'nowe zgłoszenie utworu', 'nowe zgłoszenia utworów', 'nowych zgłoszeń utworów')} do rozpatrzenia.`, 'Otwórz zgłoszenia', 'zgloszenia', 'requests-search'],
  reports: [(n) => `${plural(n, 'utwór ma zgłoszoną pomyłkę', 'utwory mają zgłoszone pomyłki', 'utworów ma zgłoszone pomyłki')}.`, 'Zobacz pomyłki', 'zgloszenia', 'reports-count'],
  visibility: [(n) => `${plural(n, 'nowy utwór czeka', 'nowe utwory czekają', 'nowych utworów czeka')} na pokazanie słuchaczom.`, 'Zobacz utwory', 'biblioteka', 'visibility-count'],
  comments: [(n) => `${plural(n, 'zgłoszony komentarz', 'zgłoszone komentarze', 'zgłoszonych komentarzy')} do sprawdzenia.`, 'Otwórz komentarze', 'konto', 'comments-enabled'],
  mail: [() => 'Poczta nie jest ustawiona, więc nikt nie odzyska hasła samodzielnie.', 'Ustaw pocztę', 'konto', 'mail-host'],
};
const SOURCES = { accounts: 'konta', access: 'prośby o dostęp', ending: 'kończące się dostępy', sharing: 'dzielenie kont', support: 'wiadomości od klientów', library: 'biblioteka', requests: 'zgłoszenia utworów', reports: 'zgłoszone pomyłki', visibility: 'ukryte utwory', comments: 'komentarze', mail: 'poczta', update: 'aktualizacje', update_stems: 'aktualizacje kontenera separacji', queue: 'kolejka separacji', processing: 'przygotowywanie na zapas', server: 'stan serwera', first_steps: 'pierwsze kroki' };

const href = (cat) => `#/settings/${cat}`;
const percent = (done, all) => (all ? Math.floor((done / all) * 100) : 0);
/** Czas serwera „2026-12-27T01:00”, bez przeliczania na strefę przeglądarki. */
const serverTime = (s) => `${s.slice(8, 10)}.${s.slice(5, 7)}, ${s.slice(11, 16)}`;

/** `open(target)` prowadzi prosto do ustawienia o tym `target`. Zwraca karty: pierwsze kroki (w nowym sklepie) i pulpit. */
export function dashboardSettings(signal, onUnauthorized, open) {
  const count = h('p.muted', { testid: 'dash-count', role: 'status' });
  const heading = h('h2', { text: 'Do zrobienia', tabindex: '-1' });
  const list = h('ul.dash-todo', { testid: 'dash-todo' }), tiles = h('div.dash-tiles', { testid: 'dash-tiles' });
  const stale = h('p.note.warn', { testid: 'dash-stale', role: 'status', hidden: true });
  const body = h('div', spinner('Zbieranie informacji…'));
  let timer = 0, visible = false, busy = false;

  /** Zwykłe kliknięcie prowadzi do samej kontrolki, a nowa karta otwiera kategorię. */
  const go = (target) => ({ click: (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return; e.preventDefault(); open(target); } });
  const steps = firstSteps({ go, reload: () => load(), away: heading, onUnauthorized });
  const root = h('section.card-panel', { testid: 'settings-dashboard' }, heading, count, stale, body, steps.toggle);

  function todoRow(x, i) {
    const [text, label, cat, target] = x.kind === 'server' ? [() => x.title, 'Zobacz stan serwera', 'system'] : TODO[x.kind] || [];
    if (!text) return null; // nowszy serwer, starsza karta w przeglądarce
    const sentence = text(x.count), key = x.kind === 'server' ? `server-${x.id}-${i}` : x.kind;
    return h('li', { 'data-key': key, testid: `todo-${x.kind}` }, icon(['access', 'ending', 'sharing', 'support', 'requests', 'visibility', 'comments', 'mail'].includes(x.kind) ? 'info' : 'error'),
      h('div', h('b', { text: sentence }), x.hint ? h('span.muted', { text: x.hint }) : null),
      h('a.btn', { href: href(cat), testid: 'todo-open', 'aria-label': `${label}: ${sentence}`, text: label, on: target ? go(target) : {} }));
  }

  const tile = (id, label, link, value, lines = []) => h('a.kpi.dash-tile', { 'data-key': id, testid: `dash-${id}`, href: href(link[0]), on: link[1] ? go(link[1]) : {} },
    h('div.kpi-label', { text: label }), h('div.kpi-value', { text: value }), lines.filter(Boolean).map((text) => h('div.kpi-sub', { text })));

  function tileNodes(s) {
    const part = (id, label, link, data, draw) => tile(id, label, link, ...(data ? draw(data) : ['niedostępne']));
    return [
      part('accounts', 'Konta', ['uzytkownicy', 'users-search'], s.accounts, (a) => [fmtNum(a.total),
        [`Nowe w ostatnich 7 dniach: ${fmtNum(a.new)}`, ...a.latest.map((u) => `${u.name}, ${fmtAgo(u.created_at)}`)]]),
      part('library', 'Biblioteka', ['biblioteka', 'scan-now'], s.library, ({ tracks, scan }) => [nTracks(tracks),
        [scan.running ? `Trwa skanowanie${scan.total ? `: ${percent(scan.processed, scan.total)}%` : ''}` : scan.last_scan ? `Ostatnie skanowanie: ${fmtAgo(scan.last_scan)}` : 'Jeszcze nieskanowana']]),
      part('processing', 'Przygotowywanie na zapas', ['dzwiek', 'prepare-now'], s.processing, ({ run, next, lyrics_failed: bad }) => [run ? (run.scanning ? 'szuka plików' : `${percent(run.done, run.done + run.left)}%`) : 'nie trwa',
        [run && !run.scanning && (run.seconds == null ? 'Czas do końca jeszcze nieznany' : `Koniec około ${serverTime(run.finish)} (${run.seconds < 60 ? 'za chwilę' : `za ${fmtLong(run.seconds)}`})`),
          !run && next && `Następny start: ${serverTime(next)}`, bad > 0 && `Nierozpoznane teksty: ${fmtNum(bad)}`]]),
      part('queue', 'Kolejka separacji', ['kolejka', 'queue-pause'], s.queue, (q) => (q.state === 'not_installed' ? ['niepodłączona'] : [
        q.now.length ? 'pracuje' : q.paused ? 'wstrzymana' : q.waiting ? 'zaraz ruszy' : 'pusta',
        [...q.now.map((x) => `${x.kind === 'lyrics' ? 'Tekst' : x.kind === 'instruments' ? 'Bez perkusji i basu' : 'Wokal i podkład'}: ${x.title || 'utwór usunięty z biblioteki'} (${Math.round(x.progress * 100)}%)`), q.waiting > 0 && `Czeka: ${fmtNum(q.waiting)}`, q.paused && q.now.length > 0 && 'Potem wstrzymana']])),
      'server' in s ? part('server', 'Stan serwera', ['system'], s.server, (x) => [x.ok ? 'działa' : plural(x.problems, 'problem', 'problemy', 'problemów')]) : null,
    ].filter(Boolean);
  }

  /** Podmienia tylko to, co się zmieniło, i oddaje fokus temu samemu elementowi. */
  function sync(host, next) {
    const old = new Map([...host.children].map((el) => [el.dataset.key, el]));
    const nodes = next.map((el) => (old.get(el.dataset.key)?.isEqualNode(el) ? old.get(el.dataset.key) : el));
    if (nodes.length === host.children.length && nodes.every((el, i) => el === host.children[i])) return;
    const focused = host.contains(document.activeElement) ? document.activeElement.closest('[data-key]').dataset.key : null;
    host.replaceChildren(...nodes);
    if (!focused) return;
    const same = nodes.find((el) => el.dataset.key === focused);
    (same ? (same.matches('a') ? same : same.querySelector('a')) : heading).focus({ preventScroll: true });
  }
  const say = (el, text) => { if (el.textContent !== text) el.textContent = text; }; // bez ponownego ogłaszania

  function draw(s) {
    const rows = s.todo.map(todoRow).filter(Boolean);
    const unknown = s.unavailable.map((x) => SOURCES[x] || x).join(', ');
    say(count, [rows.length ? `${plural(rows.length, 'sprawa wymaga', 'sprawy wymagają', 'spraw wymaga')} działania.` : unknown ? 'Nic pilnego.' : s.first_steps?.on ? 'Poza tym nic nie wymaga Twojej uwagi.' : 'Wszystko gotowe. Nic nie wymaga Twojej uwagi.',
      unknown && `Nie udało się sprawdzić: ${unknown}.`].filter(Boolean).join(' '));
    sync(list, rows);
    list.hidden = !rows.length;
    sync(tiles, tileNodes(s));
    stale.hidden = true;
    if (body.firstChild !== list) body.replaceChildren(list, h('h3.set-h3', { text: 'W skrócie' }), tiles);
  }

  async function load() {
    clearTimeout(timer);
    if (busy || !visible || signal.aborted) return;
    if (!document.hidden) {
      busy = true;
      const asked = performance.now();
      try { const s = await api.dashboard(signal); if (!signal.aborted) { steps.draw(s.first_steps, asked); draw(s); } } catch (e) {
        if (signal.aborted) return;
        if (e.status === 401) { onUnauthorized(); return; }
        say(stale, `Nie udało się odświeżyć pulpitu: ${e.message}. Spróbuję ponownie za chwilę.`);
        stale.hidden = false;
        if (body.firstChild !== list) body.replaceChildren();
      } finally { busy = false; }
    }
    clearTimeout(timer);
    if (visible && !signal.aborted) timer = setTimeout(load, POLL_MS);
  }

  // Ukryta kategoria nie zajmuje miejsca: pytamy serwer tylko wtedy, gdy pulpit widać.
  const watch = new ResizeObserver(() => {
    const now = root.offsetParent !== null;
    if (now === visible) return;
    visible = now;
    if (visible) load(); else clearTimeout(timer);
  });
  watch.observe(root);
  document.addEventListener('visibilitychange', load);
  signal.addEventListener('abort', () => { clearTimeout(timer); watch.disconnect(); document.removeEventListener('visibilitychange', load); });
  return [steps.card, root];
}
