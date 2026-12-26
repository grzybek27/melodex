// Router hash: #/ścieżka/parametr?query. Widok: async (outlet, {params, query, signal}) => cleanup | void.

const routes = [];
let outlet = null;
let current = { ctrl: null, cleanup: null, token: 0 };
let listeners = [];
let renderedListeners = [];
let softTurn = 0;

/**
 * route('/artist/:name', view, 'artist')
 * Gdy zwrócona funkcja sprzątająca ma `update(params, query)`, zmiana adresu w obrębie tej samej nazwy trasy nie buduje widoku od nowa.
 * `accepts(query)` = false wymusza jednak budowę; `update` może zwrócić obietnicę (dane w drodze).
 */
export function route(pattern, view, name) {
  const keys = [];
  const re = new RegExp('^' + pattern.replace(/\/:(\w+)/g, (_, k) => { keys.push(k); return '/([^/]+)'; }) + '/?$');
  routes.push({ re, keys, view, name });
}

export function parseHash(hash = location.hash) {
  const raw = hash.replace(/^#/, '') || '/';
  const qi = raw.indexOf('?');
  return {
    path: (qi >= 0 ? raw.slice(0, qi) : raw) || '/',
    query: new URLSearchParams(qi >= 0 ? raw.slice(qi + 1) : ''),
  };
}

export function navigate(hash, { replace = false } = {}) {
  const target = hash.startsWith('#') ? hash : `#${hash}`;
  if (replace) {
    history.replaceState(history.state, '', target);
    render();
  } else if (location.hash === target) {
    render();
  } else {
    location.hash = target;
  }
}

/** Zmienia query w adresie bez przerysowania widoku (np. pole wyszukiwania, sortowanie). */
export function replaceQuery(query) {
  const { path } = parseHash();
  const s = query.toString();
  history.replaceState(history.state, '', `#${path}${s ? `?${s}` : ''}`);
}

export const onRoute = (fn) => listeners.push(fn);
export const onRendered = (fn) => renderedListeners.push(fn);

export function start(el) {
  outlet = el;
  addEventListener('hashchange', () => render({ soft: true }));
  render();
}

export async function render({ soft = false } = {}) {
  const { path, query } = parseHash();
  let match = null, params = {};
  for (const r of routes) {
    const m = r.re.exec(path);
    if (m) {
      match = r;
      r.keys.forEach((k, i) => { try { params[k] = decodeURIComponent(m[i + 1]); } catch { params[k] = m[i + 1]; } });
      break;
    }
  }
  if (!match) match = routes.find((r) => r.name === 'notfound');

  if (soft && current.cleanup?.update && match.name === current.name && current.cleanup.accepts?.(query) !== false) {
    const view = current, turn = ++softTurn;
    const latest = () => view === current && turn === softTurn;
    listeners.forEach((fn) => fn(match.name, params, query));
    outlet.setAttribute('aria-busy', 'true');
    try {
      await view.cleanup.update(params, query);
      if (latest()) renderedListeners.forEach((fn) => fn(match.name));
    } catch (e) {
      if (latest() && e.name !== 'AbortError') await render(); // pełny widok pokaże błąd i „Spróbuj ponownie”
    } finally {
      if (latest()) outlet.removeAttribute('aria-busy');
    }
    return;
  }

  // Sprzątanie poprzedniego widoku: przerwanie zapytań, observerów, timerów.
  current.ctrl?.abort();
  try { current.cleanup?.(); } catch (e) { console.error(e); }
  const token = ++current.token;
  const ctrl = new AbortController();
  current = { ctrl, cleanup: null, token, name: match?.name };

  listeners.forEach((fn) => fn(match?.name, params, query));
  outlet.classList.add('loading');
  outlet.setAttribute('aria-busy', 'true');
  // Gdy widok ładuje się dłużej, zamiast przygaszonej starej treści pokazujemy spinner.
  const slow = setTimeout(() => {
    if (token !== current.token) return;
    const sp = document.createElement('div');
    sp.className = 'center';
    sp.setAttribute('role', 'status');
    sp.dataset.testid = 'loading';
    sp.innerHTML = '<div class="spinner"></div><span class="muted">Ładowanie…</span>';
    outlet.replaceChildren(sp);
  }, 300);
  try {
    const frag = document.createElement('div');
    frag.className = 'view-inner';
    const cleanup = await match.view(frag, { params, query, signal: ctrl.signal });
    if (token !== current.token) { try { cleanup?.(); } catch { /* */ } return; }
    current.cleanup = cleanup || null;
    outlet.replaceChildren(frag);
    renderedListeners.forEach((fn) => fn(match.name));
  } catch (e) {
    if (e.name === 'AbortError' || token !== current.token) return;
    console.error(e);
    const errView = routes.find((r) => r.name === 'error');
    const frag = document.createElement('div');
    await errView?.view(frag, { error: e, params, query });
    outlet.replaceChildren(frag);
    renderedListeners.forEach((fn) => fn('error'));
  } finally {
    clearTimeout(slow);
    if (token === current.token) {
      outlet.classList.remove('loading');
      outlet.removeAttribute('aria-busy');
    }
  }
}
