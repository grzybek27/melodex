// Zgłasza serwerowi frazę, która nic nie znalazła (docs/API.md, „Czego szukają klienci”). Tylko samą frazę, bez informacji, kto szuka.
import { api } from '../api.js';
import { session } from '../session.js';

const PAUSE_MS = 2000; // krótsza przerwa to zwykle jeszcze pisanie
const sent = new Set(); // w tej karcie raz na frazę: powrót przyciskiem Wstecz to nie nowe szukanie

/** `signal` przerywa się przy następnym wyszukiwaniu i przy wyjściu z wyników. */
export function reportMissing(q, signal) {
  const key = q.toLowerCase();
  if (!key || sent.has(key)) return;
  const timer = setTimeout(() => {
    if (signal.aborted || !session.features.has('missing-searches')) return;
    sent.add(key);
    api.reportMissing(q).catch(() => {});
  }, PAUSE_MS);
  signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
}
