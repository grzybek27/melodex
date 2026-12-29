// Odsłuch zgłoszeń. Z połączonym odtwarzaczem gra serwer przez nagłośnienie, a ta strona jest tylko pilotem; bez niego gra przeglądarka (spotify-queue.js).
import { accounts } from '../accounts-api.js';
import { h, fmtNum, fmtTime, plural } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { playlistBadge } from './spotify-link.js';
import { spotifyQueue } from './spotify-queue.js';

const BUSY = 2000, IDLE = 15000;    // drugi komputer też może włączyć odsłuch, więc pytamy i wtedy, gdy nic nie gra
const TAKE = [1, 3, 5, 10, 20];
export const SPEAKER_CHANGED = 'melodex:speaker';

/** filter() -> {q, status, sort} listy; connect(): przejście do połączenia, tylko u administratora. Reszta jak w spotifyQueue. */
export function listenQueue({ signal, filter, connect, ...rest }) {
  const el = h('div'); let active = null, turn = 0;
  const hint = connect && h('p.hint', { testid: 'speaker-hint' }, 'Muzyka ma grać z głośników sklepu, także po zamknięciu tej strony? ', h('button.link-btn', { type: 'button', testid: 'speaker-connect', text: 'Połącz nagłośnienie', on: { click: connect } }));
  async function pick() {
    const my = ++turn;
    let first;
    try { first = await accounts.speaker(signal); } catch (e) { if (my === turn) rest.failed(e, 'Nie udało się sprawdzić odsłuchu'); return; }
    if (my !== turn || signal.aborted) return;
    active?.close();
    rest.onChange(null);
    active = first.configured ? remote({ signal, filter, first, ...rest }) : spotifyQueue({ signal, ...rest });
    el.replaceChildren(active.el, ...(first.configured || !hint ? [] : [hint]));
  }
  pick();
  addEventListener(SPEAKER_CHANGED, pick, { signal });
  /** Przycisk przy zgłoszeniu: słuchanie zaczyna się od niego. */
  function button(r) {
    if (!r.spotify || r.spotify.state === 'missing') return null;
    return h('button.btn.sm', { type: 'button', testid: 'request-play', 'aria-label': `Odtwórz ze Spotify: ${rest.label(r).name}`, on: { click: () => active?.play(r) } }, icon('play'), 'Odtwórz');
  }
  return { el, button, get current() { return active?.current ?? null; } };
}

