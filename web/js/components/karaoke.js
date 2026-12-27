// Karaoke: podkład, duży tekst linijka po linijce i suwak wokalu do podpowiadania.
import { h, fmtTime, reducedMotion } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { partSlider } from './mixer.js';
import { playButton, keyOf } from './product.js';
import { player } from '../player.js';

const EARLY = 0.2;      // linijka zapala się chwilę przed śpiewem
const LONG_BREAK = 5;   // w dłuższej przerwie pokazujemy odliczanie

export function openKaraoke(t, variant, lines) {
  const before = { ...player.levels };
  const rows = lines.map((x) => {
    const b = h('button.kar-line', { type: 'button', text: x.text, tabindex: '-1' });
    b.addEventListener('click', () => { player.seek(Math.max(0, x.start - 0.5)); player.resume(); });
    return b;
  });
  const wait = h('div.kar-wait', { testid: 'karaoke-wait', 'aria-hidden': 'true' });
  const box = h('div.kar-lines', { testid: 'karaoke-lines', tabindex: '0', 'aria-label': 'Tekst piosenki' }, rows);
  const seek = h('input.range', { type: 'range', min: '0', max: '1', step: 'any', value: '0', 'aria-label': 'Pozycja w utworze', testid: 'karaoke-seek' });
  const time = h('span.p-time');
  const vocals = partSlider('vocals', 'Wokal');
  const full = h('button.icon-btn', { type: 'button', testid: 'karaoke-full', title: 'Pełny ekran', 'aria-label': 'Pełny ekran', hidden: !document.fullscreenEnabled }, icon('expand'));
  full.addEventListener('click', () => { if (document.fullscreenElement) document.exitFullscreen(); else modal.el.requestFullscreen().catch(() => {}); });
  let dragging = false;
  seek.addEventListener('input', () => { dragging = true; time.textContent = fmtTime(Number(seek.value) * player.duration); });
  seek.addEventListener('change', () => { dragging = false; player.seek(Number(seek.value) * player.duration); });

  let now = -2, lock = null;
  const draw = () => {
    const at = player.current && keyOf(player.current) === keyOf(variant) ? player.time : 0;
    if (!dragging) {
      const p = player.duration ? at / player.duration : 0;
      seek.value = String(p);
      seek.style.setProperty('--p', `${p * 100}%`);
      time.textContent = `${fmtTime(at)} / ${fmtTime(player.duration)}`;
      seek.setAttribute('aria-valuetext', time.textContent);
    }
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

  const modal = openModal({
    title: `${t.artist} – ${t.title}`, testid: 'karaoke',
    body: [wait, box],
    footer: [playButton(variant, { cls: 'play-btn', testid: 'karaoke-play' }), seek, time, vocals.el, full],
    onClose() {
      clearInterval(timer);
      vocals.destroy();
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
