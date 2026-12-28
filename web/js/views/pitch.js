// Zmiana tonacji: rozpoznana tonacja utworu (z poprawką), menu z „Zatwierdź” i trwała lista „Gotowe tonacje”.
// Znana tonacja daje menu po nazwach („h-moll (Bm) · +2 półtony”); bez niej (stary serwer, błąd) menu pokazuje same półtony.
// Każda zlecona tonacja ma swój wiersz (kolejka → postęp → ▶ i „Pobierz” albo błąd z ponowieniem).
// Zmiana wyboru w menu nie rusza listy, więc można zlecić kilka tonacji po kolei.
import { api } from '../api.js';
import { h, fmtNum, clamp } from '../util.js';
import { icon } from '../components/icons.js';
import { playButton, ctaButton, semitoneLabel, keyOf, syncPlayState } from '../components/product.js';
import { toast } from '../components/toast.js';
import { chordButton } from '../components/chord.js';
import { accounts } from '../accounts-api.js';
import { actionFailed } from '../components/track-actions.js';
import { session } from '../session.js';
import { createEta, withEta } from '../eta.js';
import { voiceBox } from '../components/voice.js';

const MAX_PITCH_DURATION = 3 * 3600; // limit serwera (docs/API.md)
const POLL_MS = 800;
const SURE = 0.6; // pewność rozpoznania to szacowana szansa trafienia; poniżej progu prosimy o sprawdzenie

// Tonika 0–11 od C. Polskie H = B, polskie B = B♭. Te same nazwy: backend/melodex/keys.py (pilnuje tego test).
export const KEY_NAMES = {
  minor: ['c-moll (Cm)', 'cis-moll (C♯m)', 'd-moll (Dm)', 'es-moll (E♭m)', 'e-moll (Em)', 'f-moll (Fm)',
    'fis-moll (F♯m)', 'g-moll (Gm)', 'gis-moll (G♯m)', 'a-moll (Am)', 'b-moll (B♭m)', 'h-moll (Bm)'],
  major: ['C-dur (C)', 'Des-dur (D♭)', 'D-dur (D)', 'Es-dur (E♭)', 'E-dur (E)', 'F-dur (F)',
    'Fis-dur (F♯)', 'G-dur (G)', 'As-dur (A♭)', 'A-dur (A)', 'B-dur (B♭)', 'H-dur (B)'],
};
export const keyName = (key, n = 0) => KEY_NAMES[key.mode][(((key.tonic + n) % 12) + 12) % 12];

/** „Zapamiętaj dla mnie” przy menu tonacji `select`; sync() odświeża przycisk i zwraca true, gdy jest niepotrzebny. */
export function rememberKey(t, select, name, testid) {
  const el = h('button.btn.ghost', { type: 'button', testid, hidden: true });
  const sync = () => {
    const mine = session.keys.get(t.id) || 0, n = Number(select.value);
    el.textContent = n === mine || !n ? 'Zapomnij moją tonację' : 'Zapamiętaj dla mnie';
    el.dataset.set = n === mine || !n ? '' : String(n);
    el.hidden = !session.features.has('track-key') || !session.user || !(n || mine);
    return el.hidden;
  };
  el.addEventListener('click', async () => {
    const n = Number(el.dataset.set) || 0;
    el.disabled = true;
    try {
      await accounts.rememberKey(t.id, n);
      if (n) session.keys.set(t.id, n); else session.keys.delete(t.id);
      toast(n ? `Zapamiętano: ${name(n)}` : 'Zapomniano tonację', { type: 'ok' });
    } catch (e) { actionFailed(e, 'Nie udało się zapamiętać tonacji'); } finally { el.disabled = false; sync(); }
  });
  return { el, sync };
}

const shownKeys = new Map(); // id utworu -> tonacja pokazywana na stronie; o zmianie mówi zdarzenie „melodex:key”
export const knownKey = (id) => shownKeys.get(id) || null;

/** „Ustaw” w podpowiedzi do głosu: wybiera tonację w menu, a zatwierdza ją człowiek. */
export const chooseKey = (select, apply) => (n) => {
  select.value = String(n);
  select.dispatchEvent(new Event('change'));
  (apply.disabled ? select : apply).focus();
};

