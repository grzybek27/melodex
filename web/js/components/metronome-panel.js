// „Rytm” pod paskiem odsłuchu: metronom, odliczanie taktu przed startem i przesunięcie początku taktu. Dotyczy całego utworu w każdej wersji, nie dema.
import { api } from '../api.js';
import { h, store } from '../util.js';
import { icon } from './icons.js';
import { metronome, flashes } from '../metronome.js';
import { player } from '../player.js';

const POLL_MS = 3000, KEPT = 200;

/** metronomePanel(t, signal, {hidden()}) -> {el, refresh(), destroy()} */
export function metronomePanel(t, signal, { hidden }) {
  let found = null, asked = false, timer = 0; // odpowiedź serwera: {status, beats}
  let shift = store.get('metronome.shift', {})[t.id] || 0; // o ile uderzeń przesunięty jest początek taktu
  const toggle = (label, testid, name, title) => h('button.btn.sm', { type: 'button', testid, 'aria-pressed': 'false', title, text: label, on: { click: () => press(name) } });
  const on = toggle('Metronom', 'metronome-on', 'on', 'Stuka w rytm utworu');
  const count = toggle('Odliczanie', 'metronome-count', 'count', 'Takt stuknięć, zanim utwór zagra');
  const move = h('button.btn.sm', { type: 'button', testid: 'metronome-shift', text: 'Przesuń takt', title: 'Mocne stuknięcie o jedno uderzenie później', on: { click: () => { shift += 1; keep(); apply(); } } });
  const dots = h('span.beat-dots', { 'aria-hidden': 'true', testid: 'metronome-dots' }), text = h('span.practice-text', { role: 'status', testid: 'metronome-text' });
  const el = h('div.practice', { testid: 'metronome', role: 'group', 'aria-label': 'Metronom i odliczanie' }, h('div.practice-group', h('span.label', icon('metronome'), 'Rytm'), on, count, move, dots, text));

  const wanted = () => metronome.on || metronome.count;
  const meter = () => Math.max(...found.beats.map(([, p]) => p));

  function keep() {
    shift %= meter();
    const all = Object.entries(store.get('metronome.shift', {})).filter(([id]) => Number(id) !== t.id).slice(1 - KEPT);
    store.set('metronome.shift', Object.fromEntries([...all, ...(shift ? [[t.id, shift]] : [])]));
  }
  function apply() {
    const m = found?.beats?.length ? meter() : 0;
    metronome.use(t.id, m ? found.beats.map(([at, p]) => [at, ((p - 1 - shift) % m + m) % m + 1]) : null);
    if (dots.children.length !== m) dots.replaceChildren(...Array.from({ length: m }, () => h('i')));
    refresh();
  }
  function press(name) {
    metronome.set({ [name]: !metronome[name] });
    if (wanted() && !asked) { asked = true; load(); }
    refresh();
  }
  async function load() {
    try {
      found = await api.trackBeats(t.id, signal);
      if (signal.aborted) return;
      if (found.status === 'processing') timer = setTimeout(load, POLL_MS); else apply();
    } catch (e) {
      if (signal.aborted || e.name === 'AbortError') return;
      if (e.status === 0) { timer = setTimeout(load, POLL_MS * 3); return; } // chwilowy brak sieci
      found = { status: 'error', beats: null, message: e.status === 403 ? e.message : null };
    }
    refresh();
  }
  function refresh() {
    el.hidden = hidden();
    on.setAttribute('aria-pressed', String(metronome.on));
    count.setAttribute('aria-pressed', String(metronome.count));
    const ready = !!found?.beats, none = found && found.status !== 'processing' && !ready;
    on.disabled = count.disabled = !!none;
    move.hidden = dots.hidden = !(ready && wanted());
    text.textContent = !wanted() && !none ? '' : !found || found.status === 'processing' ? 'Szukam rytmu w całym utworze. Za pierwszym razem trwa to około minuty.'
      : found.status === 'error' ? found.message || 'Nie udało się odczytać rytmu tego utworu.' : !ready ? 'W tym utworze nie słychać równego rytmu, więc metronom by się gubił.'
        : 'Mocne stuknięcie nie trafia w „raz”? Przesuń takt.';
  }
  const onBeat = (e) => { [...dots.children].forEach((d, i) => d.classList.toggle('on', flashes() && i === e.detail - 1)); };
  const onBpm = (e) => { if (e.detail === t.id && found?.status === 'ready') load(); }; // poprawka tempa zmienia też metronom
  metronome.addEventListener('beat', onBeat);
  document.addEventListener('melodex:bpm', onBpm);
  refresh();
  return { el, refresh, destroy() { clearTimeout(timer); metronome.removeEventListener('beat', onBeat); document.removeEventListener('melodex:bpm', onBpm); metronome.clear(); } };
}
