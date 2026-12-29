// Mikser: wokal i podkład grają razem z jednego pliku, a jeden suwak przechodzi między nimi na żywo.
import { api } from '../api.js';
import { h, clamp, store } from '../util.js';
import { icon } from './icons.js';
import { onDownloadClick } from './actions.js';
import { playButton, keyOf, isCurrent, semitoneLabel, syncPlayState } from './product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { cleanKinds, cleanOn } from '../clean.js';
import { keyName, knownKey } from '../views/pitch.js';

const POLL_MS = 1000;
const PRESETS = [['Sam wokal', -1], ['Całość', 0], ['Bez wokalu', 1]]; // w kolejności suwaka

/** Oba tory jako osobna wersja utworu dla odtwarzacza. */
const mixOf = (t, url, n = 0, levelled = false) => ({ ...t, _key: `${t.id}#mix${n || ''}${levelled ? 'w' : ''}`, title: `${t.title} (mikser${n ? `, ${semitoneLabel(n)}` : ''})`, format: 'flac', mix: true, stream_url: url });

/** Głośność jednej ścieżki (karaoke). */
export function partSlider(id, label) {
  const input = h('input.range', { type: 'range', min: '0', max: '1', step: '0.05', testid: `mix-${id}`, 'aria-label': `Głośność: ${label.toLowerCase()}` });
  const value = h('output.practice-value');
  const draw = () => {
    const v = player.levels[id];
    input.value = String(v);
    input.style.setProperty('--p', `${v * 100}%`);
    value.textContent = `${Math.round(v * 100)}%`;
    input.setAttribute('aria-valuetext', value.textContent);
  };
  input.addEventListener('input', () => player.setLevel(id, Number(input.value)));
  player.addEventListener('levels', draw);
  draw();
  return { el: h('label.mix-part', h('span.label', { text: label }), input, value), destroy: () => player.removeEventListener('levels', draw) };
}

/**
 * mixPanel(t, url, levelUrl, signal, cleanups): mikser, tonacja i podkład miksera i karaoke oraz pobieranie własnego miksu.
 * `levelUrl`: plik z wyrównanym podkładem albo null, wtedy nie ma wyboru podkładu.
 * setKaraoke(open, more) dodaje przycisk i ewentualnie `more` obok niego; `open` dostaje wersję w wybranej tonacji i z wybranym podkładem oraz przełącznik podkładu.
 */
