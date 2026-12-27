// Ustawienia → Dźwięk → „Tempo utworów”: postęp liczenia i utwory do sprawdzenia. Włącznik jest w „Funkcje”.
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';

const POLL_MS = 15_000;
const searchHref = (value) => `#/?${new URLSearchParams({ q: `bpm:${value}` })}`;

export function bpmSettings(signal, onUnauthorized) {
  const status = h('div', spinner('Wczytywanie…'));
  let timer = 0;
  signal.addEventListener('abort', () => clearTimeout(timer));
  const tile = (text, n, value) => h(value && n ? 'a.scan-stat' : 'div.scan-stat', value && n ? { href: searchHref(value) } : {}, h('b', { text: fmtNum(n) }), h('span', { text }));

  function draw(s) {
    const done = s.tracks - s.waiting, pct = s.tracks ? Math.floor((done / s.tracks) * 100) : 100;
    status.replaceChildren(
      h('p', { testid: 'bpm-progress', role: 'status', text: s.waiting ? `Policzone: ${fmtNum(done)} z ${fmtNum(s.tracks)}. Liczy się w tle, gdy serwer nie robi nic ważniejszego.` : 'Wszystkie utwory są policzone.' }),
      s.waiting ? h('div.progress', { role: 'progressbar', 'aria-label': 'Rozpoznawanie tempa', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }, h('i', { style: { width: `${pct}%` } })) : '',
      h('div.scan-summary.content-sum', { testid: 'bpm-summary' }, tile('Pewne', s.known - s.unsure, 'pewne'), tile('Niepewne, do sprawdzenia', s.unsure, 'niepewne'), tile('Poprawione ręcznie', s.manual), tile('Nieudane', s.failed)));
    if (s.waiting) timer = setTimeout(load, POLL_MS);
  }
  async function load() {
    try { const s = await api.bpmSummary(signal); if (!signal.aborted) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else status.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }
  load();
  return h('section.card-panel', { testid: 'settings-bpm' }, h('h2', { text: 'Tempo utworów' }),
    h('p.muted', { text: 'Melodex sam rozpoznaje, ile uderzeń na minutę ma utwór. Nowe i zmienione pliki dolicza bez Twojego udziału.' }), status,
    h('p.note', icon('info'), h('span', { text: 'Najczęstsza pomyłka to tempo dwa razy za wolne albo za szybkie. Poprawisz ją na stronie utworu przyciskiem „×2” lub „÷2”.' })));
}
