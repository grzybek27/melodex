// Link do utworu w Spotify przy zgłoszeniu: pole, które od razu sprawdza link, i wiersz z wynikiem. Sprawdza serwer.
import { accounts } from '../accounts-api.js';
import { h, debounce } from '../util.js';
import { session } from '../session.js';
import { field } from './form.js';

const DIFFERENT = (title) => `Uwaga: link prowadzi do „${title}”. Sprawdź, czy to ten utwór.`;

/** Pole linku; null, gdy administrator je wyłączył. `title()` zwraca wpisany tytuł, `onFound(tytuł)` dostaje tytuł ze Spotify. */
export function spotifyField(id, { value = '', title, onFound = () => {}, always = false } = {}) {
  if (!always && !session.features.has('request-links')) return null;
  const f = field(id, 'Link do Spotify (opcjonalnie)', { value, type: 'url', inputmode: 'url', maxlength: 2000, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', placeholder: 'https://open.spotify.com/track/…', hint: 'W Spotify wybierz przy utworze Udostępnij, potem Kopiuj link do utworu.' });
  const info = h('p.spotify-info', { role: 'status', testid: `${id}-info` });
  f.el.append(info);
  let turn = 0;
  const say = (text, state = '') => { info.textContent = text; info.dataset.state = state; };
  async function check() {
    const url = f.value.trim(), my = ++turn;
    if (!url || url === value) { say(''); return; }
    say('Sprawdzanie linku…');
    try {
      const r = await accounts.checkLink(url, title().trim());
      if (my !== turn) return;
      if (r.state !== 'ok') { say('Spotify teraz nie odpowiada. Zapiszemy link i sprawdzimy go później.', 'warn'); return; }
      if (r.same === false) say(DIFFERENT(r.title), 'warn'); else say(`Link działa: „${r.title}”.`, 'ok');
      onFound(r.title);
    } catch (e) {
      if (my !== turn) return;
      say('');
      if (e.status === 422) f.setError(e.message); else say('Nie udało się sprawdzić linku. Sprawdzimy go przy wysyłaniu.', 'warn');
    }
  }
  const soon = debounce(check, 500);
  f.input.addEventListener('input', () => { turn++; say(''); soon(); });
  return { ...f, get value() { return f.value.trim(); }, recheck: () => { if (info.dataset.state) soon(); } };
}

/** Link przy zgłoszeniu; null, gdy go nie ma. */
export function spotifyLine(r) {
  const s = r.spotify;
  if (!s) return null;
  const name = s.title || r.title;
  return h('div.spotify-line', { testid: 'request-spotify' }, h('a', { href: s.url, target: '_blank', rel: 'noopener noreferrer', text: `Spotify: ${name}`, 'aria-label': `Otwórz w Spotify: ${name} (nowa karta)` }),
    s.state === 'missing' ? h('span.badge.warn', { text: 'Link nie działa' }) : s.state === 'unknown' ? h('span.badge.warn', { text: 'Link niesprawdzony' }) : s.same === false ? h('span.badge.warn', { text: 'Inny tytuł niż w zgłoszeniu' }) : null);
}