export function mixPanel(t, url, levelUrl, signal, cleanups) {
  const has = (f) => session.features.has(f);
  let levelled = !!levelUrl && store.get('mixLevelled', false) === true;   // podkład, który teraz gra
  const source = (w) => (w ? levelUrl : url);
  let variant = mixOf(t, source(levelled), 0, levelled), alive = true, seq = 0, karaoke = null;
  cleanups.push(() => { alive = false; });
  const row = has('mixer') ? mixerRow(variant, cleanups) : null;
  const note = h('p.muted.mix-note', { role: 'status', testid: 'mix-note' });
  const tools = h('div.mix-tools');

  /** Zleca plik i czeka na niego. null = strona zamknięta albo `live()` mówi, że wynik nie jest już potrzebny. */
  async function make(body, live, show) {
    let job = await api.mixOrder(t.id, body), fails = 0;
    const { unplaced } = job; // plik powstaje pod nazwą rodzajów, które mają swoje miejsce, więc o pozostałych mówi tylko pierwsza odpowiedź
    for (;;) {
      if (!alive || !live()) return null;
      if (job.status === 'ready') return { ...job, unplaced };
      if (job.status !== 'queued' && job.status !== 'processing') throw new Error(job.error || 'Serwer przerwał zadanie. Spróbuj ponownie.');
      show(job.status === 'queued' ? 'w kolejce' : `${Math.round(clamp(job.progress || 0, 0, 1) * 100)}%`);
      await new Promise((r) => { setTimeout(r, POLL_MS); });
      if (!alive) return null;
      try { job = await api.mixStatus(t.id, job.name, signal); fails = 0; } catch (e) { if (e.status !== 0 || ++fails > 5) throw e; }
    }
  }

  // ---------- tonacja ----------
  const backings = new Set();
  let want = levelled;   // podkład wybrany w menu; gra dopiero, gdy plik jest gotowy
  let semitones = 0;   // tonacja, która teraz gra; menu może już pokazywać następną
  const select = h('select.field', { id: 'mix-key', testid: 'mix-key' });
  for (let n = 6; n >= -6; n--) select.append(h('option', { value: String(n) }));
  select.value = '0';
  const name = (n) => { const k = knownKey(t.id); return k ? `${keyName(k, n)} · ${n ? semitoneLabel(n) : 'oryginał'}` : semitoneLabel(n); };
  const names = () => { for (const o of select.options) o.textContent = name(Number(o.value)); };
  const use = (n, w, src) => {
    const old = variant;
    semitones = n;
    levelled = w;
    variant = mixOf(t, src, n, w);
    row?.setVariant(variant);
    // Zmiana w trakcie grania: dalej od tej samej chwili, a zatrzymany utwór zostaje zatrzymany.
    if (isCurrent(old) && player.active) player.playTrack(variant, player.position);
    syncPlayState();
    syncDownload();
    for (const b of backings) b.changed?.(variant);
  };
  const say = (text) => { note.textContent = text; for (const b of backings) b.say?.(text); };
  const busyKey = (on) => {
    for (const x of [select, ...[...backings].map((b) => b.el)]) x.setAttribute('aria-busy', String(on));
    if (karaoke) karaoke.disabled = on;
  };
  /** Tonacja i podkład razem: oba wybierają plik, który ma grać. */
  async function pick(n, w) {
    const mine = ++seq, what = () => [n || w === levelled ? name(n) : '', levelUrl && (w !== levelled || w) ? (w ? 'podkład wyrównany' : 'podkład oryginalny') : ''].filter(Boolean).join(', ');
    const label = what();
    want = w;
    for (const b of backings) b.set(w);
    say('');
    if (n === semitones && w === levelled) { busyKey(false); return; }
    if (!n) { use(0, w, source(w)); busyKey(false); return; }
    busyKey(true);
    try {
      const job = await make({ semitones: n, levelled: w }, () => mine === seq, (p) => say(`Przygotowuję ${label}: ${p}`));
      if (!job) return;
      use(n, w, job.url);
      say(`Gotowe: ${label}`);
    } catch (e) {
      if (!alive || mine !== seq || e.name === 'AbortError') return;
      select.value = String(semitones);
      want = levelled;
      for (const b of backings) b.set(levelled);
      say(e.message);
    }
    busyKey(false);
  }
  select.addEventListener('change', () => pick(Number(select.value), want));

  // ---------- podkład ----------
  /** Przełącznik podkładu; ten w oknie karaoke pokazuje to samo co ten przy mikserze. */
  function backing(id, on = {}) {
    const el = h('select.field', { id, testid: id, 'aria-label': 'Podkład' }, h('option', { value: '', text: 'Podkład oryginalny' }), h('option', { value: 'w', text: 'Podkład wyrównany' }));
    const b = { el, set: (w) => { el.value = w ? 'w' : ''; }, destroy: () => backings.delete(b), ...on };
    b.set(want);
    el.addEventListener('change', () => { store.set('mixLevelled', el.value === 'w'); pick(Number(select.value), el.value === 'w'); });
    backings.add(b);
    return b;
  }
  if (has('pitch')) {
    names();
    const onKey = (e) => { if (e.detail === t.id) names(); };
    document.addEventListener('melodex:key', onKey);
    cleanups.push(() => document.removeEventListener('melodex:key', onKey));
    tools.append(h('label.label', { for: 'mix-key', text: 'Tonacja' }), select);
    // Zapamiętana tonacja włącza się sama tylko wtedy, gdy jej plik już jest: samo wejście na stronę nie obciąża serwera.
    const own = session.keys.get(t.id);
    if (own && Math.abs(own) <= 6) {
      api.mixStatus(t.id, `${own}${levelled ? 'w' : ''}`, signal).then((job) => {
        if (alive && !seq && job.status === 'ready') { select.value = String(own); use(own, levelled, job.url); }
      }).catch(() => {});
    }
  }

  if (levelUrl) tools.append(backing('mix-backing').el);   // po tonacji: jej etykieta zostaje przy menu

  // ---------- pobieranie ----------
  let making = false;
  const text = h('span', { text: 'Pobierz miks' });
  const download = h('button.btn', { type: 'button', testid: 'mix-download' }, icon('download'), text);
  const levels = () => ['vocals', 'instrumental'].map((id) => Math.round(player.levels[id] * 20) * 5);
  function syncDownload() {
    const [v, i] = levels();
    const why = v === 100 && i === 100 && !semitones && !levelled ? 'Przesuń suwak, zmień tonację albo podkład, żeby pobrać własny miks.' : '';
    download.disabled = !making && !!why;
    download.title = why || 'Plik z ustawioną teraz głośnością i tonacją';
  }
  download.addEventListener('click', async () => {
    if (making) return;
    const [vocals, instrumental] = levels();
    making = true;
    download.setAttribute('aria-busy', 'true');
    text.textContent = 'Przygotowuję…';
    try {
      const job = await make({ semitones, vocals, instrumental, levelled, ...(cleanOn(t.id) && has('cleanmix') && vocals ? { remove: cleanKinds(t.id) } : {}) }, () => true, (p) => { text.textContent = `Przygotowuję: ${p}`; });
      if (job) {
        const a = h('a', { href: job.url, download: '', hidden: true });
        a.addEventListener('click', (e) => onDownloadClick(e, { ...t, title: `${t.title} (${job.label})`, download_url: job.url }));
        document.body.append(a);
        a.click();
        a.remove();
        note.textContent = `Gotowe: ${job.label}${job.unplaced ? '. Części słów nie udało się umiejscowić.' : ''}`;
      }
    } catch (e) { if (alive && e.name !== 'AbortError') note.textContent = e.message; } finally {
      making = false;
      download.removeAttribute('aria-busy');
      text.textContent = 'Pobierz miks';
      syncDownload();
    }
  });
  if (row && has('mixdown')) {
    tools.append(download);
    player.addEventListener('levels', syncDownload);
    cleanups.push(() => player.removeEventListener('levels', syncDownload));
    syncDownload();
  }

  return {
    el: h('div.mix-panel', { testid: 'mix-panel' }, row, tools, note),
    setKaraoke(open, more = null) {
      karaoke = karaokeButton(() => open(variant, levelUrl ? (on) => backing('karaoke-backing', on) : null));
      karaoke.disabled = select.getAttribute('aria-busy') === 'true';
      tools.append(karaoke, ...(more ? [more] : []));
    },
  };
}

