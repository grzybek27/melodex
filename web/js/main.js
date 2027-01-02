// Melodex — punkt wejścia UI (sklep z muzyką).
import { api, initApi, req, MOCK } from './api.js';
import { applyBrand, setTitle, shopName } from './brand.js';
import { route, start, onRoute, onRendered, parseHash, navigate, render } from './router.js';
import { h, debounce, nTracks, fmtNum, isTyping, artistHref, plural } from './util.js';
import { hydrateIcons, icon } from './components/icons.js';
import { toast, toastError } from './components/toast.js';
import { player } from './player.js';
import { keyOf, syncPlayState, categoryHref } from './components/product.js';
import { onScan, onScanDone, refreshScan } from './components/scan.js';
import { initSearch } from './components/search.js';
import { trackRoute, saveScroll, scrollTarget } from './scroll.js';
import { browseView } from './views/browse.js';
import { categoryView } from './views/category.js';
import { productView } from './views/product.js';
import { artistsView, artistView, fold } from './views/artists.js';
import { genresView } from './views/genres.js';
import { settingsView } from './views/settings.js';
import { deskView } from './views/desk.js';
import { setupScreen, loginView, registerView, forgotView, resetView } from './views/auth.js';
import { meView } from './views/me.js';
import { pathView } from './views/path.js';
import { packsView, packView } from './views/packs.js';
import { pageView } from './views/page.js';
import { fullAccessView } from './views/full-access.js';
import { listView, sharedView, inviteView, publicListsView } from './views/list.js';
import { initPrefs } from './prefs.js';
import { initFooter } from './pages.js';
import { initNotice } from './components/notice.js';
import { initPreview, openPreview } from './components/preview.js';
import { initConsents } from './components/consents.js';
import { accountButton } from './components/avatar.js';
import { bell } from './components/bell.js';
import { session } from './session.js';
import { initListened } from './listened.js';
import { themeMenu } from './theme.js';
import { tvView } from './views/tv.js';
import { fullTrackView } from './views/full-track.js';
import { unsubscribeView } from './views/unsubscribe.js';
import { errorView, notFoundView } from './views/common.js';

const $ = (id) => document.getElementById(id);

/** Stare adresy (v1.0: Biblioteka, Szukaj, gatunek) prowadzą do odpowiedników w sklepie. */
const redirect = (to) => async (_root, ctx) => { setTimeout(() => navigate(to(ctx), { replace: true })); };

async function boot() {
  await initApi();
  hydrateIcons();
  if (MOCK) {
    $('mock-badge').hidden = false;
    applyBrand(await req('/api/brand')); // prawdziwy serwer wpisuje wygląd sklepu już w index.html
  }

  // Świeża instalacja: najpierw konto administratora, potem Pulpit z pierwszymi krokami.
  await session.load().catch(() => {}); // błąd sieci pokaże już właściwy widok
  if (session.setup === 'new') {
    await setupScreen();
    history.replaceState(null, '', '#/settings/pulpit');
  }

  route('/', browseView, 'browse');
  route('/c/:id', categoryView, 'category');
  route('/t/:id', productView, 'product');
  route('/artists', artistsView, 'artists');
  route('/artist/:name', artistView, 'artist');
  route('/genres', genresView, 'genres');
  route('/settings', settingsView, 'settings');
  route('/settings/:cat', settingsView, 'settings');
  route('/obsluga', deskView, 'desk');
  route('/obsluga/:cat', deskView, 'desk');
  route('/stats', redirect(() => '#/settings/statystyki'), 'settings');
  route('/library', redirect(() => '#/'), 'browse');
  route('/search', redirect(({ query }) => (query.get('q') ? `#/?q=${encodeURIComponent(query.get('q'))}` : '#/')), 'browse');
  route('/genre/:name', redirect(({ params }) => categoryHref(`genre:${params.name}`)), 'browse');
  route('/login', loginView, 'login');
  route('/register', registerView, 'login');
  route('/forgot', forgotView, 'login');
  route('/reset/:token', resetView, 'login');
  route('/unsubscribe/:token', unsubscribeView, 'login');
  route('/dostep', fullAccessView, 'me');
  route('/kod/:code', fullAccessView, 'me');
  route('/me', meView, 'me');
  route('/me/:tab', meView, 'me');
  route('/me/:tab/:id', meView, 'me');
  route('/list/:id', listView, 'list');
  route('/list/:id/stage', listView, 'list');
  route('/lists', publicListsView, 'me');
  route('/path', pathView, 'me');
  route('/packs', packsView, 'packs');
  route('/pack/:id', packView, 'packs');
  route('/strona/:slug', pageView, 'page');
  route('/shared/:token', sharedView, 'me');
  route('/invite/:token', inviteView, 'me');
  route('/pelny/:token', fullTrackView, 'full');
  route('/tv', tvView, 'tv');
  route('/__error', async (root, ctx) => { toastError(ctx.error); return errorView(root, ctx); }, 'error');
  route('/__404', notFoundView, 'notfound');

  initNav();
  initSearch();
  initTopbar();
  initSidebar();
  initKeyboard();
  initPlayback();
  initListened();
  initAccess();
  initNews();
  initAlert();
  initDesk();
  initNotice();
  initPreview();
  initConsents();
  initFooter();
  initPrefs();
  start($('view'));
}