function remote({ signal, filter, first, label, onChange, failed }) {
  const on = h('input', { type: 'checkbox', id: 'spotify-queue', testid: 'spotify-queue' });
  const where = h('div.muted', { testid: 'spotify-queue-where' }), name = h('div.request-name'), votes = h('div.muted');
  const song = h('div.speaker-song', { testid: 'speaker-song' }), bar = h('i'), clock = h('span.muted');
  const progress = h('div.speaker-progress', h('div.progress', bar), clock);
  const hint = h('p.note.warn', { role: 'status', testid: 'spotify-queue-hint', hidden: true });
  const btn = (testid, ic, text, click) => h('button.btn.sm', { type: 'button', testid, on: { click } }, icon(ic), h('span', { text }));
  const prevBtn = btn('spotify-queue-prev', 'prev', 'Poprzednie', () => send(() => accounts.speakerDo('previous')));
  const pauseBtn = btn('spotify-queue-pause', 'pause', 'Pauza', () => send(() => accounts.speakerDo(s.state === 'paused' ? 'resume' : 'pause')));
  const nextBtn = btn('spotify-queue-next', 'next', 'Następne', () => send(() => accounts.speakerDo('next')));
  const take = h('select.field', { testid: 'spotify-queue-take', 'aria-label': 'Ile utworów zagrać z każdej playlisty' }, TAKE.map((n) => h('option', { value: n, text: plural(n, 'utwór', 'utwory', 'utworów') })));
  const again = h('input', { type: 'checkbox', testid: 'spotify-queue-again' });
  take.addEventListener('change', () => send(() => accounts.setSpeaker({ take: +take.value })));
  again.addEventListener('change', () => send(() => accounts.setSpeaker({ again: again.checked })));
  const box = h('div.spotify-queue', { testid: 'spotify-queue-box', hidden: true }, where, name, votes, song, progress, hint,
    h('div.request-actions', prevBtn, pauseBtn, nextBtn),
    h('div.spotify-queue-options', h('label', 'Z playlisty graj ', take), h('label.check-row', again, h('span', { text: 'Po ostatnim zacznij od nowa' }))));
  const note = h('p.note', { role: 'status', testid: 'speaker-note', hidden: true });
  const el = h('div', h('label.check-row', on, h('span', h('b', { text: 'Odtwarzaj zgłoszenia przez nagłośnienie' }),
    h('span.muted', { text: 'Czekające zgłoszenia z linkami do Spotify zagrają po kolei z głośników podłączonych do serwera, tak jak na liście poniżej. Muzyka gra dalej po zamknięciu tej strony, dopóki ktoś z obsługi jej nie wyłączy.' }))), note, box);

  let s = first, at = Date.now(), timer = 0, turn = 0, closed = false;
  const tick = () => {
    if (!s.song) return;
    const pos = Math.min(s.song.length || Infinity, s.song.position + (s.state === 'playing' ? (Date.now() - at) / 1000 : 0));
    bar.style.width = `${s.song.length ? (pos / s.song.length) * 100 : 0}%`;
    clock.textContent = s.song.length ? `${fmtTime(pos)} / ${fmtTime(s.song.length)}` : fmtTime(pos);
  };
  function draw(x) {
    s = x; at = Date.now();
    on.checked = s.on;
    note.textContent = s.on ? '' : s.note || ''; note.hidden = s.on || !s.note;
    box.hidden = !s.on;
    if (document.activeElement !== take) take.value = String(s.take);
    again.checked = s.again;
    const r = s.request;
    onChange(s.on && r ? r.id : null);
    if (s.on) {
      const l = r && label(r);
      where.textContent = r ? `${fmtNum(s.done)} z ${fmtNum(s.total)}` : 'Wybieranie zgłoszenia…';
      name.replaceChildren(...(r ? [h('b', { testid: 'spotify-queue-name', text: l.name }), r.kind === 'playlist' && playlistBadge({ spotify: { kind: r.kind } })].filter(Boolean) : []));
      votes.textContent = l?.votes || '';
      song.textContent = s.song ? `Teraz gra: ${[s.song.artist, s.song.title].filter(Boolean).join(' – ')}` : s.state === 'starting' && r ? 'Włączanie…' : '';
      progress.hidden = !s.song;
      hint.textContent = s.error || (s.elsewhere ? 'Spotify gra teraz na innym urządzeniu, a nie na serwerze. W aplikacji Spotify wybierz odtwarzacz sklepu.' : ''); hint.hidden = !hint.textContent;
      const paused = s.state === 'paused';
      pauseBtn.replaceChildren(icon(paused ? 'play' : 'pause'), h('span', { text: paused ? 'Wznów' : 'Pauza' }));
      pauseBtn.disabled = !['playing', 'paused'].includes(s.state);
      prevBtn.disabled = s.done < 2;
      tick();
    }
    plan();
  }
  function plan() {
    clearTimeout(timer);
    if (!closed && !signal.aborted) timer = setTimeout(poll, s.on ? BUSY : IDLE);
  }
  async function poll() {
    if (document.hidden) { plan(); return; }
    const my = turn;
    try {
      const x = await accounts.speaker(signal);
      if (closed || my !== turn) return;
      if (x.configured) draw(x); else dispatchEvent(new Event(SPEAKER_CHANGED));
    } catch (e) { if (e.status === 401 || e.status === 403) failed(e, 'Nie udało się sprawdzić odsłuchu'); else plan(); }
  }
  async function send(ask) {
    const my = ++turn;
    clearTimeout(timer);
    try { const x = await ask(); if (!closed && my === turn) draw(x); } catch (e) { if (!closed && my === turn) draw(s); failed(e, 'Odtwarzacz nie wykonał polecenia'); }
  }
  const start = (more) => send(() => accounts.setSpeaker({ on: true, ...filter(), ...more }));
  on.addEventListener('change', () => { if (on.checked) start(); else send(() => accounts.setSpeaker({ on: false })); });
  const second = setInterval(tick, 1000);
  const wake = () => { if (!document.hidden && !closed) poll(); };
  document.addEventListener('visibilitychange', wake, { signal });
  function close() { closed = true; clearTimeout(timer); clearInterval(second); }
  signal.addEventListener('abort', close);
  draw(first);
  return { el, close, play: (r) => { start({ id: r.id }); toast('Za chwilę zagra z głośników'); }, get current() { return s.on && s.request ? s.request.id : null; } };
}
