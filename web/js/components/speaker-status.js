// Status nagłośnienia: czy odtwarzacz odpowiada, czy działa na nim Spotify i czy karta dźwiękowa wykryła wtyczkę (docs/API.md, `Link`).
import { accounts } from '../accounts-api.js';
import { h, fmtAgo } from '../util.js';
import { icon } from './icons.js';

const EVERY = 15000;
/** Stan: [rodzaj, tytuł, co z tym zrobić]. */
const STATES = {
  ready: ['ok', 'Nagłośnienie połączone', () => 'Gotowe do grania.'],
  playing: ['ok', 'Nagłośnienie gra', ({ song }) => [song?.artist, song?.title].filter(Boolean).join(' – ')],
  elsewhere: ['warn', 'Spotify gra na innym urządzeniu', () => 'Odtwarzacz odpowiada, ale dźwięk nie idzie na głośniki. W aplikacji Spotify wybierz odtwarzacz sklepu.'],
  unplugged: ['warn', 'Nie wykryto kabla od głośników', () => 'Odtwarzacz działa, ale karta dźwiękowa nie widzi wtyczki w wybranym gnieździe. Sprawdź kabel. Jeśli głośniki grają, możesz to pominąć, bo nie każda karta wykrywa wtyczkę poprawnie.'],
  no_spotify: ['bad', 'Spotify na odtwarzaczu nie działa', () => 'Kontener odpowiada, ale aplikacja Spotify jest wyłączona. Zwykle wraca sama po chwili; jeśli nie, uruchom kontener ponownie.'],
  refused: ['bad', 'Odtwarzacz odrzucił login lub hasło', () => 'Administrator musi wpisać je ponownie w ustawieniach nagłośnienia.'],
  offline: ['bad', 'Brak połączenia z nagłośnieniem', ({ seen }) => `Sprawdź, czy kontener odtwarzacza jest włączony.${seen ? ` Ostatnio odpowiedział ${fmtAgo(seen)}.` : ''}`],
};

export function speakerStatus(signal) {
  const title = h('b', { testid: 'speaker-status-title', text: 'Sprawdzanie nagłośnienia…' }), text = h('span.muted'), where = h('span.muted', { testid: 'speaker-status-where' });
  const again = h('button.btn.sm', { type: 'button', testid: 'speaker-check', 'aria-label': 'Sprawdź nagłośnienie teraz' }, icon('refresh'), 'Sprawdź');
  const el = h('div.speaker-status', { testid: 'speaker-status' }, h('i.speaker-dot', { 'aria-hidden': 'true' }), h('div', { role: 'status' }, title, text, where), again);
  let timer = 0, closed = false, busy = false;

  function draw(link) {
    const [kind, name, hint] = (link && STATES[link.state]) || ['', 'Stan nagłośnienia jest nieznany', () => ''];
    el.dataset.kind = kind;
    // Tylko prawdziwa zmiana, żeby czytnik ekranu nie powtarzał tego samego co 15 sekund.
    const put = (node, value) => { if (node.textContent !== value) node.textContent = value; node.hidden = !value; };
    put(title, name);
    put(text, link ? hint(link) : '');
    put(where, link ? [link.name, link.output].filter(Boolean).join(' · ') : '');
  }
  async function check(fresh = false) {
    if (busy || closed) return;
    clearTimeout(timer);
    if (fresh || !document.hidden) {
      busy = true;
      try { const { link } = await accounts.speakerStatus(fresh, signal); if (!closed) draw(link); } catch { if (!closed && !signal.aborted) draw(null); } finally { busy = false; }
    }
    if (!closed && !signal.aborted) timer = setTimeout(check, EVERY);
  }
  again.addEventListener('click', async () => {
    again.disabled = true;
    await check(true);
    again.disabled = false;
    if (document.activeElement === document.body) again.focus({ preventScroll: true });
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) check(); }, { signal });
  function close() { closed = true; clearTimeout(timer); }
  signal.addEventListener('abort', close);
  check();
  return { el, close };
}
