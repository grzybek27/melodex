// Liczy rzeczywisty czas słuchania do własnych statystyk. Wysyła go przy zmianie utworu, co minutę i przy zamykaniu strony.
import { accounts } from './accounts-api.js';
import { player } from './player.js';
import { session } from './session.js';

const MIN_SECONDS = 5; // krócej to raczej przypadkowe kliknięcie
const SEND_EVERY = 60;

export function initListened() {
  let id = null, last = 0, seconds = 0;

  const flush = (min = MIN_SECONDS) => {
    const sent = Math.round(seconds);
    if (id == null || sent < min) return;
    seconds = 0;
    if (session.user && session.features.has('history')) accounts.listened(id, sent).catch(() => {}); // statystyka nie może przeszkadzać w słuchaniu
  };

  player.addEventListener('track', (e) => {
    if (e.detail?.id === id) return;
    flush();
    id = e.detail?.id ?? null;
    last = seconds = 0;
  });
  player.addEventListener('time', () => {
    const d = player.time - last;
    last = player.time;
    if (player.playing && d > 0 && d < 2) seconds += d; // większy skok to przewinięcie
    if (seconds >= SEND_EVERY) flush();
  });
  player.audio.addEventListener('ended', () => flush());
  window.addEventListener('pagehide', () => flush());
}
