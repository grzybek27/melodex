// Okno „Graj bez przerw” na stronie listy: co gra, co będzie następne i jak długie są przejścia. Zamknięcie okna kończy granie.
import { h, fmtTime, nTracks, store } from '../util.js';
import { session } from '../session.js';
import { Gapless } from '../gapless.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { trackCover } from './cover.js';

const FADES = [[0, 'Bez przejścia'], [3, 'Krótkie (3 s)'], [6, 'Zwykłe (6 s)'], [10, 'Długie (10 s)']];
const shuffled = (a) => { const x = [...a]; for (let i = x.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [x[i], x[j]] = [x[j], x[i]]; } return x; };

export function gaplessDialog(name, tracks) {
  const saved = store.get('gapless', {}) || {};
  const fade = h('select.field', { id: 'gapless-fade', testid: 'gapless-fade' }, FADES.map(([v, text]) => h('option', { value: v, text })));
  fade.value = String(FADES.some(([v]) => v === saved.fade) ? saved.fade : 6);
  const repeat = h('input', { type: 'checkbox', testid: 'gapless-repeat' }), mix = h('input', { type: 'checkbox', testid: 'gapless-shuffle' });
  repeat.checked = !!saved.repeat;
  const g = new Gapless(tracks, { fade: Number(fade.value), repeat: repeat.checked });
  const keep = () => store.set('gapless', { fade: g.fade, repeat: g.repeat });

  const cover = h('div.gapless-cover'), title = h('b.gapless-title', { testid: 'gapless-title' }), artist = h('span.muted', { testid: 'gapless-artist' });
  const next = h('p.muted', { testid: 'gapless-next' }), note = h('p.gapless-note', { role: 'status', testid: 'gapless-note' });
  const bar = h('input.range', { type: 'range', min: '0', max: '1000', value: '0', testid: 'gapless-seek', 'aria-label': 'Miejsce w utworze' });
  const now = h('span.practice-value'), total = h('span.practice-value');
  const button = (testid, ic, label, run, cls = 'icon-btn') => h(`button.${cls}`, { type: 'button', testid, title: label, 'aria-label': label, on: { click: run } }, icon(ic));
  const back = button('gapless-prev', 'prev', 'Poprzedni utwór', () => g.go(g.previous()));
  const play = button('gapless-play', 'play', 'Odtwórz', () => (g.at < 0 ? g.start(0) : g.toggle()), 'play-btn.gapless-play');
  const skip = button('gapless-skip', 'next', 'Następny utwór', () => { const n = g.following(); if (n >= 0) g.go(n); });
  const queue = h('ol.gapless-queue', { testid: 'gapless-queue' });

  let shown = null, held = false;
  function drawQueue() {
    queue.replaceChildren(...g.tracks.map((t, i) => h('li', h('button', { type: 'button', testid: 'gapless-item', on: { click: () => (g.at < 0 ? g.start(i) : g.go(i)) } },
      h('span.t-title', { text: t.title }), h('span.t-sub', { text: t.artist }), session.canDownload ? h('span.row-time', { text: fmtTime(t.duration) }) : null))));
    shown = null;
  }
  function draw() {
    const t = g.current, after = g.at < 0 ? 0 : g.following();
    if (t !== shown || !cover.firstChild) {
      shown = t;
      cover.replaceChildren(trackCover(t || g.tracks[0], 128));
      [...queue.children].forEach((li, i) => { const on = i === g.at; li.classList.toggle('is-current', on); li.firstChild.toggleAttribute('aria-current', on); });
      if (g.at >= 0) queue.children[g.at]?.scrollIntoView({ block: 'nearest' });
    }
    [...queue.children].forEach((li, i) => li.classList.toggle('skipped', g.skipped.has(g.tracks[i].id)));
    title.textContent = t ? t.title : name;
    artist.textContent = t ? t.artist : nTracks(g.tracks.length);
    next.textContent = after >= 0 ? `Następny: ${g.tracks[after].artist} – ${g.tracks[after].title}` : 'To ostatni utwór na liście.';
    note.textContent = g.waiting && g.at < 0 ? 'Przygotowuję pierwszy utwór…' : g.message;
    play.replaceChildren(icon(g.playing || g.waiting ? 'pause' : 'play'));
    const label = g.playing || g.waiting ? 'Wstrzymaj' : 'Odtwórz';
    play.title = label;
    play.setAttribute('aria-label', label);
    back.disabled = g.at < 0 || g.previous() === g.at;
    skip.disabled = g.at < 0 || after < 0;
    bar.disabled = g.at < 0;
    drawTime();
  }
  function drawTime() {
    now.textContent = fmtTime(g.time);
    total.textContent = fmtTime(g.duration);
    if (!held) bar.value = g.duration ? String(Math.round((g.time / g.duration) * 1000)) : '0';
    bar.style.setProperty('--p', `${bar.value / 10}%`);
    bar.setAttribute('aria-valuetext', `${fmtTime(g.time)} z ${fmtTime(g.duration)}`);
  }
  bar.addEventListener('input', () => { held = true; });
  bar.addEventListener('change', () => { held = false; g.seek((bar.value / 1000) * g.duration); });
  fade.addEventListener('change', () => { g.fade = Number(fade.value); keep(); });
  repeat.addEventListener('change', () => { g.setRepeat(repeat.checked); keep(); });
  mix.addEventListener('change', () => {
    const first = g.current;
    g.reorder(mix.checked ? [...(first ? [first] : []), ...shuffled(tracks.filter((t) => t !== first))] : tracks);
    drawQueue();
    draw();
  });
  g.addEventListener('change', draw);
  g.addEventListener('time', drawTime);

  drawQueue();
  const leave = () => m.close();
  window.addEventListener('hashchange', leave);
  const m = openModal({ title: 'Granie bez przerw', testid: 'gapless-dialog', wide: true, onClose: () => { window.removeEventListener('hashchange', leave); g.destroy(); }, body: [
    h('div.gapless-now', cover, h('div.gapless-what', title, artist, next)),
    h('div.gapless-time', now, bar, total),
    h('div.gapless-buttons', back, play, skip),
    note,
    h('div.gapless-options', h('div', h('label.label', { for: 'gapless-fade', text: 'Przejście między utworami' }), fade),
      h('label.check-line', repeat, h('span', { text: 'Powtarzaj listę' })), h('label.check-line', mix, h('span', { text: 'Losowa kolejność' }))),
    session.canDownload ? null : h('p.hint', { text: 'Bez pełnego dostępu słychać krótkie dema utworów.' }),
    queue,
  ] });
  draw();
  play.focus();
  g.start(0);
}
