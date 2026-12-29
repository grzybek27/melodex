// „Zgłoś brakujący utwór”: przycisk przy wynikach wyszukiwania i okno zgłoszenia z podpowiedziami, żeby nie zgłaszać dwa razy tego samego.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, plural, debounce } from '../util.js';
import { plainText } from '../query.js';
import { navigate } from '../router.js';
import { session } from '../session.js';
import { icon } from './icons.js';
import { field, bindForm, required } from './form.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { trackCover } from './cover.js';
import { spotifyField, isPlaylist } from './spotify-link.js';
import { productHref } from './product.js';
import { loginHref, actionFailed } from './track-actions.js';

export const STATUS = { new: 'Nowe', talks: 'W rozmowach', added: 'Dodane', rejected: 'Odrzucone' };
export const statusBadge = (s) => h('span.badge.req-status', { 'data-status': s, testid: 'request-status', text: STATUS[s] || s });
export const nVotes = (n) => plural(n, 'osoba czeka', 'osoby czekają', 'osób czeka');
export const requestName = (r) => (r.artist ? `${r.artist} – ${r.title}` : r.title);

/** „Wykonawca - Tytuł” z pola wyszukiwania; bez myślnika całość to tytuł. Filtry pomijamy. */
export function splitPhrase(q) {
  const text = plainText(q).replace(/["„”]/g, '').trim();
  const m = /^(.+?)\s+[-–—]\s+(.+)$/.exec(text);
  return m ? { artist: m[1].trim(), title: m[2].trim() } : { artist: '', title: text };
}

/** Przycisk zgłoszenia; gość dostaje link do logowania. null, gdy zgłaszanie jest wyłączone. */
export function requestButton(q, cls = 'btn') {
  if (!session.features.has('requests')) return null;
  const sel = cls.split(' ').join('.');
  if (!session.user) return h(`a.${sel}`, { href: loginHref(), testid: 'request-login', text: 'Zaloguj się, żeby zgłosić brakujący utwór' });
  return h(`button.${sel}`, { type: 'button', testid: 'request-open', on: { click: () => requestDialog(splitPhrase(q)) } }, icon('plus'), 'Zgłoś brakujący utwór');
}

/** Wiersz „Nie ma tego, czego szukasz?” pod wynikami. */
export function requestHint(q) {
  const btn = requestButton(q, 'btn sm');
  return btn && h('div.request-hint', { testid: 'request-hint' }, h('span.muted', { text: 'Nie ma tego, czego szukasz?' }), btn);
}

export function requestDialog({ title = '', artist = '' } = {}, { onSent = null } = {}) {
  const t = field('request-title', 'Tytuł', { value: title, maxlength: 200, autocomplete: 'off' });
  const a = field('request-artist', 'Wykonawca', { value: artist, maxlength: 200, autocomplete: 'off', hint: 'Nie znasz? Zostaw puste.' });
  const n = field('request-note', 'Uwagi (opcjonalnie)', { multiline: true, maxlength: 500, placeholder: 'np. wersja koncertowa, rok, album' });
  const link = spotifyField('request-spotify-url', { title: () => t.value, onFound: (name) => { if (!t.value.trim()) { t.input.value = name; t.setError(''); look(); } },
    onKind: (list) => { if (t.el.hidden === list) return; t.el.hidden = a.el.hidden = list; t.setError(''); look(); } });
  const whole = () => !!link && isPlaylist(link.value);
  const hints = h('div', { testid: 'request-hints', 'aria-live': 'polite' });
  const btn = h('button.btn.primary', { type: 'submit', testid: 'request-send', text: 'Zgłoś' });
  const form = h('form.dialog-form', { testid: 'request-form', novalidate: true }, t.el, a.el, link?.el, hints, n.el, btn);
  let ctrl = null;

  const sent = (text) => {
    m.close();
    toast(text, { type: 'ok', timeout: 6000, action: onSent ? undefined : { label: 'Moje zgłoszenia', run: () => navigate('#/me/zgloszenia') } });
    onSent?.();
  };
  const failed = (e, prefix) => { if (e.status === 401) m.close(); actionFailed(e, prefix); };

  const trackHint = (x) => h('li', h('a.list-pick', { href: productHref(x), testid: 'request-track', on: { click: () => m.close() } },
    h('span.list-pick-cover', trackCover(x, 64)), h('span.t-text', h('span.t-title', { text: x.title }), h('span.t-sub', { text: x.artist })), icon('chevronRight')));
  const requestRow = (r) => {
    const vote = h('button.btn.sm', { type: 'button', testid: 'request-vote', text: 'Mnie też brakuje', 'aria-label': `Mnie też brakuje: ${requestName(r)}` });
    vote.addEventListener('click', async () => {
      vote.disabled = true;
      try { await accounts.voteRequest(r.id, true); sent('Dopisano Cię do zgłoszenia.'); } catch (e) { vote.disabled = false; failed(e, 'Nie udało się dopisać'); }
    });
    return h('li.request-same', { testid: 'request-same' }, h('span.t-text', h('span.t-title', { text: r.title }), h('span.t-sub', { text: [r.artist, nVotes(r.votes)].filter(Boolean).join(' · ') })),
      r.voted ? h('span.muted', { text: 'Już na to czekasz' }) : vote);
  };

  async function look() {
    ctrl?.abort();
    ctrl = new AbortController();
    const { signal } = ctrl;
    const title_ = t.value.trim(), artist_ = a.value.trim();
    if (whole() || title_.length < 2) { hints.replaceChildren(); return; }
    const find = (q) => api.tracks({ q, limit: 3 }, signal).then((r) => r.items);
    const [tracks, same] = await Promise.all([
      find(plainText(`${artist_} ${title_}`)).then((x) => (x.length || !artist_ ? x : find(plainText(title_)))),
      accounts.matchingRequests(title_, artist_, signal).then((r) => r.items),
    ].map((p) => p.catch(() => []))); // same podpowiedzi: bez nich zgłoszenie nadal działa
    if (signal.aborted) return;
    const waiting = same.filter((r) => !r.track);
    hints.replaceChildren(
      ...(tracks.length ? [h('h3', { text: 'Może to któryś z tych?' }), h('ul.list-picks', tracks.map(trackHint))] : []),
      ...(waiting.length ? [h('h3', { text: 'Ktoś już zgłosił' }), h('ul.list-picks', waiting.map(requestRow))] : []));
  }
  const soon = debounce(look, 350);
  t.input.addEventListener('input', () => { soon(); link?.recheck(); });
  a.input.addEventListener('input', soon);

  bindForm(form, btn, {
    check: () => (whole() ? [] : [required(t, 'Wpisz tytuł utworu.')]),
    send: async () => {
      const r = await accounts.requestTrack({ ...(whole() ? {} : { title: t.value.trim(), artist: a.value.trim() }), note: n.value.trim(), ...(link?.value ? { spotify: link.value } : {}) });
      sent(r.created ? 'Zgłoszono. Dziękujemy!' : `To już było zgłoszone, więc dopisaliśmy Cię. Razem: ${nVotes(r.votes)}.`);
    },
    onError: (e) => { if (e.status === 401) failed(e); if (link && e.status === 422 && /link|Spotify/i.test(e.message)) return [link, e.message]; return e.status === 409 ? [t, `${e.message}. Poszukaj go w wyszukiwarce.`] : null; },
  });
  if (!title) t.input.autofocus = true; else (artist ? n : a).input.autofocus = true;
  const m = openModal({ title: 'Zgłoś brakujący utwór', testid: 'request-dialog', onClose: () => ctrl?.abort(),
    body: [h('p.muted', { text: 'Zgłoszenia pokazują, na co czekacie. Nie możemy obiecać, że każdy utwór się pojawi.' }), link && h('p.muted', { text: 'Chcesz zgłosić całą playlistę? Wystarczy wkleić link do niej ze Spotify.' }), form] });
  look();
}