// ---------- Nawigacja ----------
const NAV = { browse: 'browse', category: 'browse', product: 'browse', packs: 'browse', artist: 'artists', artists: 'artists', genres: 'genres', settings: 'settings', desk: 'desk', me: 'me', list: 'me', login: 'me' };

function initNav() {
  const main = $('main');
  onRoute((name) => {
    trackRoute();
    document.querySelectorAll('#nav a').forEach((a) => {
      const on = a.dataset.route === (name === 'category' && parseHash().path.startsWith('/c/genre%3A') ? 'genres' : NAV[name]);
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    setTitle(); // widoki kategorii i utworu ustawiają własny tytuł
  });
  onRendered(() => { main.scrollTop = scrollTarget(); });
  main.addEventListener('scroll', () => { if (!$('view').hasAttribute('aria-busy')) saveScroll(main.scrollTop); }, { passive: true });
}

// ---------- Odsłuch ----------
function initPlayback() {
  player.addEventListener('error', (e) => toast(e.detail.message, { type: 'error' }));
  let refused = null;
  player.addEventListener('refused', ({ detail }) => {
    refused?.close();
    refused = toast(detail.message, { timeout: 12000, action: { label: 'Odtwórz mimo to', run: detail.again } });
  });
  let wait = 0, note = null; // demo zwykle jest gotowe od razu; komunikat tylko, gdy trzeba poczekać
  player.addEventListener('track', () => {
    clearTimeout(wait);
    note?.close();
    note = null;
    if (player.current) { refused?.close(); refused = null; }
    if (player.preparing) wait = setTimeout(() => { note = toast(player.demo ? 'Przygotowuję demo…' : 'Przygotowuję wersję bez niepożądanych treści…', { spinner: true, timeout: 0 }); }, 1500);
  });
  onRendered(() => {
    refused?.close(); // „Odtwórz mimo to” na innej stronie włączyłoby dźwięk bez przycisku pauzy
    refused = null;
    // Nie ma globalnego odtwarzacza: dźwięk nie może grać bez widocznego przycisku pauzy.
    if (player.current && player.active) {
      const key = keyOf(player.current);
      const visible = [...document.querySelectorAll('button[data-play-key]')].some((b) => b.dataset.playKey === key);
      if (!visible) player.pause();
    }
    syncPlayState();
  });
}

// ---------- Zmiana dostępu przy otwartej stronie ----------
function initAccess() {
  let busy = false;
  const check = async () => {
    // Nie w trakcie pisania ani przy otwartym oknie: odświeżenie widoku skasowałoby wpisane dane.
    if (busy || document.hidden || isTyping(document.activeElement) || document.querySelector('.backdrop')) return;
    busy = true;
    try {
      const before = JSON.stringify(session.preview);
      if (!await session.refresh()) return;
      player.stop();
      if (JSON.stringify(session.preview) !== before) location.reload(); // podgląd jako klient zaczęty albo zakończony w innej karcie
      else render();
    } catch { /* brak sieci: następna próba za chwilę */ } finally { busy = false; }
  };
  document.addEventListener('visibilitychange', check);
  window.addEventListener('melodex:forbidden', check);
  player.addEventListener('error', check);
  setInterval(check, 60_000);
}

// ---------- Nowości przy „Moja muzyka” ----------
// Tylko te, których nie liczy już dzwonek: ta sama nowość nie świeci w dwóch miejscach naraz.
function initNews() {
  const link = document.querySelector('#nav a[data-route="me"]');
  const badge = h('span.news-badge', { testid: 'nav-news', hidden: true });
  link.append(badge);
  const draw = () => {
    const under = (kind) => session.inbox?.kinds.includes(kind);
    const n = (under('followed') ? 0 : session.news.followed) + (under('watched') ? 0 : session.news.watched) + (under('request') ? 0 : session.news.requests) + (under('support_reply') ? 0 : session.news.support);
    badge.hidden = !n;
    badge.replaceChildren(h('span', { 'aria-hidden': 'true', text: n > 99 ? '99+' : String(n) }), h('span.sr-only', { text: `, ${plural(n, 'nowość', 'nowości', 'nowości')}` }));
  };
  session.addEventListener('news', draw);
  session.addEventListener('answered', () => {
    if (parseHash().path === '/me/zgloszenia') return;
    toast('Jest odpowiedź na Twoje zgłoszenie.', { type: 'ok', timeout: 10000, action: { label: 'Zobacz', run: () => navigate('#/me/zgloszenia') } });
  });
  draw();
}

// ---------- Problem z serwerem przy „Ustawieniach” (tylko administrator) ----------
function initAlert() {
  const mark = h('span.set-dot', { testid: 'nav-alert', title: 'Problem z serwerem', hidden: true }, h('span.sr-only', { text: ', problem z serwerem' }));
  document.querySelector('#nav a[data-route="settings"]').append(mark);
  const draw = () => { mark.hidden = !session.alert; };
  session.addEventListener('alert', draw);
  draw();
}

// ---------- „Ustawienia” (tylko administrator) i „Obsługa” (tylko pomocnik) ----------
function initDesk() {
  const settings = document.querySelector('#nav a[data-route="settings"]');
  const badge = h('span.news-badge', { testid: 'nav-desk-count', hidden: true });
  const desk = h('a', { href: '#/obsluga', testid: 'nav-desk', dataset: { route: 'desk' }, hidden: true }, icon('message'), h('span', { text: 'Obsługa' }), badge);
  settings.after(desk);
  const draw = () => {
    const n = Object.values(session.desk?.waiting || {}).reduce((a, b) => a + b, 0);
    settings.hidden = !session.isAdmin && session.setup !== 'claim'; // przed założeniem konta administratora zakłada się je właśnie tam
    desk.hidden = !session.desk;
    badge.hidden = !n;
    badge.replaceChildren(h('span', { 'aria-hidden': 'true', text: n > 99 ? '99+' : String(n) }), h('span.sr-only', { text: `, ${n === 1 ? 'czeka 1 sprawa' : `czeka: ${plural(n, 'sprawa', 'sprawy', 'spraw')}`}` }));
  };
  session.addEventListener('desk', draw);
  session.addEventListener('change', draw);
  draw();
}

function initTopbar() {
  const main = $('main'), bar = $('topbar');
  main.addEventListener('scroll', () => bar.classList.toggle('scrolled', main.scrollTop > 8), { passive: true });
  bar.append(themeMenu(), bell(), accountButton());
  $('btn-back').addEventListener('click', () => history.back());
  $('btn-fwd').addEventListener('click', () => history.forward());
}

// ---------- Sidebar: wykonawcy i stan biblioteki ----------
function initSidebar() {
  const list = $('side-list'), filter = $('side-filter');
  let artists = [];
  const draw = () => {
    const q = fold(filter.value.trim());
    const items = q ? artists.filter((a) => fold(a.name).includes(q)) : artists;
    const cur = decodeURIComponent((parseHash().path.match(/^\/artist\/(.+)$/) || [])[1] || '');
    list.replaceChildren(...items.slice(0, 2000).map((a) => h('li', h('a', {
      href: artistHref(a.name), title: a.name, class: a.name === cur ? 'active' : '', 'aria-current': a.name === cur ? 'page' : null,
    }, h('span.sa-name', { text: a.name }), h('span.sa-count', { text: fmtNum(a.track_count) })))));
    if (!items.length) list.append(h('li.sa-empty', { text: artists.length ? 'Brak dopasowań' : 'Brak wykonawców' }));
  };
  const load = async () => {
    try { artists = (await api.artists()).items; } catch { artists = []; }
    draw();
  };
  filter.addEventListener('input', debounce(draw, 120));
  onRoute(() => draw());

  // Stan biblioteki + skanowanie.
  const foot = $('library-status');
  let count = null;
  const drawFoot = (s) => {
    const kids = [h('div.lib-row', h('span.lib-count', { text: count == null ? 'Biblioteka' : nTracks(count) }),
      h('span.lib-tools', session.isAdmin ? h('button.lib-link', { type: 'button', testid: 'side-preview', 'aria-label': 'Zobacz sklep jako klient', title: 'Zobacz sklep jako klient', on: { click: openPreview } }, icon('eye')) : null,
        session.seesScan ? h('a.lib-link', { href: '#/settings/biblioteka', 'aria-label': 'Ustawienia biblioteki', title: 'Ustawienia biblioteki' }, icon('settings')) : null))];
    if (!session.seesScan) s = null;
    if (s?.running) {
      const pct = s.total ? Math.round((s.processed / s.total) * 100) : 0;
      kids.push(h('div.muted', { text: s.total ? `Skanowanie… ${pct}%` : 'Skanowanie…' }),
        h('div.progress', { class: s.total ? '' : 'indeterminate' }, h('i', { style: { width: `${pct}%` } })));
    } else if (s?.last_scan) {
      kids.push(h('div.muted', { text: `Zaktualizowano ${new Date(s.last_scan).toLocaleDateString('pl-PL')}` }));
    }
    foot.replaceChildren(...kids);
  };
  const loadHealth = async () => {
    try { count = (await api.health()).tracks; } catch (e) { count = null; toastError(e); }
    drawFoot(null);
  };
  onScan(drawFoot);
  onScanDone((s) => {
    loadHealth();
    load();
    if (!session.seesScan) return; // wylogował się w trakcie skanowania
    const parts = [s.added && `dodano ${fmtNum(s.added)}`, s.updated && `zaktualizowano ${fmtNum(s.updated)}`, s.removed && `usunięto ${fmtNum(s.removed)}`].filter(Boolean);
    toast(`Skanowanie zakończone${parts.length ? ': ' + parts.join(', ') : ' — bez zmian'}`, { type: 'ok', timeout: 8000, action: { label: 'Odśwież widok', run: () => render() } });
  });
  loadHealth().then(refreshScan);
  addEventListener('melodex:catalogue', () => { loadHealth().then(refreshScan); load(); }); // utwory wgrane albo usunięte przez stronę
  let seesScan = session.seesScan, admin = session.isAdmin;
  session.addEventListener('change', () => {
    if (admin === session.isAdmin && seesScan === session.seesScan) return;
    admin = session.isAdmin;
    seesScan = session.seesScan;
    api.invalidate(); // administrator widzi też ukryte utwory, więc po zmianie osoby katalog jest inny
    load();
    drawFoot(null);
    loadHealth().then(refreshScan);
  });
  load();
}

// ---------- Skróty klawiszowe ----------
function initKeyboard() {
  document.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    if (document.querySelector('.backdrop')) return; // otwarty modal
    const el = document.activeElement;
    if (isTyping(el)) return;
    switch (e.key) {
      case ' ':
        // Spacja na przycisku lub linku należy do niego; gdy nic nie wybrano, przewija stronę jak zwykle.
        if (!player.current || el?.closest?.('button, a, [role=slider]')) return;
        e.preventDefault();
        player.toggle();
        break;
      case 'm': case 'M': player.toggleMute(); break;
      case '/': e.preventDefault(); $('search-input').focus(); $('search-input').select(); break;
      default:
    }
  });
}

boot().catch((e) => {
  console.error(e);
  document.getElementById('view').textContent = `Nie udało się uruchomić strony ${shopName()}: ${e.message}`;
});
