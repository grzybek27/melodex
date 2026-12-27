// Mikser: wokal i podkład grają razem z jednego pliku, a suwaki ustawiają ich głośność na żywo.
import { api } from '../api.js';
import { h, clamp } from '../util.js';
import { icon } from './icons.js';
import { onDownloadClick } from './actions.js';
import { playButton, keyOf, isCurrent, semitoneLabel, syncPlayState } from './product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { keyName, knownKey } from '../views/pitch.js';

const PARTS = [['vocals', 'Wokal'], ['instrumental', 'Podkład']];
const POLL_MS = 1000;
const PRESETS = [['Całość', 1, 1], ['Bez wokalu', 0, 1], ['Sam wokal', 1, 0]];

/** Oba tory jako osobna wersja utworu dla odtwarzacza. */
const mixOf = (t, url, n = 0) => ({ ...t, _key: `${t.id}#mix${n || ''}`, title: `${t.title} (mikser${n ? `, ${semitoneLabel(n)}` : ''})`, format: 'flac', mix: true, stream_url: url });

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
 * mixPanel(t, url, signal, cleanups): mikser, tonacja miksera i karaoke oraz pobieranie własnego miksu, nad osobnymi ścieżkami.
 * setKaraoke(open) dodaje przycisk; `open` dostaje wersję w wybranej tonacji.
 */
