// Ekran karaoke na telewizor: duży tekst i dźwięk. Steruje nim telefon (me-karaoke.js), z którym łączy się krótkim kodem, więc nie trzeba się tu logować.
import { accounts } from '../accounts-api.js';
import { h, fmtTime } from '../util.js';
import { icon } from '../components/icons.js';
import { lyricsView } from '../components/karaoke.js';
import { semitoneLabel } from '../components/product.js';
import { setTitle, shopName } from '../brand.js';
import { navigate } from '../router.js';
import { player } from '../player.js';

const PAIRED = 1000, ALONE = 2000;   // ms; polecenie z telefonu dociera najpóźniej po sekundzie

export async function tvView(root, { signal }) {
  setTitle('Karaoke');
  const app = document.getElementById('app');
  const body = h('div.tv-body', { testid: 'tv-body' }), song = h('div.tv-song', { testid: 'tv-song' }), note = h('p.tv-note', { role: 'status', testid: 'tv-note' });
  const full = h('button.icon-btn', { type: 'button', testid: 'tv-full', title: 'Pełny ekran', 'aria-label': 'Pełny ekran', hidden: !document.fullscreenEnabled, on: { click: () => (document.fullscreenElement ? document.exitFullscreen() : fullscreen()) } }, icon('expand'));
  const close = h('button.icon-btn', { type: 'button', testid: 'tv-close', title: 'Zamknij', 'aria-label': 'Zamknij ekran karaoke', on: { click: leave } }, icon('close'));
  const fill = h('i'), clock = h('span'), foot = h('footer.tv-foot', { hidden: true }, h('div.tv-progress', fill), clock);
  const el = h('section.tv', { testid: 'tv', 'aria-label': 'Karaoke na telewizorze' }, h('header.tv-head', song, full, close), body, note, foot);
  const before = { ...player.levels };

  let on = false, timer = 0, lock = null, fails = 0;
  let rev = -1, seeks = -1, trackId = null, loaded = null, text = null;   // co ekran już wykonał
  let from = null;          // skąd zagra utwór, który ekran pokazuje, ale jeszcze nie wczytał (strona odświeżona w czasie pauzy)
  let asked = 0;            // kiedy przyszło „graj”: zanim muzyka ruszy, to wczytywanie, a nie pauza
  let trouble = null;       // 'blocked' (przeglądarka czeka na kliknięcie) albo 'error'
  let heading = '', screen = '';          // co teraz widać, żeby nie budować tego co sekundę

  const fullscreen = () => document.documentElement.requestFullscreen?.().catch(() => {});
  const show = (id, ...kids) => { if (screen !== id) { screen = id; body.replaceChildren(...kids); } };
  const say = (t) => { if (note.textContent !== t) note.textContent = t; };

  function intro() {
    const start = h('button.btn.primary.tv-start', { type: 'button', testid: 'tv-start' }, icon('mic'), 'Włącz ekran karaoke');
    start.addEventListener('click', begin);
    show('intro', h('div.tv-card', h('h1', { text: 'Karaoke na dużym ekranie' }),
      h('p', { text: 'Tekst i muzyka będą tutaj, a piosenki wybierzesz na telefonie. Na tym urządzeniu nie musisz się logować.' }), start));
    return start;
  }

  /** Kliknięcie jest potrzebne: bez niego przeglądarka nie włączy później dźwięku. */
  async function begin() {
    fullscreen();
    navigator.wakeLock?.request('screen').then((l) => { lock = l; if (signal.aborted) l.release(); }).catch(() => {});
    try { if (!player.ctx) player._ensureGraph(); await player.ctx?.resume(); } catch { /* dźwięk włączy się później albo poprosi o OK */ }
    on = true;
    await open();
  }
  async function open() {
    clearTimeout(timer);
    try {
      const r = await accounts.tvOpen();
      fails = 0;
      if (!r.paired) apply(r);
      loop();
    } catch (e) { if (!signal.aborted) lost(e); }
  }
  function lost(e) {
    say(e.status ? e.message : 'Brak połączenia ze sklepem. Próbuję dalej…');
    timer = setTimeout(e.status === 401 || screen === 'intro' ? open : loop, 4000);
  }
  async function loop() {
    clearTimeout(timer);
    if (signal.aborted || !on) return;
    try {
      const r = await accounts.tvSync({ rev: Math.max(0, rev), state: stateNow(), position: loaded ? player.time : from ?? 0, duration: loaded ? player.duration : 0 }, signal);
      if (fails) say('');
      fails = 0;
      await apply(r);
      timer = setTimeout(loop, r.paired ? PAIRED : ALONE);
    } catch (e) {
      if (signal.aborted || e.name === 'AbortError') return;
      if (e.status === 401) { reset(); open(); return; }    // serwer uruchomił się od nowa i nie pamięta ekranu
      if (++fails < 3) timer = setTimeout(loop, ALONE); else lost(e);
    }
  }

  function stateNow() {
    if (trouble) return trouble;
    if (!loaded) return trackId == null ? 'idle' : from == null ? 'loading' : 'paused';
    if (player.audio.ended) return 'ended';
    if (player.playing) return player.audio.readyState < 3 ? 'loading' : 'playing';
    return player.active || Date.now() - asked < 3000 ? 'loading' : 'paused';
  }
  function reset() {
    if (loaded) player.stop();
    rev = seeks = -1;
    trackId = loaded = text = trouble = from = null;
    heading = '';
    song.replaceChildren();
    foot.hidden = true;
    say('');
  }

  async function apply(r) {
    if (!r.paired) {
      if (rev >= 0) reset();
      if (!r.code) return;
      show(`code-${r.code}`, h('div.tv-card', h('p', { text: 'Wpisz ten kod w telefonie' }), h('div.tv-code', { testid: 'tv-code', 'aria-label': [...r.code].join(' ') }, h('span', { text: r.code.slice(0, 3) }), h('span', { text: r.code.slice(3) })),
        h('p.tv-how', 'Na telefonie otwórz ', h('b', { text: shopName() }), ', zaloguj się i wejdź w ', h('b', { text: 'Moja muzyka' }), ', a potem ', h('b', { text: 'Karaoke na TV' }), '.')));
      return;
    }
    if (!r.track) {
      if (trackId != null) reset();
      rev = r.rev;
      show('ready', h('div.tv-card', h('h1', { text: 'Gotowe!' }), h('p', { testid: 'tv-who', text: `Ekranem steruje: ${r.who}. Wybierz piosenkę na telefonie.` })));
      return;
    }
    const other = r.track.id !== trackId;
    const under = `${r.track.artist}${r.semitones ? ` · ${semitoneLabel(r.semitones)}` : ''}`;
    if (heading !== `${r.track.id} ${under}`) { heading = `${r.track.id} ${under}`; song.replaceChildren(h('b', { text: r.track.title }), h('span', { text: under })); }
    if (!r.url) {       // nowy utwór czeka na plik w innej tonacji
      if (loaded) { player.stop(); loaded = null; }
      trackId = null;
      rev = r.rev;
      foot.hidden = true;
      show('making', h('div.tv-card', h('h1', { text: r.track.title }), h('p', { testid: 'tv-making' })));
      body.querySelector('p').textContent = `Przygotowuję tonację: ${semitoneLabel(r.want)} (${Math.round((r.progress || 0) * 100)}%)`;
      return;
    }
    if (other) {
      if (loaded) { player.stop(); loaded = null; }
      const { lines, duet } = await accounts.tvLines(r.track.id, signal);
      trackId = r.track.id;
      text = lyricsView(lines, null, duet);
      show(`song-${trackId}-${r.rev}`, h('div.tv-lines', text.els));
      foot.hidden = false;
      trouble = null;
    }
    if (r.rev !== rev || other) {
      const moved = r.seek.n !== seeks;
      const at = other ? r.position : moved ? r.seek.to : from ?? player.position;
      player.setLevel('instrumental', 1);
      player.setLevel('vocals', r.vocals / 100);
      if (r.playing) asked = Date.now();
      if (trouble === 'error') { player.stop(); loaded = null; }
      if (r.playing && r.url !== loaded) {
        trouble = from = null;
        loaded = r.url;
        player.playTrack({ ...r.track, _key: `${r.track.id}#mix${r.semitones || ''}`, format: 'flac', mix: true, stream_url: r.url }, at, { whole: true });
      } else if (!loaded) {
        from = at;
        text.draw(at);
      } else {
        if (moved) player.seek(r.seek.to);
        if (r.playing && !player.active) { trouble = null; player.resume(); } else if (!r.playing && player.active) player.pause();
      }
      seeks = r.seek.n;
      rev = r.rev;
    }
    if (trouble === 'blocked') return;
    say(trouble === 'error' ? 'Nie udało się odtworzyć tego utworu. Wybierz inny na telefonie.' : player.audio.ended && !r.playing ? 'Brawo! Wybierz następną piosenkę na telefonie.'
      : r.want != null ? `Zaraz zmienię tonację: ${semitoneLabel(r.want)}` : r.playing ? '' : 'Pauza');
  }
  /** Spacja i inne skróty sklepu zatrzymałyby muzykę bez wiedzy telefonu. */
  const onKey = (e) => { if (e.target === document.body && e.key.length === 1) e.stopImmediatePropagation(); };
  addEventListener('keydown', onKey, true);

  const onError = ({ detail }) => {
    if (!loaded) return;
    trouble = detail.track ? 'error' : 'blocked';
    if (trouble !== 'blocked') return;
    const ok = h('button.btn.primary.tv-start', { type: 'button', testid: 'tv-unblock', text: 'Naciśnij OK, żeby włączyć dźwięk', on: { click: () => { trouble = null; note.replaceChildren(); player.resume(); } } });
    note.replaceChildren(ok);
    ok.focus();
  };
  player.addEventListener('error', onError);

  const draw = setInterval(() => {
    if (!text || !loaded) return;
    const at = player.time, all = player.duration;
    text.draw(at);
    fill.style.width = `${all ? Math.min(100, (at / all) * 100) : 0}%`;
    clock.textContent = `${fmtTime(at)} / ${fmtTime(all)}`;
  }, 80);

  async function leave() {
    on = false;
    await accounts.tvClose().catch(() => {});
    navigate('#/');
  }

  const start = intro();
  app?.setAttribute('inert', '');
  document.body.append(el);
  start.focus();
  return () => {
    clearTimeout(timer);
    clearInterval(draw);
    player.removeEventListener('error', onError);
    removeEventListener('keydown', onKey, true);
    if (loaded) player.stop();
    for (const [id, v] of Object.entries(before)) player.setLevel(id, v);
    lock?.release().catch(() => {});
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    app?.removeAttribute('inert');
    el.remove();
  };
}
