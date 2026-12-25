// Zmiana tonacji: menu z „Zatwierdź” i trwała lista „Gotowe tonacje”.
// Każda zlecona tonacja ma swój wiersz (kolejka → postęp → ▶ i „Pobierz” albo błąd z ponowieniem).
// Zmiana wyboru w menu nie rusza listy, więc można zlecić kilka tonacji po kolei.
import { api } from '../api.js';
import { h, fmtNum, clamp } from '../util.js';
import { icon } from '../components/icons.js';
import { playButton, ctaButton, semitoneLabel, keyOf, syncPlayState } from '../components/product.js';

const MAX_PITCH_DURATION = 3 * 3600; // limit serwera (docs/API.md)
const POLL_MS = 800;

export function pitchPanel(t, signal, cleanups) {
  const tooLong = (t.duration || 0) > MAX_PITCH_DURATION;
  const options = new Map();
  for (let n = 6; n >= -6; n--) options.set(n, h('option', { value: String(n), text: semitoneLabel(n) }));
  const select = h('select.field', { id: 'pitch-select', testid: 'pitch-select', disabled: tooLong }, [...options.values()]);
  select.value = '0';
  const apply = h('button.btn.primary', { type: 'button', testid: 'pitch-apply' }, icon('check'), 'Zatwierdź');
  const hint = h('p.pitch-hint', { role: 'status', testid: 'pitch-hint' });
  const list = h('ul.pitch-list', { testid: 'pitch-list' });
  const listBox = h('div.pitch-done', { hidden: true }, h('h3', { text: 'Gotowe tonacje' }), list);

  const rows = new Map(); // półtony -> {el, status, timer}
  let gone = false;
  cleanups.push(() => { gone = true; rows.forEach((r) => clearTimeout(r.timer)); });

  /** Stan menu: gotowe pozycje są oznaczone, a ich ponowne zlecanie nie ma sensu. */
  const syncForm = () => {
    for (const [n, o] of options) {
      const s = rows.get(n)?.status;
      o.textContent = semitoneLabel(n) + (s === 'ready' ? ' ✓ gotowa' : s === 'pending' ? ' … w przygotowaniu' : '');
    }
    const n = Number(select.value);
    const s = rows.get(n)?.status;
    apply.disabled = tooLong || !n || s === 'ready' || s === 'pending';
    hint.textContent = s === 'ready' ? 'Ta tonacja jest już gotowa — znajdziesz ją na liście poniżej.'
      : s === 'pending' ? 'Ta tonacja jest właśnie przygotowywana.' : '';
    for (const [k, r] of rows) r.el.classList.toggle('is-chosen', k === n);
    listBox.hidden = rows.size === 0;
  };

  const rowFor = (n) => {
    let r = rows.get(n);
    if (!r) {
      r = { el: h('li.pitch-row', { testid: 'pitch-row', dataset: { semitones: String(n) } }), status: null, timer: 0 };
      rows.set(n, r);
      // Kolejność jak w menu: od najwyższej tonacji.
      const after = [...rows.keys()].filter((k) => k < n).sort((a, b) => b - a)[0];
      list.insertBefore(r.el, after === undefined ? null : rows.get(after).el);
    }
    return r;
  };

  const showPending = (n, job, text) => {
    const r = rowFor(n);
    const pct = Math.round(clamp(job.progress || 0, 0, 1) * 100);
    const queued = job.status === 'queued';
    if (r.status !== 'pending') {
      r.status = 'pending';
      delete r.el.dataset.cardKey;
      r.el.replaceChildren(h('div.pitch-progress', { testid: 'pitch-progress' }, h('div.pp-text'),
        h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': `Przygotowanie: ${semitoneLabel(n)}` }, h('i'))));
      syncForm();
    }
    r.el.querySelector('.pp-text').textContent = `${semitoneLabel(n)} — ${text || (queued ? 'w kolejce, serwer kończy poprzedni utwór…' : `${pct}%`)}`;
    const bar = r.el.querySelector('.progress');
    bar.classList.toggle('indeterminate', queued);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = queued ? '' : `${pct}%`;
  };

  const showReady = (n, job) => {
    const r = rowFor(n);
    r.status = 'ready';
    const variant = {
      ...t, _key: `${t.id}@${n}`, title: `${t.title} (${job.label})`,
      stream_url: job.stream_url, download_url: job.download_url,
    };
    r.el.dataset.cardKey = keyOf(variant);
    r.el.replaceChildren(playButton(variant, { testid: 'pitch-play' }), h('b.pitch-name', { text: job.label }),
      ctaButton(variant, { size: 'md', testid: 'pitch-download' }));
    syncForm();
    syncPlayState();
  };

  const showError = (n, message) => {
    const r = rowFor(n);
    r.status = 'error';
    const retry = h('button.btn.sm', { type: 'button', testid: 'pitch-retry', 'aria-label': `Spróbuj ponownie: ${semitoneLabel(n)}` }, icon('refresh'), 'Spróbuj ponownie');
    retry.addEventListener('click', () => order(n));
    r.el.replaceChildren(h('div.pitch-error', { role: 'alert', testid: 'pitch-error' }, icon('error'), h('span', { text: `${semitoneLabel(n)} — ${message}` }), retry));
    syncForm();
  };

  const handle = (n, job) => {
    if (gone) return;
    if (job.status === 'ready') { showReady(n, job); return; }
    if (job.status === 'error') { showError(n, job.error || 'nie udało się zmienić tonacji.'); return; }
    showPending(n, job);
    rowFor(n).timer = setTimeout(() => poll(n, 0), POLL_MS);
  };

  async function poll(n, fails) {
    try { handle(n, await api.pitchStatus(t.id, n, signal)); } catch (e) {
      if (gone || e.name === 'AbortError') return;
      // Chwilowy brak sieci nie przerywa zadania na serwerze — próbujemy jeszcze kilka razy.
      if (e.status === 0 && fails < 5) { rowFor(n).timer = setTimeout(() => poll(n, fails + 1), POLL_MS * 2); return; }
      showError(n, e.status === 404 ? 'serwer został uruchomiony ponownie i przerwał zadanie.' : e.message);
    }
  }

  async function order(n) {
    if (!n || rows.get(n)?.status === 'pending') return;
    showPending(n, { status: 'queued' }, 'wysyłam zlecenie…');
    try { handle(n, await api.pitchStart(t.id, n)); } catch (e) {
      if (!gone) showError(n, e.status === 429 ? 'serwer jest zajęty, spróbuj za chwilę.' : e.message);
    }
  }

  select.addEventListener('change', syncForm);
  apply.addEventListener('click', () => order(Number(select.value)));
  syncForm();

  // Tonacje przygotowane wcześniej (także przez innych) oraz te, które serwer właśnie liczy.
  api.pitchList(t.id, signal)
    .then(({ items }) => { for (const job of items) if (!rows.has(job.semitones)) handle(job.semitones, job); })
    .catch((e) => { if (e.name !== 'AbortError') console.warn(e); });

  const minutes = Math.round(((t.duration || 0) / 60) * 5 / 60); // ok. 5 s na minutę nagrania
  return h('section.card-panel.pitch', { testid: 'pitch-panel' },
    h('h2', { text: 'Zmień tonację' }),
    h('p.muted', { text: tooLong ? 'Ten utwór jest za długi, żeby zmienić jego tonację (limit: 3 godziny).'
      : `Tempo i długość pozostają bez zmian.${minutes >= 1 ? ` To długie nagranie — przygotowanie potrwa około ${fmtNum(minutes)} min.` : ''}` }),
    h('div.pitch-form', h('label.label', { for: 'pitch-select', text: 'Tonacja' }), select, apply),
    hint, listBox);
}