const localKeys = new Map(); // id utworu -> tonacja wybrana przez gościa; znika po odświeżeniu strony

export function pitchPanel(t, signal, cleanups) {
  const tooLong = (t.duration || 0) > MAX_PITCH_DURATION;
  let key = null; // tonacja, od której liczymy nazwy; null = pokazujemy same półtony
  const name = (n) => (key ? `${keyName(key, n)} · ${n ? semitoneLabel(n) : 'oryginał'}` : semitoneLabel(n));

  const options = new Map();
  for (let n = 6; n >= -6; n--) options.set(n, h('option', { value: String(n) }));
  const select = h('select.field', { id: 'pitch-select', testid: 'pitch-select', disabled: tooLong }, [...options.values()]);
  select.value = '0';
  const apply = h('button.btn.primary', { type: 'button', testid: 'pitch-apply' }, icon('check'), 'Zatwierdź');
  const hint = h('p.pitch-hint', { role: 'status', testid: 'pitch-hint' });
  const list = h('ul.pitch-list', { testid: 'pitch-list' });
  // Własna tonacja utworu: po powrocie na stronę menu od razu ją pokazuje.
  const remember = rememberKey(t, select, name, 'pitch-remember');
  const listBox = h('div.pitch-done', { hidden: true }, h('h3', { text: 'Gotowe tonacje' }), list);

  const rows = new Map(); // półtony -> {el, status, timer, rename}
  let gone = false;
  cleanups.push(() => { gone = true; rows.forEach((r) => clearTimeout(r.timer)); });

  /** Stan menu: gotowe pozycje są oznaczone, a ich ponowne zlecanie nie ma sensu. */
  const syncForm = () => {
    for (const [n, o] of options) {
      const s = rows.get(n)?.status;
      o.textContent = name(n) + (s === 'ready' ? ' ✓ gotowa' : s === 'pending' ? ' … w przygotowaniu' : '');
    }
    const n = Number(select.value);
    const s = rows.get(n)?.status;
    apply.disabled = tooLong || !n || s === 'ready' || s === 'pending';
    hint.textContent = s === 'ready' ? 'Ta tonacja jest już gotowa — znajdziesz ją na liście poniżej.'
      : s === 'pending' ? 'Ta tonacja jest właśnie przygotowywana.' : '';
    for (const [k, r] of rows) r.el.classList.toggle('is-chosen', k === n);
    listBox.hidden = rows.size === 0;
    if (!tooLong) remember.sync();
  };

  const rowFor = (n) => {
    let r = rows.get(n);
    if (!r) {
      r = { el: h('li.pitch-row', { testid: 'pitch-row', dataset: { semitones: String(n) } }), status: null, timer: 0, rename: null, eta: createEta() };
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
        h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i'))));
      syncForm();
    }
    const bar = r.el.querySelector('.progress');
    const eta = r.eta(queued ? 0 : job.progress || 0);
    r.rename = () => {
      r.el.querySelector('.pp-text').textContent = `${name(n)} — ${text || (queued ? 'w kolejce, serwer kończy poprzedni utwór…' : withEta(`${pct}%`, eta))}`;
      bar.setAttribute('aria-label', `Przygotowanie: ${name(n)}`);
    };
    r.rename();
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
    const label = h('b.pitch-name');
    r.rename = () => { label.textContent = key ? `${keyName(key, n)} · ${job.label}` : job.label; };
    r.rename();
    r.el.dataset.cardKey = keyOf(variant);
    r.el.replaceChildren(playButton(variant, { testid: 'pitch-play' }), label,
      ctaButton(variant, { size: 'md', testid: 'pitch-download' }));
    syncForm();
    syncPlayState();
  };

  const showError = (n, message) => {
    const r = rowFor(n);
    r.status = 'error';
    const text = h('span');
    const retry = h('button.btn.sm', { type: 'button', testid: 'pitch-retry' }, icon('refresh'), 'Spróbuj ponownie');
    r.rename = () => {
      text.textContent = `${name(n)} — ${message}`;
      retry.setAttribute('aria-label', `Spróbuj ponownie: ${name(n)}`);
    };
    r.rename();
    retry.addEventListener('click', () => order(n));
    r.el.replaceChildren(h('div.pitch-error', { role: 'alert', testid: 'pitch-error' }, icon('error'), text, retry));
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

  if (options.has(session.keys.get(t.id))) select.value = String(session.keys.get(t.id));
  select.addEventListener('change', syncForm);
  apply.addEventListener('click', () => order(Number(select.value)));
  syncForm();

  // Tonacje przygotowane wcześniej (także przez innych) oraz te, które serwer właśnie liczy.
  api.pitchList(t.id, signal)
    .then(({ items }) => { for (const job of items) if (!rows.has(job.semitones)) handle(job.semitones, job); })
    .catch((e) => { if (e.name !== 'AbortError') console.warn(e); });

  const setKey = (next) => {
    key = next;
    rows.forEach((r) => r.rename?.());
    syncForm();
  };
  const keyBox = tooLong || !api.trackKey ? null : keyPanel(t, signal, cleanups, setKey);

  const minutes = Math.round(((t.duration || 0) / 60) * 5 / 60); // ok. 5 s na minutę nagrania
  return h('section.card-panel.pitch', { testid: 'pitch-panel' },
    h('h2', { text: 'Zmień tonację' }),
    h('p.muted', { text: tooLong ? 'Ten utwór jest za długi, żeby zmienić jego tonację (limit: 3 godziny).'
      : `Tempo i długość pozostają bez zmian.${minutes >= 1 ? ` To długie nagranie — przygotowanie potrwa około ${fmtNum(minutes)} min.` : ''}` }),
    keyBox,
    tooLong || !session.features.has('voice') ? null : voiceBox(t, signal, cleanups, chooseKey(select, apply)),
    h('div.pitch-form', h('label.label', { for: 'pitch-select', text: 'Nowa tonacja' }), select, apply, remember.el),
    hint, listBox);
}

/** „Tonacja utworu: a-moll (Am)” i poprawka: administratora dla wszystkich, gościa tylko u niego. */
export function keyPanel(t, signal, cleanups, onKey) {
  let state = null, admin = false, timer = 0, gone = false;
  cleanups.push(() => { gone = true; clearTimeout(timer); });

  const value = h('span.key-value', { testid: 'key-value' });
  const note = h('span.key-note', { testid: 'key-note' });
  const edit = h('button.btn.sm', { type: 'button', testid: 'key-edit', 'aria-expanded': 'false', 'aria-controls': 'key-form' });
  const mode = h('select.field', { id: 'key-mode', testid: 'key-mode' },
    h('option', { value: 'minor', text: 'moll' }), h('option', { value: 'major', text: 'dur' }));
  const tonic = h('select.field', { id: 'key-tonic', testid: 'key-tonic' });
  const save = h('button.btn.sm.primary', { type: 'button', testid: 'key-save', text: 'Zapisz dla wszystkich' });
  const use = h('button.btn.sm', { type: 'submit', testid: 'key-use' });
  const reset = h('button.btn.sm', { type: 'button', testid: 'key-reset' });
  const chosen = () => ({ tonic: Number(tonic.value), mode: mode.value });
  const chord = chordButton(() => current(), () => keyName(current()), { testid: 'key-chord' });
  const altChord = chordButton(() => state.alternative, () => keyName(state.alternative), { testid: 'key-chord-alt' });
  const info = h('p.muted');
  const err = h('p.field-error', { role: 'alert', testid: 'key-error' });
  const form = h('form.key-form', { id: 'key-form', testid: 'key-form', hidden: true, 'aria-label': 'Popraw tonację utworu' },
    h('div.key-fields', h('label.label', { for: 'key-mode', text: 'Tryb' }), mode, h('label.label', { for: 'key-tonic', text: 'Tonacja' }), tonic),
    h('div.key-actions', chordButton(chosen, () => keyName(chosen()), { testid: 'key-chord-chosen', label: 'Zagraj akord' }), save, use, reset), info, err);
  const box = h('div.key-box', { testid: 'key-box', hidden: true },
    h('div.key-line', h('span', { role: 'status' }, 'Tonacja utworu: ', value), chord, note, altChord, edit), form);

  const current = () => localKeys.get(t.id) || state?.key || null;

  const fillTonics = (chosen) => {
    tonic.replaceChildren(...KEY_NAMES[mode.value].map((text, i) => h('option', { value: String(i), text })));
    tonic.value = String(chosen);
  };

  const draw = () => {
    const local = localKeys.has(t.id), k = current();
    box.hidden = false;
    value.textContent = k ? keyName(k) : state.status === 'processing' ? 'rozpoznaję…' : 'nieznana';
    const unsure = k && !local && state.source === 'auto' && state.confidence < SURE;
    note.replaceChildren(...(local ? ['wybrana przez Ciebie'] : !unsure ? []
      : state.alternative ? ['niepewna, może też ', h('span.key-alt', { text: keyName(state.alternative) })] : ['niepewna']));
    note.classList.toggle('is-unsure', !!unsure);
    chord.hidden = !k;
    altChord.hidden = !(unsure && state.alternative);
    edit.textContent = k ? 'Popraw' : 'Podaj tonację';
    save.hidden = !admin;
    use.textContent = admin ? 'Tylko u mnie' : 'Zastosuj';
    use.classList.toggle('primary', !admin);
    reset.hidden = !(local || (admin && state.source === 'manual'));
    reset.textContent = local ? 'Cofnij moją zmianę' : 'Przywróć automatyczną';
    info.textContent = admin ? '„Tylko u mnie” działa do odświeżenia strony.'
      : 'Zmienia nazwy w menu tylko u Ciebie, do odświeżenia strony. Na stałe poprawia administrator.';
    onKey(k);
    shownKeys.set(t.id, k);
    document.dispatchEvent(new CustomEvent('melodex:key', { detail: t.id }));
  };

  const open = (on) => {
    form.hidden = !on;
    edit.setAttribute('aria-expanded', String(on));
    err.textContent = '';
    if (on) {
      const k = current() || { tonic: 9, mode: 'minor' };
      mode.value = k.mode;
      fillTonics(k.tonic);
      mode.focus();
    } else edit.focus();
  };

  const show = (s) => {
    state = s;
    draw();
    clearTimeout(timer);
    if (s.status === 'processing') timer = setTimeout(() => load(0), POLL_MS * 2);
  };

  async function load(fails) {
    try {
      const s = await api.trackKey(t.id, signal);
      if (!gone) show(s);
    } catch (e) {
      if (gone || e.name === 'AbortError') return;
      if (e.status === 0 && fails < 5) { timer = setTimeout(() => load(fails + 1), POLL_MS * 4); return; }
      if (state) show({ status: 'error' }); // pierwsza odpowiedź to błąd = serwer bez tej funkcji: zostają półtony
    }
  }

  /** Zapis poprawki dla wszystkich; null = wynik automatyczny. */
  const store = async (k) => {
    save.disabled = reset.disabled = true;
    err.textContent = '';
    try {
      const s = await api.saveTrackKey(t.id, k);
      localKeys.delete(t.id);
      if (!gone) { show(s); open(false); }
    } catch (e) {
      if (gone) return;
      if (e.status === 401) { admin = false; draw(); }
      err.textContent = e.status === 401 ? 'Sesja wygasła. Zaloguj się ponownie w Ustawieniach.' : e.message;
    } finally { save.disabled = reset.disabled = false; }
  };

  mode.addEventListener('change', () => fillTonics(tonic.value));
  edit.addEventListener('click', () => {
    if (!form.hidden) { open(false); return; }
    open(true);
    admin = session.isAdmin;
    draw();
  });
  form.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); open(false); } });
  form.addEventListener('submit', (e) => { e.preventDefault(); localKeys.set(t.id, chosen()); draw(); open(false); });
  save.addEventListener('click', () => store(chosen()));
  reset.addEventListener('click', () => {
    if (localKeys.delete(t.id)) { draw(); open(false); } else store(null);
  });

  load(0);
  return box;
}
