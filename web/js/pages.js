// Własne podstrony: linki w stopce całego sklepu i przy zakładaniu konta (docs/API.md, „Własne podstrony”).
import { api } from './api.js';
import { h } from './util.js';
import { session } from './session.js';
import { footLink } from './views/me-messages.js';

export const pageHref = (slug) => `#/strona/${slug}`;

let links = null, pages = [];
/** Widoczne strony: [{slug, title, footer, signup}]. `fresh` po zmianie w ustawieniach. */
export function loadPages(fresh = false) {
  if (!links || fresh) {
    const mine = links = api.pages().then(({ items }) => { if (mine === links) drawFooter(items); return items; });
    mine.catch(() => { if (mine === links) links = null; });
  }
  return links;
}

function drawFooter(items) {
  pages = items;
  const foot = document.getElementById('shop-foot');
  const shown = [...items.filter((p) => p.footer).map((p) => h('a', { href: pageHref(p.slug), testid: 'foot-link', text: p.title })), ...(session.features.has('support') ? [footLink()] : [])];
  foot.hidden = !shown.length;
  foot.replaceChildren(shown.length ? h('nav', { 'aria-label': 'Informacje o sklepie' }, shown) : '');
}

export const initFooter = () => {
  drawFooter(pages);
  let support = session.features.has('support');
  session.addEventListener('change', () => { if (support !== session.features.has('support')) { support = !support; drawFooter(pages); } });
  loadPages().catch(() => {});
}; // sama stopka nie może zatrzymać strony
