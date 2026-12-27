// Proste formatowanie własnych podstron (docs/API.md). Buduje elementy wprost, nigdy przez innerHTML, więc wpisany HTML zostaje zwykłym tekstem.
import { h } from './util.js';

const LINK = /^(?:https?:\/\/[^\s/?#]+\S*|mailto:[^\s@?]+@[^\s@?]+(?:\?\S*)?|#\/\S*)$/i;
/** Adres, do którego wolno zrobić link: http(s), e-mail albo strona w sklepie. */
export const safeLink = (href) => LINK.test(href);

const INLINE = /\*\*([^*\n](?:[^\n]*?[^*\n])?)\*\*|\[([^\]\n]+)\]\(([^()\s]+)\)/;

function inline(text) {
  const out = [];
  let rest = text, m;
  while ((m = INLINE.exec(rest))) {
    if (m.index) out.push(rest.slice(0, m.index));
    if (m[1] != null) out.push(h('strong', inline(m[1])));
    else if (safeLink(m[3])) out.push(h('a', { href: m[3], text: m[2], ...(/^http/i.test(m[3]) ? { target: '_blank', rel: 'noopener noreferrer' } : {}) }));
    else out.push(m[0]); // niedozwolony adres zostaje tak, jak go wpisano
    rest = rest.slice(m.index + m[0].length);
  }
  if (rest) out.push(rest);
  return out;
}

/** Tekst -> elementy: „## nagłówek”, „### mniejszy”, „- lista”, „1. lista”, **pogrubienie**, [napis](adres); pusty wiersz zaczyna nowy akapit. */
export function markup(text) {
  const out = [];
  let list = null, lines = [];
  const flush = () => {
    if (lines.length) out.push(h('p', lines.flatMap((l, i) => (i ? [h('br'), ...inline(l)] : inline(l)))));
    lines = [];
  };
  for (const raw of String(text || '').split('\n')) {
    const line = raw.trim();
    const head = /^(#{1,6})\s+(.+)$/.exec(line), item = !head && /^(?:([-*])|(\d{1,4})[.)])\s+(.+)$/.exec(line);
    if (item) {
      flush();
      const tag = item[1] ? 'ul' : 'ol';
      if (list?.tagName.toLowerCase() !== tag) out.push(list = h(tag, tag === 'ol' && item[2] !== '1' ? { start: item[2] } : {}));
      list.append(h('li', inline(item[3])));
      continue;
    }
    list = null;
    if (!line || head) flush();
    if (head) out.push(h(head[1].length > 2 ? 'h3' : 'h2', inline(head[2])));
    else if (line) lines.push(line);
  }
  flush();
  return out;
}