/** Jedna oś: -1 = sam wokal, 0 = całość, 1 = sam podkład. Od środka cichnie tylko jedna strona, więc całość gra z pełną głośnością. */
const levelsAt = (x) => ({ vocals: Math.min(1, 1 - x), instrumental: Math.min(1, 1 + x) });
const positionOf = ({ vocals, instrumental }) => instrumental - vocals;
const describe = (x) => {
  const n = Math.round((1 - Math.abs(x)) * 100);
  if (n === 100) return 'Wokal i podkład po równo';
  if (n === 0) return x < 0 ? 'Sam wokal' : 'Sam podkład';
  return x < 0 ? `Wokal 100%, podkład ${n}%` : `Wokal ${n}%, podkład 100%`;
};

function balance() {
  const input = h('input.range.mix-range', { type: 'range', min: '-1', max: '1', step: '0.05', testid: 'mix-balance', 'aria-label': 'Proporcja wokalu i podkładu' });
  const value = h('output.mix-now', { testid: 'mix-now' });
  const draw = () => {
    const x = positionOf(player.levels), p = (x + 1) * 50;
    input.value = String(x);
    input.style.setProperty('--from', `${Math.min(50, p)}%`);
    input.style.setProperty('--to', `${Math.max(50, p)}%`);
    value.textContent = describe(x);
    input.setAttribute('aria-valuetext', value.textContent);
  };
  const set = (x) => { for (const [id, v] of Object.entries(levelsAt(x))) player.setLevel(id, v); };
  // Myszą i palcem łatwo wrócić na sam środek; strzałki przechodzą przez niego co 5%, jak głośności w pobieranym miksie.
  let pointer = false;
  input.addEventListener('pointerdown', () => { pointer = true; });
  for (const end of ['pointerup', 'pointercancel']) input.addEventListener(end, () => { pointer = false; });
  input.addEventListener('input', () => { const x = Number(input.value); set(pointer && Math.abs(x) < 0.08 ? 0 : x); });
  player.addEventListener('levels', draw);
  draw();
  return { set, destroy: () => player.removeEventListener('levels', draw),
    el: h('div.mix-balance', h('span.mix-end', { 'aria-hidden': 'true', text: 'Wokal' }), input, h('span.mix-end', { 'aria-hidden': 'true', text: 'Podkład' }), value) };
}

/** Suwak i gotowe ustawienia; setVariant podmienia odtwarzany plik. */
function mixerRow(variant, cleanups) {
  const slider = balance();
  const presets = PRESETS.map(([label, x]) => {
    const b = h('button', { type: 'button', text: label, on: { click: () => slider.set(x) } });
    b.sync = () => b.setAttribute('aria-pressed', String(positionOf(player.levels) === x));
    return b;
  });
  const sync = () => presets.forEach((b) => b.sync());
  player.addEventListener('levels', sync);
  sync();
  cleanups.push(() => { player.removeEventListener('levels', sync); slider.destroy(); });
  const playOf = (v) => playButton(v, { cls: 'play-btn', testid: 'mix-play' });
  let play = playOf(variant);
  const el = h('div.mixer', { testid: 'mixer', dataset: { cardKey: keyOf(variant) } },
    play,
    h('div.pr-text', h('b', { text: 'Mikser' }), h('span.muted', { text: 'Przesuń w stronę wokalu albo podkładu, także w trakcie grania.' })),
    h('div.segmented', { role: 'group', 'aria-label': 'Gotowe ustawienia miksera' }, presets),
    slider.el);
  el.setVariant = (v) => {
    const next = playOf(v), focused = document.activeElement === play;
    play.replaceWith(next);
    play = next;
    el.dataset.cardKey = keyOf(v);
    if (focused) next.focus();
  };
  return el;
}

const karaokeButton = (onClick) => {
  const b = h('button.btn', { type: 'button', testid: 'karaoke-open' }, icon('mic'), 'Karaoke');
  b.addEventListener('click', onClick);
  return b;
};
