// Karaoke: podkład, duży tekst linijka po linijce i suwak wokalu do podpowiadania.
import { h, fmtTime, reducedMotion } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { partSlider } from './mixer.js';
import { singer } from './duet.js';
import { playButton, keyOf, syncPlayState } from './product.js';
import { player } from '../player.js';

const EARLY = 0.2;      // linijka zapala się chwilę przed śpiewem
const LONG_BREAK = 5;   // w dłuższej przerwie pokazujemy odliczanie

/** Tekst linijka po linijce i odliczanie w dłuższej przerwie; `draw(sekunda)` ustawia miejsce. Z `onPick` linijki są przyciskami, a `duet` ({names, parts}) podpisuje, kto śpiewa. */
export function lyricsView(lines, onPick = null, duet = null) {
  const rows = lines.map((x, i) => {
    const part = duet?.parts[i] || 0, who = part && part !== duet.parts[i - 1] ? h('span.kar-who', { text: singer(duet, part) }) : null; // imię tylko tam, gdzie śpiewa ktoś inny niż przed chwilą
    const b = h(onPick ? 'button.kar-line' : 'div.kar-line', onPick ? { type: 'button', tabindex: '-1' } : {}, who, x.text);
    if (part) b.dataset.part = part;
    if (onPick) b.addEventListener('click', () => onPick(x));
    return b;
  });
  const wait = h('div.kar-wait', { testid: 'karaoke-wait', 'aria-hidden': 'true' });
  const box = h('div.kar-lines', { testid: 'karaoke-lines', tabindex: '0', 'aria-label': 'Tekst piosenki' }, rows);
  let now = -2;
  const draw = (at) => {
    let i = -1;
    while (i + 1 < lines.length && lines[i + 1].start - EARLY <= at) i++;
    const next = lines[i + 1], quiet = i < 0 || at > lines[i].end + 0.5;
    const left = next ? next.start - at : 0;
    wait.textContent = quiet && next && next.start - (i < 0 ? 0 : lines[i].end) > LONG_BREAK && left > 0.5 ? String(Math.ceil(left)) : '';
    rows.forEach((r, n) => { r.classList.toggle('now', n === i && !quiet); r.classList.toggle('past', n < i || (n === i && quiet)); });
    const focus = quiet && next ? i + 1 : Math.max(0, i);
    if (focus === now) return;
    now = focus;
    const r = rows[focus];
    box.scrollTo({ top: r.offsetTop - box.clientHeight / 2 + r.offsetHeight / 2, behavior: reducedMotion() ? 'auto' : 'smooth' });
  };
  return { els: [wait, box], draw };
}

/** `backing(on)` tworzy przełącznik podkładu (mixer.js) albo null; po zmianie dostajemy nową wersję utworu. `duet`: podział na głosy albo null. */
export function openKaraoke(t, variant, lines, backing = null, duet = null) {
  const before = { ...player.levels };
  const text = lyricsView(lines, (x) => { player.seek(Math.max(0, x.start - 0.5)); player.resume(); }, duet);
  const seek = h('input.range', { type: 'range', min: '0', max: '1', step: 'any', value: '0', 'aria-label': 'Pozycja w utworze', testid: 'karaoke-seek' });
  const time = h('span.p-time');
  const vocals = partSlider('vocals', 'Wokal');
  const full = h('button.icon-btn', { type: 'button', testid: 'karaoke-full', title: 'Pełny ekran', 'aria-label': 'Pełny ekran', hidden: !document.fullscreenEnabled }, icon('expand'));
  full.addEventListener('click', () => { if (document.fullscreenElement) document.exitFullscreen(); else modal.el.requestFullscreen().catch(() => {}); });
  let dragging = false;
  seek.addEventListener('input', () => { dragging = true; time.textContent = fmtTime(Number(seek.value) * player.duration); });
  seek.addEventListener('change', () => { dragging = false; player.seek(Number(seek.value) * player.duration); });

  const playOf = (v) => playButton(v, { cls: 'play-btn', testid: 'karaoke-play' });
  let play = playOf(variant);
  const status = h('span.kar-status.muted', { role: 'status', testid: 'karaoke-status' });
  const choice = backing?.({
    say: (text) => { status.textContent = text.startsWith('Gotowe') ? '' : text; },
    changed: (v) => {
      variant = v;
      const next = playOf(v), focused = document.activeElement === play;
      play.replaceWith(next);
      play = next;
      if (focused) next.focus();
      syncPlayState();
    },
  });

  let lock = null;
  const draw = () => {
    const at = player.current && keyOf(player.current) === keyOf(variant) ? player.time : 0;
    if (!dragging) {
      const p = player.duration ? at / player.duration : 0;
      seek.value = String(p);
      seek.style.setProperty('--p', `${p * 100}%`);
      time.textContent = `${fmtTime(at)} / ${fmtTime(player.duration)}`;
      seek.setAttribute('aria-valuetext', time.textContent);
    }
    text.draw(at);
  };

  const modal = openModal({
    title: `${t.artist} – ${t.title}`, testid: 'karaoke',
    body: text.els,
    footer: [play, seek, time, vocals.el, choice?.el, status, full].filter(Boolean),
    onClose() {
      clearInterval(timer);
      vocals.destroy();
      choice?.destroy();
      lock?.release().catch(() => {});
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      if (player.current && keyOf(player.current) === keyOf(variant)) player.pause();
      for (const [id, v] of Object.entries(before)) player.setLevel(id, v);
    },
  });
  modal.el.classList.add('karaoke');
  modal.el.parentElement.classList.add('karaoke-back');
  const timer = setInterval(draw, 80);
  navigator.wakeLock?.request('screen').then((l) => { lock = l; if (!modal.el.isConnected) l.release(); }).catch(() => {}); // ekran telefonu nie gaśnie
  player.setLevel('vocals', 0);
  player.setLevel('instrumental', 1);
  player.playTrack(variant);
  draw();
  modal.el.querySelector('[data-testid=karaoke-play]').focus();
  return modal;
}
