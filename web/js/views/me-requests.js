// „Moja muzyka” → Zgłoszenia: utwory, na które czeka użytkownik, i co się z nimi dzieje.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { confirmDialog } from '../components/lists.js';
import { requestDialog, requestName, statusBadge, nVotes } from '../components/request-track.js';
import { spotifyLine, playlistBadge } from '../components/spotify-link.js';
import { actionFailed } from '../components/track-actions.js';
import { productHref } from '../components/product.js';
import { session } from '../session.js';

export async function requests(body, signal) {
  let { items } = await accounts.myRequests(signal);
  const seen = () => { if (items.some((r) => r.news)) accounts.requestsSeen().then(() => session.seenNews('requests')).catch(() => {}); }; // oznaczenia „Nowe” zostają do wyjścia ze strony
  const list = h('ul.requests', { testid: 'my-requests' }), empty = h('div');
  const open = () => requestDialog({}, { onSent: reload });
  const add = (cls) => h(`button.btn${cls}`, { type: 'button', testid: 'request-new', on: { click: open } }, icon('plus'), 'Zgłoś brakujący utwór');
  const top = add('.sm');

  async function reload() {
    try { ({ items } = await accounts.myRequests(signal)); draw(); seen(); } catch (e) { if (e.name !== 'AbortError') actionFailed(e, 'Nie udało się wczytać zgłoszeń'); }
  }
  const row = (r) => h('li.request', { testid: 'my-request' },
    h('div.request-main', h('div.request-name', h('b', { text: r.title }), playlistBadge(r), statusBadge(r.status), r.news ? h('span.badge.new', { testid: 'request-news', text: 'Nowa odpowiedź' }) : null), r.artist ? h('div', { text: r.artist }) : null,
      h('div.muted', { title: fmtDate(r.voted_at, true), text: `${['new', 'talks'].includes(r.status) ? `${nVotes(r.votes)} · ` : ''}zgłoszone ${fmtAgo(r.voted_at)}` }),
      spotifyLine(r),
      r.note ? h('p.muted', { text: `Twoja uwaga: ${r.note}` }) : null,
      r.reply ? h('p.request-reply', { testid: 'request-reply' }, h('b', { text: 'Odpowiedź: ' }), r.reply) : null),
    h('div.request-actions', r.track ? h('a.btn.sm.primary', { href: productHref(r.track), testid: 'request-listen', text: 'Posłuchaj' }) : null,
      h('button.btn.sm.ghost', { type: 'button', testid: 'request-withdraw', text: 'Wycofaj', 'aria-label': `Wycofaj zgłoszenie: ${requestName(r)}`, on: { click: () => confirmDialog({
        title: 'Wycofać zgłoszenie?', text: `${requestName(r)}. Inne osoby, które na to czekają, zostają.`, label: 'Wycofaj',
        run: async () => { await accounts.voteRequest(r.id, false); items = items.filter((x) => x.id !== r.id); draw(); } }) } })));
  function draw() {
    list.replaceChildren(...items.map(row));
    top.hidden = !items.length;
    empty.replaceChildren(items.length ? '' : emptyState('listAdd', 'Nie masz zgłoszeń', 'Gdy nie znajdziesz utworu, zgłoś go. Tu zobaczysz, co się z nim dzieje.', add('.primary')));
  }
  draw();
  seen();
  body.append(h('section.section.my-requests', h('div.section-head', h('h2', { text: 'Brakujące utwory' }), top), list, empty));
}
