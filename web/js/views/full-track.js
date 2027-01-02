// Strona z linku do pełnego utworu (#/pelny/…): słucha osoba bez konta (docs/API.md, „Pełny utwór z linku”).
// Ma własny odtwarzacz: wspólny zna tylko utwory ze sklepu, a tego ktoś z linkiem może w nim nie widzieć.
import { api } from '../api.js';
import { h, fmtDate, fmtTime, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { applyGradient, trackCover } from '../components/cover.js';
import { player } from '../player.js';
import { setTitle } from '../brand.js';

const SPARE = 60; // s; przepustki, która zaraz się skończy, nie używamy

export async function fullTrackView(root, { params, signal }) {
  const token = params.token, key = `full:${token}`;
  setTitle('Utwór z linku');
  const closed = (text) => emptyState('lock', 'Ten link nie działa', text, h('a.btn', { href: '#/', text: 'Przejdź do sklepu' }));
  let info;
  try { info = await api.fullTrack(token, signal); } catch (e) { if (e.status !== 404) throw e; root.append(closed(e.message)); return; }
  const t = info.track;
  setTitle(`${t.artist} – ${t.title}`);

  // Przepustka z poprzedniego „Odtwórz”: odświeżenie strony nie zużywa kolejnego odsłuchu.
  const pass = {
    get() { try { const url = sessionStorage.getItem(key); return url && Number(/pass=(\d+)/.exec(url)?.[1]) > Date.now() / 1000 + SPARE ? url : null; } catch { return null; } },
    set(url) { try { if (url) sessionStorage.setItem(key, url); else sessionStorage.removeItem(key); } catch { /* tryb prywatny */ } },
  };
  const audio = new Audio();
  audio.preload = 'metadata';
  let started = false, busy = false, dragging = false;
  const length = () => (Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : t.duration || 0);

  const play = h('button.play-btn.big', { type: 'button', testid: 'full-play' }, icon('play'));
  const seek = h('input.range', { type: 'range', min: '0', max: '1', step: 'any', value: '0', disabled: true, 'aria-label': 'Pozycja w utworze', testid: 'full-seek' });
  const time = h('span.p-time', { testid: 'full-time' }), left = h('p.muted', { testid: 'full-left' }), err = h('p.field-error', { role: 'alert', testid: 'full-error' });

  function draw() {
    const on = !audio.paused && !audio.ended, at = dragging ? Number(seek.value) * length() : audio.currentTime, p = length() ? Math.min(1, at / length()) : 0;
    play.replaceChildren(icon(on ? 'pause' : 'play'));
    play.setAttribute('aria-label', on ? 'Wstrzymaj' : 'Odtwórz');
    play.disabled = busy || (!started && !pass.get() && info.left === 0);
    if (!dragging) seek.value = String(p);
    seek.style.setProperty('--p', `${p * 100}%`);
    time.textContent = `${fmtTime(at)} / ${fmtTime(length())}`;
    seek.setAttribute('aria-valuetext', time.textContent);
  }
  function drawLeft() {
    const ours = started || pass.get();
    left.textContent = [`Link działa do ${fmtDate(info.until)} włącznie.`, info.left == null ? null : info.left === 0 ? (ours ? 'To ostatni odsłuch z tego linku.' : 'Wszystkie odsłuchy są już wykorzystane.')
      : `Zostało jeszcze: ${plural(info.left, 'odsłuch', 'odsłuchy', 'odsłuchów')}.${ours ? '' : ' Przycisk „Odtwórz” zużywa jeden.'}`].filter(Boolean).join(' ');
  }
  async function toggle() {
    if (!audio.paused) { audio.pause(); return; }
    err.textContent = '';
    busy = true; draw();
    try {
      if (!started) {
        let url = pass.get();
        if (!url) { const r = await api.listenFull(token); url = r.stream_url; info.left = r.left; pass.set(url); }
        if (signal.aborted) return;
        audio.src = api.streamSrc({ ...t, id: 0, stream_url: url });
        started = true;
        seek.disabled = false;
      }
      player.pause();
      await audio.play();
      mediaKeys();
    } catch (e) {
      if (signal.aborted || e.name === 'AbortError') return;
      if (e.status === 404) { stop(); card.replaceWith(closed(e.message)); return; }
      if (e.status === 409) info.left = 0;
      if (!audio.error) err.textContent = e.name === 'NotAllowedError' ? 'Naciśnij „Odtwórz” jeszcze raz.' : e.message; // błąd dźwięku opisuje `error`
    } finally { busy = false; draw(); drawLeft(); }
  }
  function mediaKeys() {
    const ms = navigator.mediaSession;
    if (!ms) return;
    try {
      ms.metadata = new MediaMetadata({ title: t.title, artist: t.artist, album: t.album || '' });
      ms.setActionHandler('play', toggle); ms.setActionHandler('pause', () => audio.pause());
    } catch { /* nieobsługiwane */ }
  }
  const stop = () => { audio.pause(); audio.removeAttribute('src'); audio.load(); };

  play.addEventListener('click', toggle);
  seek.addEventListener('input', () => { dragging = true; draw(); });
  seek.addEventListener('change', () => { dragging = false; audio.currentTime = Number(seek.value) * length(); draw(); });
  for (const ev of ['play', 'pause', 'ended', 'timeupdate', 'loadedmetadata']) audio.addEventListener(ev, draw);
  audio.addEventListener('error', async () => {
    if (!started || !audio.getAttribute('src')) return;
    started = false;
    seek.disabled = true;
    const late = !pass.get();      // pauza trwała dłużej niż ważność przepustki
    if (late) pass.set(null);
    try { info = await api.fullTrack(token, signal); } catch (e) { if (e.status === 404) { stop(); card.replaceWith(closed(e.message)); return; } }
    if (signal.aborted) return;
    err.textContent = late ? 'Czas na ten odsłuch minął. Naciśnij „Odtwórz”, żeby zacząć jeszcze raz.' : 'Nie udało się odtworzyć utworu. Spróbuj jeszcze raz.';
    draw(); drawLeft();
  });
  const other = () => { if (player.active) audio.pause(); };     // ktoś włączył coś w sklepie w tej samej karcie
  player.addEventListener('state', other);

  const card = h('section.full-track', { testid: 'full-track' }, h('div.full-cover', trackCover(t, 600, { eager: true })),
    h('div.full-info', h('h1', { text: t.title, testid: 'full-title' }), h('p.full-artist', { text: t.artist }), t.album ? h('p.muted', { text: t.album }) : null,
      h('div.full-controls', play, seek, time), err, left));
  applyGradient(card, t.artist);
  root.append(card);
  draw(); drawLeft();
  return () => { player.removeEventListener('state', other); stop(); player._setupMediaSession(); };
}
