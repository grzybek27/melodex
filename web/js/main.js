// Melodex — punkt wejścia UI (sklep z muzyką).
import { api, initApi, MOCK } from './api.js';
import { route, start, onRoute, onRendered, parseHash, navigate, replaceQuery, render } from './router.js';
import { h, debounce, nTracks, fmtNum, isTyping, artistHref } from './util.js';
import { hydrateIcons, icon } from './components/icons.js';
import { toast, toastError } from './components/toast.js';
import { player } from './player.js';
import { keyOf, syncPlayState, categoryHref } from './components/product.js';
import { onScan, onScanDone, refreshScan } from './components/scan.js';
import { trackRoute, saveScroll, scrollTarget } from './scroll.js';
import { browseView } from './views/browse.js';
import { categoryView } from './views/category.js';
import { productView } from './views/product.js';
import { artistsView, artistView, fold } from './views/artists.js';
import { statsView } from './views/stats.js';
import { settingsView } from './views/settings.js';
import { setupScreen } from './views/account.js';
import { errorView, notFoundView } from './views/common.js';

const $ = (id) => document.getElementById(id);

/** Stare adresy (v1.0: Biblioteka, Szukaj, gatunek) prowadzą do odpowiedników w sklepie. */
const redirect = (to) => async (_root, ctx) => { setTimeout(() => navigate(to(ctx), { replace: true })); };

async function boot() {
  await initApi();
  hydrateIcons();
  if (MOCK) $('mock-badge').hidden = false;

  // Świeża instalacja: najpierw hasło administratora, potem wybór folderów.
  const me = await api.me().catch(() => null); // błąd sieci pokaże już właściwy widok
  if (me?.setup_required) {
    await setupScreen();
    history.replaceState(null, '', '#/settings');
  }

  route('/', browseView, 'browse');
  route('/c/:id', categoryView, 'category');
  route('/t/:id', productView, 'product');
  route('/artists', artistsView, 'artists');
  route('/artist/:name', artistView, 'artist');
  route('/settings', settingsView, 'settings');
  route('/settings/:cat', settingsView, 'settings');
  route('/stats', statsView, 'stats');
  route('/library', redirect(() => '#/'), 'browse');
  route('/search', redirect(({ query }) => (query.get('q') ? `#/?q=${encodeURIComponent(query.get('q'))}` : '#/')), 'browse');
  route('/genre/:name', redirect(({ params }) => categoryHref(`genre:${params.name}`)), 'browse');
  route('/__error', async (root, ctx) => { toastError(ctx.error); return errorView(root, ctx); }, 'error');
  route('/__404', notFoundView, 'notfound');

  initNav();
  initSearch();
  initTopbar();
  initSidebar();
  initKeyboard();
  initPlayback();
  start($('view'));
}

// ---------- Nawigacja ----------
const NAV = { browse: 'browse', category: 'browse', product: 'browse', artist: 'artists', artists: 'artists', settings: 'settings', stats: 'settings' };

function initNav() {
  const main = $('main');
  onRoute((name) => {
    trackRoute();
    document.querySelectorAll('#nav a').forEach((a) => {
      const on = a.dataset.route === NAV[name];
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    document.title = 'Melodex'; // widoki kategorii i utworu ustawiają własny tytuł
  });
  onRendered(() => { main.scrollTop = scrollTarget(); });
  main.addEventListener('scroll', () => { if (!$('view').hasAttribute('aria-busy')) saveScroll(main.scrollTop); }, { passive: true });
}

// ---------- Odsłuch ----------
function initPlayback() {
  player.addEventListener('error', (e) => toast(e.detail.message, { type: 'error' }));
  onRendered(() => {
    // Nie ma globalnego odtwarzacza: dźwięk nie może grać bez widocznego przycisku pauzy.
    if (player.current && player.playing) {
      const key = keyOf(player.current);
      const visible = [...document.querySelectorAll('button[data-play-key]')].some((b) => b.dataset.playKey === key);
      if (!visible) player.pause();
    }
    syncPlayState();
  });
}

// ---------- Wyszukiwanie (debounce 250 ms) ----------
function initSearch() {
  const input = $('search-input');
  const go = () => {
    const q = input.value.trim();
    const { path, query } = parseHash();
    if (path === '/') {
      if ((query.get('q') || '') === q) return;
      replaceQuery(new URLSearchParams(q ? { q } : {}));
      render();
    } else if (q) navigate(`#/?q=${encodeURIComponent(q)}`);
  };
  const lazy = debounce(go, 250);
  input.addEventListener('input', lazy);
  $('search-form').addEventListener('submit', (e) => { e.preventDefault(); lazy.cancel(); go(); });
  input.addEventListener('keydown', (e) => { if (e.key === 'Escape') { input.value = ''; lazy.cancel(); go(); input.blur(); } });
  onRoute((name, _p, query) => {
    if (document.activeElement === input && name === 'browse') return; // nie nadpisujemy tego, co użytkownik właśnie pisze
    lazy.cancel();
    input.value = name === 'browse' ? query.get('q') || '' : '';
  });
}

function initTopbar() {
  const main = $('main'), bar = $('topbar');
  main.addEventListener('scroll', () => bar.classList.toggle('scrolled', main.scrollTop > 8), { passive: true });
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
      h('a.lib-link', { href: '#/settings', 'aria-label': 'Ustawienia biblioteki', title: 'Ustawienia biblioteki' }, icon('settings')))];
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
    const parts = [s.added && `dodano ${fmtNum(s.added)}`, s.updated && `zaktualizowano ${fmtNum(s.updated)}`, s.removed && `usunięto ${fmtNum(s.removed)}`].filter(Boolean);
    toast(`Skanowanie zakończone${parts.length ? ': ' + parts.join(', ') : ' — bez zmian'}`, { type: 'ok', timeout: 8000, action: { label: 'Odśwież widok', run: () => render() } });
  });
  loadHealth().then(refreshScan);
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
  document.getElementById('view').textContent = `Nie udało się uruchomić Melodex: ${e.message}`;
});
