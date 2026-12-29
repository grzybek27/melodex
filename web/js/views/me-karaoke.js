// „Karaoke na TV”: telefon jako pilot. Telewizor pokazuje kod (tv.js), tutaj wybiera się piosenkę, pauzę, tonację i głośność wokalu.
import { accounts } from '../accounts-api.js';
import { h, clamp, debounce, fmtTime, fmtNum, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { trackCover } from '../components/cover.js';
import { copyField } from '../components/copy-field.js';
import { semitoneLabel } from '../components/product.js';
import { toastError } from '../components/toast.js';
import { parseHash, replaceQuery } from '../router.js';
import { session } from '../session.js';

const POLL = 1500, KEYS = 6;
const EMPTY = { off: 'Separacja wokalu jest wyłączona, więc nie ma z czego zrobić podkładu.', offline: 'Kontener separacji nie odpowiada, więc nie wiadomo, które utwory są gotowe. Spróbuj za chwilę.' };

export async function karaokeRemote(body, signal, { query }) {
  let state = await accounts.remote(signal), at = Date.now(), timer = 0, dragging = false, turn = 0;
  let wish = Number(query?.get('utwor')) || null;     // utwór, z którego strony ktoś tu przyszedł
  const panel = h('section.card-panel.remote', { testid: 'remote' }), pick = h('section.card-panel.remote-pick', { testid: 'remote-pick' });
  body.append(panel, pick);

  /** Odpowiedź na polecenie jest nowsza niż ta, którą właśnie niesie odpytywanie. */
  const take = (s) => { state = s; at = Date.now(); draw(); };
  async function run(work, failed) {
    const my = ++turn;
    try { const s = await work(); if (my === turn && !signal.aborted) take(s); return true; } catch (e) {
      if (signal.aborted) return false;
      toastError(e, failed);
      if (e.status === 409 || e.status === 403) poll();
      return false;
    }
  }
  const send = (d) => run(() => accounts.remoteDo(d), 'Telewizor nie dostał polecenia');
  async function poll() {
    clearTimeout(timer);
    if (signal.aborted) return;
    const my = turn;
    if (state.paired && !document.hidden) {
      try { const s = await accounts.remote(signal); if (my === turn) take(s); } catch (e) { if (e.name === 'AbortError') return; }
    }
    if (!signal.aborted) { clearTimeout(timer); timer = setTimeout(poll, POLL); }
  }
  signal.addEventListener('abort', () => { clearTimeout(timer); clearInterval(ticker); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); }, { signal });

  // ---------- łączenie ----------
  function connect() {
    const code = h('input.field.remote-code', { type: 'text', inputMode: 'numeric', autocomplete: 'off', maxLength: 7, id: 'remote-code', testid: 'remote-code', placeholder: '000 000' });
    const error = h('p.field-error', { role: 'alert', testid: 'remote-error' });
    const go = h('button.btn.primary', { type: 'submit', testid: 'remote-pair', text: 'Połącz' });
    const form = h('form.remote-form', h('label.label', { for: 'remote-code', text: 'Kod z telewizora' }), h('div.remote-row', code, go), error);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const digits = code.value.replace(/\D/g, '');
      if (digits.length !== 6) { error.textContent = 'Kod ma 6 cyfr.'; code.focus(); return; }
      go.disabled = true;
      error.textContent = '';
      try { turn++; take(await accounts.remotePair(digits)); await wished(); poll(); } catch (x) { if (!signal.aborted) { error.textContent = x.message; code.select(); } } finally { go.disabled = false; }
    });
    return [h('h2', { text: 'Połącz telewizor' }),
      h('ol.remote-steps',
        h('li', 'W przeglądarce telewizora otwórz ten adres:', copyField('tv', { label: 'Adres ekranu karaoke', testid: 'remote-address' })),
        h('li', 'Naciśnij tam „Włącz ekran karaoke”. Pojawi się kod.'), h('li', 'Wpisz ten kod tutaj.')),
      form,
      h('p.hint', { text: 'Telewizor nie ma przeglądarki? Podłącz do niego laptopa i otwórz ten adres na laptopie.' })];
  }

  // ---------- pilot ----------
  const range = (testid, label, max, step) => h('input.range', { type: 'range', min: '0', max: String(max), step: String(step), testid, 'aria-label': label });
  const fill = (el) => el.style.setProperty('--p', `${(Number(el.value) / Number(el.max || 1)) * 100}%`);
  const btn = (testid, ic, label, click, cls = 'icon-btn') => h(`button.${cls}`, { type: 'button', testid, 'aria-label': label, title: label, on: { click } }, icon(ic));
  const link = h('p.remote-link', { role: 'status', testid: 'remote-link' });
  const art = h('div.remote-art'), title = h('b', { testid: 'remote-title' }), artist = h('span.muted'), what = h('p.muted', { role: 'status', testid: 'remote-state' });
  const seek = range('remote-seek', 'Pozycja w utworze', 1, 1), time = h('span.p-time');
  const play = btn('remote-play', 'pause', 'Pauza', () => send({ playing: !going() }), 'play-btn');
  const again = btn('remote-again', 'prev', 'Od początku', () => send({ seek: 0, playing: true }));
  const vocals = range('remote-vocals', 'Głośność wokalu', 100, 5), loud = h('output.practice-value');
  const down = h('button.btn', { type: 'button', testid: 'remote-key-down', 'aria-label': 'Niżej o pół tonu', text: '−', on: { click: () => key(-1) } });
  const up = h('button.btn', { type: 'button', testid: 'remote-key-up', 'aria-label': 'Wyżej o pół tonu', text: '+', on: { click: () => key(1) } });
  const tone = h('output.remote-tone', { testid: 'remote-key' });
  /** Ktoś mógł zatrzymać muzykę na samym telewizorze. */
  const going = () => state.playing && state.state !== 'paused';
  const keyNow = () => state.want ?? state.semitones;
  const key = (d) => send({ semitones: clamp(keyNow() + d, -KEYS, KEYS) });
  seek.addEventListener('input', () => { dragging = true; time.textContent = `${fmtTime(Number(seek.value))} / ${fmtTime(state.duration)}`; fill(seek); });
  seek.addEventListener('change', () => { dragging = false; send({ seek: Number(seek.value) }); });
  let sliding = false;
  vocals.addEventListener('input', () => { sliding = true; loud.textContent = `${vocals.value}%`; fill(vocals); });
  vocals.addEventListener('change', async () => { await send({ vocals: Number(vocals.value) }); sliding = false; });
  const end = h('button.btn.ghost', { type: 'button', testid: 'remote-end', text: 'Rozłącz telewizor' });
  end.addEventListener('click', async () => { turn++; try { await accounts.remoteEnd(); take({ paired: false }); panel.querySelector('[data-testid=remote-code]')?.focus(); } catch (e) { toastError(e, 'Nie udało się rozłączyć'); } });
  const now = h('div.remote-now', h('div.remote-song', art, h('div', title, artist)), what,
    h('div.remote-seek', seek, time),
    h('div.remote-keys', again, play),
    h('div.remote-tools', h('label.mix-part', h('span.label', { text: 'Wokal' }), vocals, loud),
      session.features.has('pitch') ? h('div.remote-tone-box', { role: 'group', 'aria-label': 'Tonacja' }, h('span.label', { text: 'Tonacja' }), down, tone, up) : null));
  const none = h('p.muted', { testid: 'remote-none', text: 'Wybierz piosenkę z listy poniżej. Zagra od razu na telewizorze.' });
  const remote = [h('div.remote-top', link, end), none, now];

  const tick = () => {
    if (!state.paired || !state.track || dragging) return;
    const pos = clamp(state.position + (state.state === 'playing' && state.playing ? (Date.now() - at) / 1000 : 0), 0, state.duration || Infinity);
    seek.max = String(Math.max(1, Math.round(state.duration)));
    seek.value = String(pos);
    fill(seek);
    time.textContent = `${fmtTime(pos)} / ${fmtTime(state.duration)}`;
    seek.setAttribute('aria-valuetext', time.textContent);
  };
  const ticker = setInterval(tick, 250);

  let shown = null, drawn = null;
  function draw() {
    if (shown !== state.paired) {
      shown = state.paired;
      panel.replaceChildren(...(shown ? remote : connect()));
      pick.hidden = !shown;
      if (shown) search();
    }
    if (!shown) return;
    link.textContent = state.online ? 'Połączono z telewizorem' : 'Telewizor nie odpowiada. Sprawdź, czy jest włączony i czy ekran karaoke jest nadal otwarty.';
    link.classList.toggle('warn', !state.online);
    none.hidden = !!state.track;
    now.hidden = !state.track;
    if (!state.track) return;
    if (drawn !== state.track.id) { drawn = state.track.id; title.textContent = state.track.title; artist.textContent = state.track.artist; art.replaceChildren(trackCover(known.get(state.track.id) || state.track)); }
    const label = going() ? 'Pauza' : 'Graj';
    if (play.title !== label) { play.replaceChildren(icon(going() ? 'pause' : 'play')); play.title = label; play.setAttribute('aria-label', label); }
    what.textContent = state.error || (state.want != null ? `Przygotowuję tonację: ${semitoneLabel(state.want)} (${Math.round((state.progress || 0) * 100)}%)`
      : state.state === 'blocked' ? 'Telewizor czeka: naciśnij na nim OK, żeby włączyć dźwięk.' : state.state === 'error' ? 'Telewizor nie może odtworzyć tego utworu. Wybierz inny.'
        : state.state === 'ended' ? 'Koniec utworu' : !going() ? 'Pauza' : state.state === 'loading' ? 'Wczytuję…' : 'Gra na telewizorze');
    if (!sliding) { vocals.value = String(state.vocals); loud.textContent = `${state.vocals}%`; fill(vocals); }
    tone.textContent = semitoneLabel(keyNow());
    down.disabled = keyNow() <= -KEYS;
    up.disabled = keyNow() >= KEYS;
    rows.querySelectorAll('li').forEach((li) => li.classList.toggle('on', Number(li.dataset.id) === state.track.id));
    tick();
  }

  // ---------- wybór piosenki ----------
  const known = new Map();
  const q = h('input.field', { type: 'search', testid: 'remote-search', placeholder: 'Szukaj piosenki', 'aria-label': 'Szukaj piosenki do karaoke' });
  const count = h('p.muted', { role: 'status', testid: 'remote-count' }), rows = h('ol.remote-list', { testid: 'remote-list' });
  const more = h('button.btn', { type: 'button', testid: 'remote-more', text: 'Pokaż więcej', hidden: true, on: { click: () => search(rows.children.length) } });
  pick.append(h('h2', { text: 'Piosenki do karaoke' }), q, count, rows, more);
  let ask = 0;
  async function search(offset = 0) {
    const my = ++ask;
    let found;
    try { found = await accounts.remoteTracks(q.value.trim(), offset, signal); } catch (e) { if (e.name !== 'AbortError' && my === ask) count.textContent = e.message; return; }
    if (my !== ask || signal.aborted) return;
    found.items.forEach((t) => known.set(t.id, t));
    const made = found.items.map(row);
    if (offset) rows.append(...made); else rows.replaceChildren(...made);
    count.textContent = EMPTY[found.state] || (found.total ? `Gotowe do śpiewania: ${fmtNum(found.total)}` : q.value.trim() ? 'Nic takiego nie jest gotowe do karaoke. Utwór musi być rozdzielony na wokal i podkład i mieć tekst z czasami.' : 'Nie ma jeszcze utworów do karaoke. Utwór musi być rozdzielony na wokal i podkład i mieć tekst z czasami.');
    more.hidden = rows.children.length >= found.total;
    if (offset) made[0]?.querySelector('button')?.focus();
    if (state.paired) draw();
  }
  q.addEventListener('input', debounce(() => search(), 250));
  const row = (t) => h('li', { dataset: { id: String(t.id) } }, h('button.remote-pick-btn', { type: 'button', testid: 'remote-choose', 'aria-label': `Śpiewaj: ${trackLabel(t)}`, on: { click: () => choose(t.id) } },
    trackCover(t), h('span.remote-names', h('b', { text: t.title }), h('span.muted', { text: t.artist })), icon('play')));

  /** Zapamiętana tonacja konta od razu, więc śpiewający nie ustawia jej za każdym razem. */
  async function choose(id) {
    const own = session.keys.get(id);
    if (await send({ track_id: id, ...(own && Math.abs(own) <= KEYS && session.features.has('pitch') ? { semitones: own } : {}) })) panel.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
  async function wished() {
    if (!wish || !state.paired) return;
    const id = wish;
    wish = null;
    if (parseHash().path === '/me/karaoke') replaceQuery(new URLSearchParams());     // odświeżenie strony nie puści utworu drugi raz
    await choose(id);
  }

  draw();
  await wished();
  poll();
  return () => { clearTimeout(timer); clearInterval(ticker); };
}
