// Wspólne elementy widoków: sekcja z nagłówkiem, pusty stan, spinner, nieskończone przewijanie.
import { h } from '../util.js';
import { icon } from './icons.js';
import { toastError } from './toast.js';

/** Sekcja z nagłówkiem i opcjonalnym linkiem („Pokaż wszystko”). */
export function section(title, content, { href, linkLabel = 'Pokaż wszystko', testid, linkTestid } = {}) {
  return h('section.section', { testid: testid || null },
    h('div.section-head', h('h2', { text: title }), href ? h('a', { href, text: linkLabel, testid: linkTestid || null }) : null),
    content);
}

export function emptyState(iconName, title, text, action) {
  return h('div.empty', { testid: 'empty-state' }, icon(iconName), h('h3', { text: title }), text ? h('p', { text }) : null, action || null);
}

export function spinner(label = 'Ładowanie…') {
  return h('div.center', { role: 'status', testid: 'loading' }, h('div.spinner'), h('span.muted', { text: label }));
}

/** Nieskończone przewijanie: obserwuje „wartownika” i woła loadMore(), dopóki zwraca true. */
export function infinite(container, loadMore) {
  const sentinel = h('div.load-more', { 'aria-hidden': 'true' });
  container.append(sentinel);
  let busy = false, done = false;
  const io = new IntersectionObserver(async (entries) => {
    if (!entries.some((e) => e.isIntersecting) || busy || done) return;
    busy = true;
    sentinel.replaceChildren(h('div.spinner.sm'));
    try { done = !(await loadMore()); } catch (e) { done = true; toastError(e, 'Nie udało się wczytać kolejnych utworów'); } finally {
      busy = false;
      sentinel.replaceChildren();
      if (done) { io.disconnect(); sentinel.remove(); }
      else { io.unobserve(sentinel); io.observe(sentinel); } // ponowna kontrola, gdy wartownik nadal widoczny
    }
  }, { root: document.getElementById('main'), rootMargin: '600px' });
  io.observe(sentinel);
  return () => io.disconnect();
}
