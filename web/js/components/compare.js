// Przełączanie się między kilkoma nagraniami w tym samym miejscu utworu. Osobny odtwarzacz: nie liczy odsłuchów i niczego nie zmienia w tym głównym.
import { h, clamp, fmtTime } from '../util.js';
import { player } from '../player.js';
import { icon, setIcon } from './icons.js';

const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
export const letterOf = (i) => LETTERS[i] || String(i + 1);

/** `sources`: [{src, name}], src od razu albo jako obietnica. Zwraca {el, button(i), stop()}; button(i) to „Słuchaj” przy i-tym pliku. */
export function comparePlayer(sources) {
  const audios = sources.map(() => { const a = new Audio(); a.preload = 'metadata'; a.volume = player.audio.volume; return a; });
  sources.forEach((s, i) => Promise.resolve(s.src).then((src) => { if (!dead) audios[i].src = src; }).catch(() => fail(i)));
  let now = 0, dead = false, want = false, turn = 0;
  const toggle = h('button.play-btn', { type: 'button', testid: 'compare-play' }, icon('play'));
  const seek = h('input', { type: 'range', min: '0', max: '100', step: '0.1', value: '0', testid: 'compare-seek', 'aria-label': 'Miejsce w utworze' });
  const time = h('span.p-time', { text: '0:00' }), which = h('span', { role: 'status', testid: 'compare-now' });
  const el = h('div.compare-player', { testid: 'compare-player' }, toggle, h('div.compare-line', which, h('div.compare-seek', seek, time)));
  const buttons = sources.map((s, i) => h('button.btn.sm.compare-pick', { type: 'button', testid: 'compare-pick', on: { click: () => (i === now && want ? pause() : pick(i)) } }));

  const length = () => (Number.isFinite(audios[now].duration) ? audios[now].duration : 0);
  function fail(i) { if (dead) return; buttons[i].disabled = true; buttons[i].textContent = 'Nie da się odtworzyć'; if (i === now) { want = false; draw(); } }
  function draw() {
    setIcon(toggle, want ? 'pause' : 'play');
    toggle.setAttribute('aria-label', want ? 'Pauza' : 'Odtwórz');
    which.textContent = `${want ? 'Gra' : 'Wybrany'}: ${letterOf(now)}${sources[now].name ? ` · ${sources[now].name}` : ''}`;
    buttons.forEach((b, i) => {
      if (b.disabled) return;
      b.setAttribute('aria-pressed', String(i === now));
      b.replaceChildren(icon(i === now && want ? 'pause' : 'play'), `Słuchaj ${letterOf(i)}`);
    });
    tick();
  }
  function tick() {
    const a = audios[now];
    seek.max = String(length() || 100);
    if (document.activeElement !== seek || want) seek.value = String(a.currentTime);
    seek.setAttribute('aria-valuetext', `${fmtTime(a.currentTime)} z ${fmtTime(length())}`);
    time.textContent = `${fmtTime(a.currentTime)} / ${fmtTime(length())}`;
  }
  async function play() {
    const my = ++turn, a = audios[now];
    want = true;
    player.audio.pause();
    draw();
    try { await a.play(); } catch (e) { if (my === turn && !dead) { want = false; if (e.name !== 'AbortError' && a.error) fail(now); else draw(); } return; }
    if (my === turn) audios.forEach((x) => { if (x !== a) x.pause(); }); // poprzedni milknie dopiero, gdy ten naprawdę gra
  }
  function pause() { turn++; want = false; audios.forEach((a) => a.pause()); draw(); }
  function pick(i) {
    const at = audios[now].currentTime, next = audios[i];
    now = i;
    const set = () => { if (!dead) next.currentTime = clamp(at, 0, Math.max(0, (next.duration || at) - 0.1)); };
    if (next.readyState) set(); else next.addEventListener('loadedmetadata', set, { once: true });
    play();
  }
  audios.forEach((a, i) => {
    a.addEventListener('timeupdate', () => { if (i === now) tick(); });
    a.addEventListener('durationchange', () => { if (i === now) tick(); });
    a.addEventListener('ended', () => { if (i === now) pause(); });
    a.addEventListener('error', () => fail(i));
  });
  toggle.addEventListener('click', () => (want ? pause() : play()));
  seek.addEventListener('input', () => { audios[now].currentTime = Number(seek.value); });
  const outside = () => pause(); // ktoś włączył główny odtwarzacz
  player.audio.addEventListener('play', outside);
  draw();
  return { el, button: (i) => buttons[i], stop() { dead = true; player.audio.removeEventListener('play', outside); audios.forEach((a) => { a.pause(); a.removeAttribute('src'); a.load(); }); } };
}
