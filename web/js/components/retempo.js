// „Plik w innym tempie” pod suwakiem tempa: dokładne tempo w procentach albo BPM, przygotowanie, odsłuch i pobranie.
import { api } from '../api.js';
import { h, clamp, fmtNum, fmtTime } from '../util.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { icon } from './icons.js';
import { ctaButton, keyOf, playButton, semitoneLabel, syncPlayState } from './product.js';

const POLL_MS = 1200, MIN = 50, MAX = 150;
const tenth = (x) => Math.round(x * 10) / 10;

/** retempoPanel(t, signal, {setRate(pct)}) -> {el, follow(pct), refresh(), destroy()}. Tempo ustawia się razem z suwakiem (`follow`), ale zostaje, gdy odtwarzacz wraca do 100% przy zmianie wersji. */
export function retempoPanel(t, signal, { setRate }) {
  let seq = 0, timer = 0, busy = false, made = '', speed = tenth(player.rateOf(t.id) * 100);
  const field = (id, label, min, max) => h('input.field', { id, type: 'number', testid: id, min, max, step: 'any', inputmode: 'decimal', 'aria-label': label });
  const pct = field('retempo-percent', 'Tempo w procentach', String(MIN), String(MAX)), bpm = field('retempo-bpm', 'Tempo w uderzeniach na minutę');
  const bpmPart = h('span.retempo-part', { testid: 'retempo-bpm-part' }, h('span.muted', { text: 'czyli' }), bpm, h('label', { for: 'retempo-bpm', text: 'BPM' }));
  const tune = h('select.field', { testid: 'retempo-pitch', 'aria-label': 'Tonacja pliku' }, Array.from({ length: 13 }, (_, i) => 6 - i).map((n) => h('option', { value: n, text: n ? semitoneLabel(n) : 'Oryginalna tonacja' })));
  tune.value = '0';
  const make = h('button.btn', { type: 'submit', testid: 'retempo-make' }, icon('download'), 'Przygotuj plik');
  const out = h('div.retempo-result', { testid: 'retempo-result', 'aria-live': 'polite' });
  const form = h('form.retempo-form', { testid: 'retempo-form' }, h('span.retempo-part', pct, h('label', { for: 'retempo-percent', text: '%' })), bpmPart, session.offers('pitch') ? tune : null, make);
  const el = h('div.practice-group.retempo', { testid: 'retempo', role: 'group', 'aria-label': 'Plik w innym tempie' }, h('span.label', { text: 'Plik w innym tempie' }), form, out);

  const semitones = () => (session.offers('pitch') ? Number(tune.value) : 0);
  const forget = () => { seq++; clearTimeout(timer); busy = false; made = ''; out.replaceChildren(); };
  const typed = (input, to) => input.addEventListener('change', () => {
    const v = to(input.valueAsNumber);
    if (Number.isFinite(v)) setRate(tenth(clamp(v, MIN, MAX)));
    refresh();
  });
  typed(pct, (v) => v);
  typed(bpm, (v) => (v / t.bpm.value) * 100);
  tune.addEventListener('change', () => refresh());

  function refresh() {
    const now = speed, mark = `${now}/${semitones()}`;
    if (made && made !== mark) forget(); // gotowy plik ma inne tempo niż ustawione
    pct.value = String(now);
    bpmPart.hidden = !t.bpm;
    if (t.bpm) {
      const v = t.bpm.value * now / 100;
      if (document.activeElement !== bpm || Math.abs(bpm.valueAsNumber - v) > 0.1) bpm.value = String(tenth(v));
      bpm.min = String(Math.ceil(t.bpm.value * MIN / 100));
      bpm.max = String(Math.floor(t.bpm.value * MAX / 100));
      bpm.title = t.bpm.sure ? '' : 'Tempo tego utworu jest niepewne, więc sprawdź wynik na ucho';
    }
    make.disabled = busy || !!made || now === 100;
    make.title = now === 100 ? 'Najpierw zmień tempo' : '';
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (make.disabled) return;
    const my = ++seq, d = { speed, semitones: semitones() };
    busy = true;
    made = `${d.speed}/${d.semitones}`;
    refresh();
    progress({ status: 'queued', progress: 0 });
    try { handle(await api.retime(t.id, d), my); } catch (x) { if (my === seq) failed(x.status === 429 ? 'Serwer jest zajęty innymi utworami. Spróbuj za chwilę.' : x.message); }
  });
  const failed = (message) => { forget(); out.replaceChildren(h('p.field-error', { role: 'alert', testid: 'retempo-error', text: message })); refresh(); };
  function handle(job, my, fails = 0) {
    if (my !== seq) return;
    if (job.status === 'ready') { busy = false; ready(job); refresh(); return; }
    if (job.status === 'error') { failed(job.error || 'Nie udało się przygotować tej wersji.'); return; }
    progress(job);
    timer = setTimeout(async () => {
      try { handle(await api.retimed(t.id, job.name, signal), my); } catch (e) {
        if (my !== seq || e.name === 'AbortError') return;
        if (e.status === 0 && fails < 5) handle(job, my, fails + 1); else failed(e.message);
      }
    }, POLL_MS);
  }
  function progress(job) {
    const p = Math.round((job.progress || 0) * 100), queued = job.status === 'queued';
    out.replaceChildren(h('div.pitch-progress', { testid: 'retempo-progress' }, h('div.pp-text', { text: queued ? 'W kolejce…' : `Zmieniam tempo… ${p}%` }),
      h('div.progress', { class: queued ? 'indeterminate' : '', role: 'progressbar', 'aria-label': 'Przygotowanie pliku', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(p) }, h('i', { style: `width: ${queued ? 100 : p}%` }))));
  }
  function ready(job) {
    const length = t.duration * 100 / job.speed;
    // „#arr”: jak własny układ, czasy tekstu, pętli i metronomu z oryginału tu nie pasują
    const v = { ...t, _key: `${t.id}#arr-t${job.name}`, title: `${t.title} (${job.label})`, duration: length, stream_url: job.stream_url, download_url: job.download_url };
    out.replaceChildren(h('div.pitch-row', { testid: 'retempo-ready', dataset: { cardKey: keyOf(v) } }, playButton(v, { testid: 'retempo-play' }), h('b.pitch-name', { text: `Gotowe: ${fmtNum(job.speed)}%, ${fmtTime(length)}` }), ctaButton(v, { size: 'md', testid: 'retempo-download' })));
    syncPlayState();
  }
  return { el, refresh, follow(pct) { speed = tenth(pct); }, destroy: forget };
}
