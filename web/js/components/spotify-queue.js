// „Odtwarzaj zgłoszenia ze Spotify”: przełącznik, po którym zgłoszenia z linkami grają jedno po drugim.
// Gra ramka Spotify (open.spotify.com/embed), sterowana komunikatami jak w jego iFrame API; skryptu Spotify nie wczytujemy, bo działałby z prawami administratora.
import { player } from '../player.js';
import { h, store } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { playlistBadge } from './spotify-link.js';

const SPOTIFY = 'https://open.spotify.com';
const START = 20000, TAIL = 5000, MAX_FAILS = 3; // ile czekamy na start i na kolejny utwór playlisty; po ilu błędach z rzędu przestajemy
const TAKE = [['1', '1 utwór'], ['3', '3 utwory'], ['5', '5 utworów'], ['10', '10 utworów'], ['0', 'całą']];

/** load() -> zgłoszenia z linkami w kolejności słuchania; label(r) -> {name, votes}; onChange(id grającego albo null). */
export function spotifyQueue({ signal, load, label, onChange, failed }) {
  const on = h('input', { type: 'checkbox', id: 'spotify-queue', testid: 'spotify-queue' });
  const where = h('div.muted', { testid: 'spotify-queue-where' }), name = h('div.request-name'), votes = h('div.muted'), hint = h('p.note.warn', { role: 'status', testid: 'spotify-queue-hint', hidden: true });
  const frameBox = h('div.spotify-frame');
  const btn = (testid, ic, text, click) => h('button.btn.sm', { type: 'button', testid, on: { click } }, icon(ic), h('span', { text }));
  const prevBtn = btn('spotify-queue-prev', 'prev', 'Poprzednie', () => back());
  const pauseBtn = btn('spotify-queue-pause', 'pause', 'Pauza', () => tell(paused ? 'resume' : 'pause'));
  const nextBtn = btn('spotify-queue-next', 'next', 'Następne', () => next());
  const take = h('select.field', { testid: 'spotify-queue-take', 'aria-label': 'Ile utworów zagrać z każdej playlisty' }, TAKE.map(([value, text]) => h('option', { value, text })));
  take.value = store.get('spotifyTake', '3');
  if (!take.value) take.value = '3';
  take.addEventListener('change', () => store.set('spotifyTake', take.value));
  const again = h('input', { type: 'checkbox', testid: 'spotify-queue-again' });
  again.checked = store.get('spotifyAgain', true) !== false;
  again.addEventListener('change', () => store.set('spotifyAgain', again.checked));
  const box = h('div.spotify-queue', { testid: 'spotify-queue-box', hidden: true }, where, name, votes, frameBox, hint,
    h('div.request-actions', prevBtn, pauseBtn, nextBtn),
    h('div.spotify-queue-options', h('label', 'Z playlisty graj ', take), h('label.check-row', again, h('span', { text: 'Po ostatnim zacznij od nowa' }))));
  const el = h('div', h('label.check-row', on, h('span', h('b', { text: 'Odtwarzaj zgłoszenia ze Spotify' }),
    h('span.muted', { text: 'Czekające zgłoszenia z linkami zagrają po kolei, tak jak na liście poniżej. Całe utwory słychać zwykle po zalogowaniu do Spotify w tej przeglądarce, a bez tego krótkie fragmenty. Muzyka gra, dopóki nie wyjdziesz z tego działu.' }))), box);

  let order = []; // zagrane w tej rundzie, na końcu bieżące
  let known = [], now = null, frame = null, turn = 0, timer = 0, tail = 0, fails = 0;
  let paused = false, moving = false, ready = false, heard = false, everHeard = false, peak = 0, songs = new Set();

  const tell = (command) => frame?.contentWindow?.postMessage({ command }, SPOTIFY);
  const say = (text) => { hint.textContent = text; hint.hidden = !text; };
  const drawPause = () => { pauseBtn.replaceChildren(icon(paused ? 'play' : 'pause'), h('span', { text: paused ? 'Wznów' : 'Pauza' })); };
  const quiet = () => { clearTimeout(timer); clearTimeout(tail); frame?.remove(); frame = null; };

  function stop(text) {
    turn++;
    quiet();
    now = null; order = []; moving = false;
    on.checked = false;
    box.hidden = true;
    onChange(null);
    if (text) toast(text, { timeout: 6000 });
  }

  /** Nowa ramka na każde zgłoszenie: zmiana adresu starej dopisywałaby się do historii przeglądarki. */
  function mount(r) {
    quiet();
    now = r; moving = paused = ready = heard = false; peak = 0; songs = new Set();
    order = [...order.filter((id) => id !== r.id), r.id];
    if (player.playing) player.pause();
    const l = label(r), total = Math.max(known.length, order.length);
    where.textContent = `${order.length} z ${total}`;
    name.replaceChildren(h('b', { testid: 'spotify-queue-name', text: l.name }), ...[playlistBadge(r)].filter(Boolean));
    votes.textContent = l.votes;
    prevBtn.disabled = order.length < 2;
    box.hidden = false;
    on.checked = true;
    drawPause(); say('');
    frame = h('iframe', { testid: 'spotify-queue-frame', title: `Spotify: ${l.name}`, allow: 'autoplay; encrypted-media', height: '152', src: `${SPOTIFY}/embed/${new URL(r.spotify.url).pathname.slice(1)}` });
    frameBox.replaceChildren(frame);
    timer = setTimeout(late, START);
    onChange(r.id);
  }
  /** Nic nie gra mimo czekania. Zanim cokolwiek zagrało, winna bywa blokada automatycznego odtwarzania. */
  function late() {
    if (heard) return;
    if (ready && !everHeard) say('Przeglądarka mogła zablokować odtwarzanie. Naciśnij ▶ w ramce Spotify, a kolejne zagrają same.');
    else fail();
  }
  function fail() {
    if (++fails >= MAX_FAILS) { fails = 0; stop('Spotify teraz nie odpowiada. Włącz odtwarzanie ponownie za chwilę.'); } else next();
  }

  async function fresh() {
    try { known = await load(); } catch (e) { if (e.name === 'AbortError') throw e; if (!known.length || e.status === 401 || e.status === 403) { failed(e, 'Nie udało się wczytać zgłoszeń'); throw e; } }
  }
  /** Lista jest za każdym razem świeża, więc nowe zgłoszenia dołączają same. */
  async function next() {
    const my = ++turn;
    moving = true;
    clearTimeout(timer); clearTimeout(tail);
    tell('pause');
    try { await fresh(); } catch { if (my === turn) stop(); return; }
    if (my !== turn) return;
    let r = known.find((x) => !order.includes(x.id));
    if (!r && known.length && order.length && again.checked) { order = []; [r] = known; }
    if (r) mount(r); else stop(known.length ? 'To już wszystkie zgłoszenia ze Spotify.' : 'Żadne z tych zgłoszeń nie ma działającego linku do Spotify.');
  }
  function back() {
    const r = known.find((x) => x.id === order.at(-2));
    order = order.slice(0, -1);
    if (r) { turn++; mount(r); } else prevBtn.disabled = true;
  }

  function ended() {
    const limit = +take.value;
    if (now.spotify.kind !== 'playlist' || (limit && songs.size >= limit)) { next(); return; }
    if (!tail) tail = setTimeout(() => { tail = 0; next(); }, TAIL); // playlista sama przechodzi dalej, chyba że to był jej ostatni utwór
  }
  addEventListener('message', (e) => {
    if (!frame || moving || e.origin !== SPOTIFY || e.source !== frame.contentWindow) return;
    const { type, payload: p = {} } = e.data || {};
    if (type === 'ready') { ready = true; tell('load_complete_ack'); tell('play'); }
    if (type === 'error') fail();
    if (type === 'playback_started') {
      clearTimeout(tail); tail = 0; peak = 0;
      songs.add(p.playingURI);
      if (now.spotify.kind === 'playlist' && +take.value && songs.size > +take.value) next();
    }
    if (type !== 'playback_update' || moving) return;
    if (!p.isPaused && p.position > 0 && !heard) { heard = everHeard = true; fails = 0; clearTimeout(timer); say(''); }
    if (heard && p.isPaused !== paused) { paused = p.isPaused; drawPause(); }
    if (p.duration > 0 && (p.position >= p.duration - 60 || (p.isPaused && p.position === 0 && peak >= p.duration - 2000))) ended();
    peak = Math.max(peak, p.position || 0);
  }, { signal });
  player.addEventListener('state', () => { if (now && !paused && player.playing) tell('pause'); }, { signal });
  on.addEventListener('change', () => { if (on.checked) next(); else stop(); });
  signal.addEventListener('abort', () => { turn++; quiet(); now = null; });

  /** Przycisk przy zgłoszeniu: słuchanie zaczyna się od niego. */
  function button(r) {
    if (!r.spotify || r.spotify.state === 'missing') return null;
    return h('button.btn.sm', { type: 'button', testid: 'request-play', 'aria-label': `Odtwórz ze Spotify: ${label(r).name}`, on: { click: () => { turn++; mount(r); } } }, icon('play'), 'Odtwórz');
  }
  return { el, button, get current() { return now?.id ?? null; } };
}
