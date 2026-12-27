// Rozmowa z obsługą: ta sama lista wiadomości u klienta i u administratora. Treść trafia do strony wyłącznie jako tekst.
import { h, fmtAgo, fmtDate } from '../util.js';
import { productHref } from './product.js';

export const TEXT_MAX = 2000;

/** `mine(m)`: czy wiadomość jest patrzącego (stoi po prawej), `who(m)`: podpis. */
export const chatLog = (messages, { mine, who }) => h('ol.chat', { testid: 'chat' }, messages.map((m) => h('li', { class: mine(m) ? 'mine' : '', testid: 'chat-message' },
  h('div.chat-meta', h('b', { text: who(m) }), h('span.muted', { title: fmtDate(m.at, true), text: fmtAgo(m.at) })), h('p', { text: m.text }))));

/** „Dotyczy utworu…”; sam tekst, gdy utworu nie ma już w sklepie. */
export const aboutTrack = (track) => track && h('p.muted', { testid: 'chat-track' }, 'Dotyczy utworu: ', track.id ? h('a', { href: productHref(track), text: track.name }) : track.name);
