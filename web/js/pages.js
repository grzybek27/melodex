// Własne podstrony: linki w stopce całego sklepu i przy zakładaniu konta (docs/API.md, „Własne podstrony”).
import { api } from './api.js';
import { h } from './util.js';

export const pageHref = (slug) => `#/strona/${slug}`;

let links = null;
/** Widoczne strony: [{slug, title, footer, signup}]. `fresh` po zmianie w ustawieniach. */
export function loadPages(fresh = false) {
  if (!links || fresh) {
    const mine = links = api.pages().then(({ items }) => { if (mine === links) drawFooter(items); return items; });
    mine.catch(() => { if (mine === links) links = null; });
  }
  return links;
}

function drawFooter(items) {
  const foot = document.getElementById('shop-foot'), shown = items.filter((p) => p.footer);
  foot.hidden = !shown.length;
  foot.replaceChildren(shown.length ? h('nav', { 'aria-label': 'Informacje o sklepie' }, shown.map((p) => h('a', { href: pageHref(p.slug), testid: 'foot-link', text: p.title }))) : '');
}

export const initFooter = () => { loadPages().catch(() => {}); }; // sama stopka nie może zatrzymać strony