export function mixPanel(t, url, signal, cleanups) {
  const has = (f) => session.features.has(f);
  let variant = mixOf(t, url), alive = true, seq = 0, karaoke = null;
  cleanups.push(() => { alive = false; });
  const row = has('mixer') ? mixerRow(variant, cleanups) : null;
  const note = h('p.muted.mix-note', { role: 'status', testid: 'mix-note' });
  const tools = h('div.mix-tools');

  /** Zleca plik i czeka na niego. null = strona zamknięta albo `live()` mówi, że wynik nie jest już potrzebny. */
  async function make(body, live, show) {
    let job = await api.mixOrder(t.id, body), fails = 0;
    for (;;) {
      if (!alive || !live()) return null;
      if (job.status === 'ready') return job;
      if (job.status === 'error' || job.status === 'none') throw new Error(job.error || 'Serwer przerwał zadanie. Spróbuj ponownie.');
      show(job.status === 'queued' ? 'w kolejce' : `${Math.round(clamp(job.progress || 0, 0, 1) * 100)}%`);
      await new Promise((r) => { setTimeout(r, POLL_MS); });
      if (!alive) return null;
      try { job = await api.mixStatus(t.id, job.name, signal); fails = 0; } catch (e) { if (e.status !== 0 || ++fails > 5) throw e; }
    }
  }

  // ---------- tonacja ----------
  let semitones = 0;   // tonacja, która teraz gra; menu może już pokazywać następną
  const select = h('select.field', { id: 'mix-key', testid: 'mix-key' });
  for (let n = 6; n >= -6; n--) select.append(h('option', { value: String(n) }));
  select.value = '0';
  const name = (n) => { const k = knownKey(t.id); return k ? `${keyName(k, n)} · ${n ? semitoneLabel(n) : 'oryginał'}` : semitoneLabel(n); };
  const names = () => { for (const o of select.options) o.textContent = name(Number(o.value)); };
  const use = (n, src) => {
    const old = variant;
    semitones = n;
    variant = mixOf(t, src, n);
    row?.setVariant(variant);
    // Zmiana w trakcie grania: dalej od tej samej chwili, a zatrzymany utwór zostaje zatrzymany.
    if (isCurrent(old) && player.active) player.playTrack(variant, player.time);
    syncPlayState();
    syncDownload();
  };
  const busyKey = (on) => { select.setAttribute('aria-busy', String(on)); if (karaoke) karaoke.disabled = on; };
  async function pick(n) {
    const mine = ++seq;
    note.textContent = '';
    if (n === semitones) { busyKey(false); return; }
    if (!n) { use(0, url); busyKey(false); return; }
    busyKey(true);
    try {
      const job = await make({ semitones: n }, () => mine === seq, (p) => { note.textContent = `Przygotowuję ${name(n)}: ${p}`; });
      if (!job) return;
      use(n, job.url);
      note.textContent = `Gotowe: ${name(n)}`;
    } catch (e) {
      if (!alive || mine !== seq || e.name === 'AbortError') return;
      select.value = String(semitones);
      note.textContent = e.message;
    }
    busyKey(false);
  }
  select.addEventListener('change', () => pick(Number(select.value)));
  if (has('pitch')) {
    names();
    const onKey = (e) => { if (e.detail === t.id) names(); };
    document.addEventListener('melodex:key', onKey);
    cleanups.push(() => document.removeEventListener('melodex:key', onKey));
    tools.append(h('label.label', { for: 'mix-key', text: 'Tonacja' }), select);
    // Zapamiętana tonacja włącza się sama tylko wtedy, gdy jej plik już jest: samo wejście na stronę nie obciąża serwera.
    const own = session.keys.get(t.id);
    if (own && Math.abs(own) <= 6) {
      api.mixStatus(t.id, String(own), signal).then((job) => {
        if (alive && !seq && job.status === 'ready') { select.value = String(own); use(own, job.url); }
      }).catch(() => {});
    }
  }

  // ---------- pobieranie ----------
  let making = false;
  const text = h('span', { text: 'Pobierz miks' });
  const download = h('button.btn', { type: 'button', testid: 'mix-download' }, icon('download'), text);
  const levels = () => ['vocals', 'instrumental'].map((id) => Math.round(player.levels[id] * 20) * 5);
  function syncDownload() {
    const [v, i] = levels();
    const why = !v && !i ? 'Oba suwaki są na zero.' : v === 100 && i === 100 && !semitones ? 'Zmień głośność albo tonację, żeby pobrać własny miks.' : '';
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
      const job = await make({ semitones, vocals, instrumental }, () => true, (p) => { text.textContent = `Przygotowuję: ${p}`; });
      if (job) {
        const a = h('a', { href: job.url, download: '', hidden: true });
        a.addEventListener('click', (e) => onDownloadClick(e, { ...t, title: `${t.title} (${job.label})` }));
        document.body.append(a);
        a.click();
        a.remove();
        note.textContent = `Pobrano: ${job.label}`;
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
    setKaraoke(open) {
      karaoke = karaokeButton(() => open(variant));
      karaoke.disabled = select.getAttribute('aria-busy') === 'true';
      tools.append(karaoke);
    },
  };
}

/** Suwaki i gotowe ustawienia; setVariant podmienia odtwarzany plik. */
function mixerRow(variant, cleanups) {
  const parts = PARTS.map(([id, label]) => partSlider(id, label));
  const presets = PRESETS.map(([label, v, i]) => {
    const b = h('button', { type: 'button', text: label });
    b.addEventListener('click', () => { player.setLevel('vocals', v); player.setLevel('instrumental', i); });
    b.sync = () => b.setAttribute('aria-pressed', String(player.levels.vocals === v && player.levels.instrumental === i));
    return b;
  });
  const sync = () => presets.forEach((b) => b.sync());
  player.addEventListener('levels', sync);
  sync();
  cleanups.push(() => { player.removeEventListener('levels', sync); parts.forEach((p) => p.destroy()); });
  const playOf = (v) => playButton(v, { cls: 'play-btn', testid: 'mix-play' });
  let play = playOf(variant);
  const el = h('div.mixer', { testid: 'mixer', dataset: { cardKey: keyOf(variant) } },
    play,
    h('div.pr-text', h('b', { text: 'Mikser' }), h('span.muted', { text: 'Wokal i podkład razem. Głośność zmienisz w trakcie.' })),
    h('div.segmented', { role: 'group', 'aria-label': 'Gotowe ustawienia miksera' }, presets),
    h('div.mix-parts', parts.map((p) => p.el)));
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
