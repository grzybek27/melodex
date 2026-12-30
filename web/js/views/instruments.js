// Wersje bez perkusji i bez basu: panel na stronie utworu pod „Wokal i podkład” (docs/API.md, „Bez perkusji i bez basu”).
import { api } from '../api.js';
import { h, clamp, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { playButton, ctaButton, keyOf, syncPlayState } from '../components/product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { createEta, withEta } from '../eta.js';

const POLL_MS = 3000;
const TIME_FACTOR = 1; // czas pracy względem długości utworu, zmierzony na 4 rdzeniach
const MODEL = 'scformer';

/** Wypełnia `host`; gdy nie ma czego pokazać tej osobie, nie dodaje nic. */
export async function loadInstrumentsPanel(host, t, signal, cleanups) {
  let state;
  try { state = await api.instruments(t.id, signal); } catch (e) { if (e.name !== 'AbortError') console.warn(e); return; }
  if (signal.aborted || (!state.can_order && !state.versions.length && !['queued', 'processing'].includes(state.status))) return;

  let timer = 0, alive = true;
  const eta = createEta();
  cleanups.push(() => { alive = false; clearTimeout(timer); if (player.playing && player.current._key?.startsWith(`${t.id}#no_`)) player.pause(); });
  const tooLong = !t.duration || t.duration > state.max_minutes * 60;
  const lead = h('p.muted'), out = h('div', { 'aria-live': 'polite', testid: 'instruments-out' });
  const button = (testid, name, label, run) => h('button.btn.primary', { type: 'button', testid, on: { click: run } }, icon(name), label);
  const later = () => { timer = setTimeout(poll, POLL_MS); };

  function problem(message, retry) {
    out.replaceChildren(h('div.pitch-out', h('div.pitch-error', { role: 'alert', testid: 'instruments-error' }, icon('error'), h('span', { text: message }),
      retry ? h('button.btn.sm', { type: 'button', testid: 'instruments-retry', on: { click: order } }, icon('refresh'), 'Spróbuj ponownie') : null)));
  }

  function progress(text, part) {
    const pct = Math.round(clamp(part || 0, 0, 1) * 100);
    let box = out.querySelector('.pitch-progress');
    if (!box) {
      box = h('div.pitch-progress', { testid: 'instruments-progress' }, h('div.pp-text'),
        h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp' }, h('i')));
      out.replaceChildren(h('div.pitch-out', box));
    }
    box.querySelector('.pp-text').textContent = text(pct);
    const bar = box.querySelector('.progress');
    bar.classList.toggle('indeterminate', !pct);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = pct ? `${pct}%` : '';
  }

  /** Zanim ktoś zleci: przycisk albo powód, dla którego jeszcze się nie da. */
  function idle(worker) {
    if (tooLong) { out.replaceChildren(); return; }
    if (worker.state === 'downloading') { progress((p) => `Pobieram model: ${p}%`, worker.download); later(); return; }
    if (worker.state === 'offline') { problem('Kontener separacji jest niedostępny.'); return; }
    if (worker.state === 'outdated') { problem('Zaktualizuj kontener separacji, żeby korzystać z tej funkcji.'); return; }
    if (worker.state !== 'model') { out.replaceChildren(h('div.pitch-form', button('instruments-order', 'mic', 'Przygotuj obie wersje', order))); return; }
    if (!session.isAdmin) { problem('Ta funkcja nie jest jeszcze gotowa. Administrator musi pobrać model.'); return; }
    out.replaceChildren(h('p.muted', { testid: 'instruments-model', text: worker.error || 'Najpierw kontener separacji musi pobrać mały model (40 MB). Wystarczy raz.' }),
      h('div.pitch-form', button('instruments-model-get', 'download', 'Pobierz model', async () => {
        try { await api.stemsModelDownload(MODEL); progress(() => 'Pobieram model…', 0); poll(); } catch (e) { if (alive) problem(e.message); }
      })));
  }

  function show(s) {
    if (!alive) return;
    const minutes = Math.max(1, Math.round((t.duration * TIME_FACTOR) / 60));
    lead.textContent = tooLong && !s.versions.length ? `Działa dla utworów do ${s.max_minutes} min.`
      : s.versions.length ? 'Wokal i reszta muzyki zostają. W niektórych nagraniach usunięty instrument może być lekko słyszalny.'
        : `Przygotowuje dwie wersje utworu: bez perkusji i bez basu. Wokal i reszta muzyki zostają. Potrwa to około ${plural(minutes, 'minuty', 'minut', 'minut')}, zależnie od procesora serwera.`;
    if (s.status === 'queued' || s.status === 'processing') {
      const left = eta(s.status === 'queued' ? 0 : s.progress || 0);
      progress((p) => (s.status === 'queued' ? `W kolejce (pozycja ${s.queue_position || 1})` : p ? `Usuwam instrumenty: ${withEta(`${p}%`, left)}. Możesz zamknąć stronę, zadanie działa dalej.` : 'Przygotowuję…'), s.status === 'queued' ? 0 : s.progress);
      later();
    } else if (s.status === 'error') problem(s.error || 'Nie udało się przygotować tych wersji.', s.can_order);
    else if (s.status === 'none') idle(s.worker);
    else ready(s);
  }

  function ready(s) {
    out.replaceChildren(h('div.pitch-out.stems-list', s.versions.map((v) => {
      const variant = { ...t, _key: `${t.id}#${v.id}`, title: `${t.title} (${v.label.toLowerCase()})`, format: v.format, stream_url: v.stream_url, download_url: v.download_url };
      return h('div.pitch-ready', { testid: `instruments-${v.id}`, dataset: { cardKey: keyOf(variant) } },
        playButton(variant, { cls: 'play-btn', testid: `instruments-play-${v.id}` }),
        h('div.pr-text', h('b', { text: v.label }), h('span.muted', { text: `${v.format.toUpperCase()} · ${fmtNum(Math.round(v.size / 1048576 * 10) / 10)} MB` })),
        ctaButton(variant, { size: 'md', label: 'Pobierz', testid: `instruments-download-${v.id}` }));
    })));
    syncPlayState();
  }

  let fails = 0;
  async function poll() {
    clearTimeout(timer);
    try { const s = await api.instruments(t.id, signal); fails = 0; show(s); } catch (e) {
      if (!alive || e.name === 'AbortError') return;
      if ((e.status === 0 || e.status === 503) && fails < 10) { fails += 1; timer = setTimeout(poll, POLL_MS * 2); return; }
      problem(e.message);
    }
  }

  async function order() {
    clearTimeout(timer);
    progress(() => 'Wysyłam utwór…', 0);
    try { show(await api.instrumentsOrder(t.id)); } catch (e) { if (alive) problem(e.message, e.status !== 409); }
  }

  host.append(h('section.card-panel.pitch', { testid: 'instruments-panel' }, h('h2', { text: 'Bez perkusji i bez basu' }), lead, out));
  show(state);
}
