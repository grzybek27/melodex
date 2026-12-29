// Pętla i tempo na stronie utworu. Dotyczą każdej wersji tego utworu (oryginał, tonacja, ścieżki, mikser), ale nie dema.
import { h, fmtNum, fmtTime } from '../util.js';
import { icon } from './icons.js';
import { bpmText } from './bpm.js';
import { holds, player } from '../player.js';
import { savedLoops } from './saved-loops.js';
import { retempoPanel } from './retempo.js';

const MIN = 50, MAX = 150, STEP = 5;
const MIN_LOOP = 0.5;

/** practicePanel(t, signal, {onLoop({start, duration}|null), hidden(), saving, file}) -> {el, refresh(), destroy()}; `saving`: czy ta osoba może zapisywać fragmenty, `file`: czy może pobrać plik w innym tempie */
export function practicePanel(t, signal, { onLoop, hidden, saving, file }) {
  let from = null, to = null;
  const mine = () => holds(t) && !player.demo;
  const button = (label, testid, onClick, props = {}, ...kids) => {
    const b = h('button.btn.sm', { type: 'button', testid, ...props }, ...kids, label);
    b.addEventListener('click', onClick);
    return b;
  };

  const rate = h('input.range', { type: 'range', min: String(MIN), max: String(MAX), step: String(STEP), value: '100', testid: 'tempo', 'aria-label': 'Tempo' });
  const shown = h('output.practice-value', { testid: 'tempo-value', text: '100%' });
  const reset = button('Normalne', 'tempo-reset', () => { setRate(100); rate.focus(); });
  const setRate = (pct) => { player.setRate(pct / 100, t.id); copy?.follow(pct); refresh(); };
  rate.addEventListener('input', () => setRate(Number(rate.value)));

  const text = h('span.practice-text', { testid: 'loop-text', 'aria-live': 'polite' });
  const start = button('Początek', 'loop-start', () => {
    from = player.time;
    if (to != null && to < from + MIN_LOOP) to = null;
    apply();
  });
  const end = button('Koniec', 'loop-end', () => {
    to = player.time;
    if (from == null || from > to - MIN_LOOP) from = 0;
    if (to < from + MIN_LOOP) to = null;
    apply();
  });
  const off = button('Wyłącz', 'loop-off', () => { from = to = null; apply(); start.focus(); }, {}, icon('close'));
  const apply = () => { player.setLoop(from != null && to != null ? { start: from, end: to } : null, t.id); refresh(); };

  /** Zapisany fragment: gra od swojego początku, w swoim tempie i w tej wersji utworu, która teraz gra. */
  const use = (l) => {
    from = l.start; to = l.end;
    player.setRate(l.tempo / 100, t.id);
    copy?.follow(l.tempo);
    const here = mine();
    if (here) player.seek(from); else player.playTrack(t, from, { whole: true });
    apply();
    if (here && !player.active) player.resume();
  };
  const saved = saving ? savedLoops(t, signal, { use, rest: () => (start.disabled ? rate : start).focus(),
    now: () => (from != null && to != null ? { start: from, end: to, tempo: Math.round(player.rateOf(t.id) * 100) } : null) }) : null;

  const copy = file ? retempoPanel(t, signal, { setRate }) : null;

  const el = h('div.practice', { testid: 'practice', role: 'group', 'aria-label': 'Pętla i tempo' },
    h('div.practice-group', h('span.label', { text: 'Tempo' }), rate, shown, reset),
    h('div.practice-group', h('span.label', { text: 'Pętla' }), start, end, off, text), saved?.el, copy?.el);

  function refresh() {
    el.hidden = hidden();
    const pct = Math.round(player.rateOf(t.id) * 1000) / 10, playing = mine();
    rate.value = String(pct);
    rate.style.setProperty('--p', `${((pct - MIN) / (MAX - MIN)) * 100}%`);
    shown.textContent = t.bpm ? `${fmtNum(pct)}% · ${bpmText(t.bpm, pct / 100)}` : `${fmtNum(pct)}%`;
    reset.hidden = pct === 100;
    start.disabled = end.disabled = !playing;
    off.hidden = from == null && to == null;
    text.textContent = from != null && to != null ? `${fmtTime(from)}–${fmtTime(to)}` : from != null ? `Od ${fmtTime(from)}, teraz wybierz koniec`
      : playing ? 'Kliknij w chwili, od której i do której ma się powtarzać' : 'Włącz utwór, żeby zaznaczyć fragment';
    saved?.refresh();
    copy?.refresh();
    onLoop(!el.hidden && from != null ? { start: from, duration: (to ?? from) - from } : null);
  }
  const onTrack = () => { if (player.current && player.current.id !== t.id) from = to = null; refresh(); }; // po zatrzymaniu pętla zostaje, tak jak w odtwarzaczu
  const onBpm = (e) => { if (e.detail === t.id) refresh(); };
  player.addEventListener('track', onTrack);
  document.addEventListener('melodex:bpm', onBpm);
  refresh();
  return { el, refresh, destroy() { copy?.destroy(); player.removeEventListener('track', onTrack); document.removeEventListener('melodex:bpm', onBpm); player.setLoop(null, t.id); player.setRate(1, t.id); } };
}
