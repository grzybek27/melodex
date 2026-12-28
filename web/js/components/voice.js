// „Tonacja do mojego głosu”: skala melodii, podpowiedź, o ile zmienić tonację, i okno „Twój głos” (docs/API.md).
// Skalę melodii zna serwer, a głos konto; u gościa zostaje w przeglądarce. Dopasowanie liczy voice-fit.js, śpiew do mikrofonu rozpoznaje voice-pitch.js.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, plural, clamp, store } from '../util.js';
import { icon } from './icons.js';
import { semitoneLabel } from './product.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { actionFailed } from './track-actions.js';
import { playNote, silence } from './chord.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { fit, noteName, HIGHEST, LOWEST, NARROWEST } from '../voice-fit.js';
import { canSing, holder, openMic } from '../voice-pitch.js';
import { shownSections } from '../track-page.js';

const POLL_MS = { processing: 3000, splitting: 15000 };
const LISTEN_MS = 50, QUIET_MS = 7000, MIC_MS = 60000; // jak często słuchamy, kiedy podpowiedzieć, co poprawić, i kiedy wyłączyć mikrofon
const OCTAVE = { '-2': 'dwie oktawy niżej', '-1': 'oktawę niżej', 1: 'oktawę wyżej', 2: 'dwie oktawy wyżej' };
const span = ({ low, high }) => `${noteName(low)}–${noteName(high)}`;
const spoken = ({ low, high }) => `od ${noteName(low)} do ${noteName(high)}`;

// ---------- mój głos ----------
const valid = (v) => Number.isInteger(v?.low) && Number.isInteger(v.high) && v.low >= LOWEST && v.high <= HIGHEST && v.high - v.low >= NARROWEST;
let unsaved = null; // głos gościa, gdy przeglądarka nie pozwala nic zapisać; działa do zamknięcia strony
function guestVoice() {
  const v = store.get('voice', null);
  return valid(v) ? v : unsaved;
}
function keepGuest(voice) {
  store.set('voice', voice);
  unsaved = store.get('voice', null) ? null : voice;
}
const myVoice = () => (session.user ? session.voice : guestVoice());

async function keepVoice(voice) {
  if (session.user) {
    if (voice) await accounts.saveVoice(voice); else await accounts.forgetVoice();
    session.voice = voice;
    keepGuest(null); // przeniesiony na konto
  } else keepGuest(voice);
}

// ---------- podpowiedź na stronie utworu ----------
const halves = (n) => plural(n, 'półton', 'półtony', 'półtonów');

/** [najważniejsze, reszta] */
function advice({ shift, octave, below, above }) {
  const sing = octave ? `śpiewaj ${OCTAVE[octave]} niż w nagraniu` : '';
  if (!below && !above) {
    return shift ? [`Dla Twojego głosu najlepiej: ${semitoneLabel(shift)}.`, `${sing ? `${sing.replace('ś', 'Ś')}, a cała` : 'Cała'} melodia zmieści się w Twoim głosie.`]
      : ['Pasuje do Twojego głosu bez zmiany tonacji.', sing ? `Tylko ${sing}.` : ''];
  }
  const off = [above && `najwyższe dźwięki będą o ${halves(above)} za wysokie`, below && `najniższe o ${halves(below)} za niskie`].filter(Boolean).join(', a ');
  return ['Cała melodia nie zmieści się w Twoim głosie.', `Najbliżej będzie ${shift ? `przy zmianie o ${semitoneLabel(shift)}` : 'bez zmiany tonacji'}${octave ? `, jeśli śpiewasz ${OCTAVE[octave]} niż w nagraniu` : ''}: ${off.replace(/^najniższe o/, 'najniższe dźwięki będą o')}.`];
}

/** Melodia na tle głosu: w nagraniu i po zmianie. Wszystkie liczby są też w opisie obrazka. */
function picture(scale, voice, best) {
  const moved = best.shift || best.octave, from = Math.min(scale.low, voice.low, best.low) - 2, to = Math.max(scale.high, voice.high, best.high) + 2;
  const bar = (cls, low, high) => h(`i.${cls}`, { style: { left: `${((low - from) / (to - from)) * 100}%`, width: `${((high - low) / (to - from)) * 100}%` } });
  const row = (name, { low, high }) => h('div.voice-row', h('span', { text: name }), h('b', { text: span({ low, high }) }),
    h('div.voice-track', bar('voice-mine', voice.low, voice.high), bar('voice-tune', low, high),
      low < voice.low ? bar('voice-out', low, Math.min(high, voice.low)) : null, high > voice.high ? bar('voice-out', Math.max(low, voice.high), high) : null));
  const after = best.shift ? `Po zmianie${best.octave ? `, ${OCTAVE[best.octave]}` : ''}` : best.octave ? `Śpiewana ${OCTAVE[best.octave]}` : '';
  const outside = [scale, best].some((x) => x.low < voice.low || x.high > voice.high);
  return h('div.voice-map', { role: 'img', testid: 'voice-map', 'aria-label': `Melodia w nagraniu: ${spoken(scale)}. ${moved ? `${after}: ${spoken(best)}. ` : ''}Twój głos: ${spoken(voice)}.` },
    row(moved ? 'W nagraniu' : 'Melodia', scale), moved ? row(after, best) : null,
    h('div.voice-legend', h('span.voice-key.is-tune', { text: 'melodia' }), h('span.voice-key.is-mine', 'Twój głos: ', h('b', { text: span(voice) })), outside ? h('span.voice-key.is-out', { text: 'poza Twoim głosem' }) : null));
}

/** Miejsce w panelu zmiany tonacji; samo się chowa, gdy nie ma nic do powiedzenia. choose(półtony) ustawia menu tonacji. */
export function voiceBox(t, signal, cleanups, choose) {
  let state = null, mayOrder = null, timer = 0, gone = false, seq = 0, dialog = null;
  const box = h('div.voice-box', { testid: 'voice-box', hidden: true });
  const openText = h('span'), open = h('button.btn.sm', { type: 'button', testid: 'voice-open' }, icon('mic'), openText);
  open.addEventListener('click', () => { dialog = openVoice(draw); });
  const note = (...kids) => h('p.muted.voice-note', { testid: 'voice-note' }, kids);

  function content({ status, scale }) {
    const voice = myVoice();
    if (status === 'processing') return [note('Sprawdzamy, jak wysoko śpiewa się ten utwór…')];
    if (status === 'splitting') return [note('Po rozdzieleniu utworu podpowiemy tonację do Twojego głosu.')];
    if (status === 'no_stems') return mayOrder ? [note('Żeby dopasować tonację do swojego głosu, najpierw rozdziel utwór na wokal i podkład.')] : [];
    if (status === 'error') return session.isAdmin ? [note('Nie udało się sprawdzić, jak wysoko śpiewa się ten utwór. Spróbujemy ponownie później.')] : [];
    if (!scale) return voice || session.isAdmin ? [note('W tym utworze nikt nie śpiewa wyraźnej melodii, więc nie ma czego dopasować do głosu.')] : [];
    openText.textContent = voice ? 'Zmień mój głos' : 'Dopasuj do mojego głosu';
    if (!voice) return [h('div.key-line', h('span', { testid: 'voice-scale' }, 'Melodia: ', h('b', { text: spoken(scale) })), open)];
    const best = fit(scale, voice), [main, rest] = advice(best);
    const set = best.shift ? h('button.btn.sm.primary', { type: 'button', testid: 'voice-set', on: { click: () => choose(best.shift) } }, icon('check'), `Ustaw ${semitoneLabel(best.shift)}`) : null;
    return [h('p.voice-advice', { testid: 'voice-advice' }, h('b', { text: main }), rest ? ` ${rest}` : ''), picture(scale, voice, best), h('div.key-line', set, open)];
  }
  function draw() {
    if (gone || !state) return;
    const kids = content(state);
    box.replaceChildren(...kids);
    box.hidden = !kids.length;
  }

  async function load(fails = 0) {
    const my = ++seq;
    clearTimeout(timer);
    try {
      const next = await api.trackVoice(t.id, signal);
      if (next.status === 'no_stems' && mayOrder == null) {
        const info = shownSections(t.sections).includes('stems') ? await api.stems(signal) : {}; // bez sekcji z przyciskiem nie ma czego radzić
        mayOrder = !!(info.available && info.can_order && t.duration && t.duration <= info.max_minutes * 60);
      }
      if (gone || my !== seq) return;
      state = next;
      draw();
      if (POLL_MS[next.status]) timer = setTimeout(load, POLL_MS[next.status]);
    } catch (e) {
      if (gone || my !== seq || e.name === 'AbortError') return;
      if ((e.status === 0 || e.status >= 500) && (fails < 5 || POLL_MS[state?.status])) { timer = setTimeout(() => load(fails + 1), POLL_MS.processing * 2); return; }
      state = null;
      box.hidden = true;
      if (e.status !== 404) console.warn('Tonacja do głosu:', e); // 404: starszy serwer albo funkcja wyłączona
    }
  }
  const onStems = (e) => { if (e.detail === t.id && state?.status !== 'ready') load(); }; // ktoś zlecił rozdzielenie albo właśnie się skończyło
  document.addEventListener('melodex:stems', onStems);
  cleanups.push(() => { gone = true; clearTimeout(timer); dialog?.close(); document.removeEventListener('melodex:stems', onStems); }); // razem z oknem gaśnie mikrofon
  load();
  return box;
}

// ---------- okno „Twój głos” ----------
const micProblem = (e) => ({
  NotAllowedError: 'Przeglądarka nie pozwala używać mikrofonu. Zezwól na to w ustawieniach tej strony albo wybierz dźwięk z listy.',
  NotFoundError: 'Nie znaleźliśmy mikrofonu. Podłącz go albo wybierz dźwięk z listy.',
  NotReadableError: 'Mikrofonu używa teraz inny program. Zamknij go albo wybierz dźwięk z listy.',
}[e.name] || 'Nie udało się włączyć mikrofonu. Wybierz dźwięk z listy.');

function openVoice(onChange) {
  const saved = myVoice(), start = saved || guestVoice(), notes = Array.from({ length: HIGHEST - LOWEST + 1 }, (_, i) => LOWEST + i);
  let mic = null, active = null, timer = 0, off = 0, asking = false, turn = 0; // turn: każde przerwanie unieważnia czekanie na zgodę

  const live = h('p', { role: 'status', testid: 'voice-live' }), heard = h('span.voice-heard', { testid: 'voice-heard' });
  const bar = h('div.progress', h('i')), meter = h('div.voice-meter', { 'aria-hidden': 'true', hidden: true }, heard, bar);
  const error = h('p.field-error', { role: 'alert', testid: 'voice-error' });
  const save = h('button.btn.primary', { type: 'button', testid: 'voice-save', text: 'Zapisz' });
  const cancel = h('button.btn', { type: 'button', text: 'Anuluj' });
  const forget = saved ? h('button.btn.ghost', { type: 'button', testid: 'voice-forget', text: 'Usuń mój głos' }) : null;

  const fields = [['low', 'Najniższy dźwięk', 'najniższy'], ['high', 'Najwyższy dźwięk', 'najwyższy']].map(([id, label, which]) => {
    const select = h('select.field', { id: `voice-${id}`, testid: `voice-${id}` }, h('option', { value: '', text: 'Wybierz' }), notes.map((n) => h('option', { value: String(n), text: noteName(n) })));
    select.value = start ? String(start[id]) : '';
    const play = h('button.btn', { type: 'button', testid: `voice-${id}-play`, 'aria-label': `Posłuchaj: ${label.toLowerCase()}` }, icon('play'), 'Posłuchaj');
    const singText = h('span'), sing = canSing() ? h('button.btn', { type: 'button', testid: `voice-${id}-sing` }, icon('mic'), singText) : null;
    const f = { label, which, select, play, sing, singText, get: () => (select.value ? Number(select.value) : null) };
    select.addEventListener('change', () => { rest(); say(''); check(); });
    play.addEventListener('click', () => { rest(); say(''); player.pause(); playNote(f.get()); }); // spod okna utworu nie da się zatrzymać
    sing?.addEventListener('click', () => (active === f ? (rest(), say('')) : listen(f)));
    f.el = h('div.voice-field', { role: 'group', 'aria-labelledby': `voice-${id}-label` }, h('label.label', { id: `voice-${id}-label`, for: `voice-${id}`, text: label }), h('div.voice-tools', select, play, sing));
    return f;
  });
  const [low, high] = fields;

  /** Tekst widoczny także w niskim oknie. Ten sam wpisany drugi raz czytnik ekranu czytałby od nowa. */
  function write(el, text) {
    if (el.textContent === text) return;
    el.textContent = text;
    if (text) el.scrollIntoView({ block: 'nearest' });
  }
  const say = (text) => write(live, text);
  function check() {
    const a = low.get(), b = high.get(), narrow = a != null && b != null && b - a < NARROWEST;
    write(error, narrow ? `Najwyższy dźwięk musi być co najmniej o ${halves(NARROWEST)} wyższy od najniższego.` : '');
    save.disabled = a == null || b == null || narrow;
    for (const f of fields) {
      f.play.disabled = f.get() == null;
      if (!f.sing) continue;
      f.sing.disabled = asking;
      f.sing.setAttribute('aria-pressed', String(active === f));
      f.singText.textContent = active === f ? 'Przerwij' : 'Zaśpiewaj';
    }
  }
  /** Koniec słuchania. Mikrofon zostaje włączony tylko między pierwszym a drugim dźwiękiem. */
  function rest(keep = false) {
    turn++;
    clearInterval(timer);
    active = null;
    meter.hidden = true;
    if (keep) limit(); else { clearTimeout(off); mic?.close(); mic = null; }
    check();
  }
  /** Minuta od teraz: słuchanie i czekanie na drugi dźwięk nie trwają dłużej. */
  function limit() {
    clearTimeout(off);
    if (mic) off = setTimeout(() => { rest(); say('Mikrofon wyłączył się po minucie. Możesz spróbować jeszcze raz.'); }, MIC_MS);
  }

  async function listen(f) {
    rest(true);
    const my = turn;
    player.pause();
    silence();
    say(`Zaśpiewaj ${f.which} dźwięk, który wychodzi Ci bez wysiłku, i trzymaj go przez chwilę.`);
    if (!mic) {
      asking = true;
      check();
      let opened = null, problem = null;
      try { opened = await openMic(); } catch (e) { problem = e; }
      asking = false;
      if (my !== turn) { opened?.close(); check(); return; } // okno zamknięte albo dźwięk wybrany już z listy
      if (problem) { say(micProblem(problem)); check(); f.sing.focus(); return; }
      mic = opened;
      limit();
    }
    active = f;
    check();
    f.sing.focus();
    meter.hidden = false;
    meter.scrollIntoView({ block: 'nearest' });
    const push = holder();
    let last = performance.now();
    timer = setInterval(() => {
      const now = performance.now(), { note, held } = push(mic.hear(), now);
      heard.textContent = note == null ? '–' : noteName(note);
      bar.firstElementChild.style.width = `${Math.round(held * 100)}%`;
      if (held >= 1) caught(f, clamp(note, LOWEST, HIGHEST));
      else if (held > 0.5) last = now;
      else if (now - last > QUIET_MS) say('Nie słyszymy jednego wyraźnego dźwięku. Zaśpiewaj głośniej, bliżej mikrofonu, i nie zmieniaj wysokości.');
    }, LISTEN_MS);
  }
  function caught(f, note) {
    const other = f === low ? high : low, more = other.get() == null;
    f.select.value = String(note);
    rest(more);
    say(`${f.label}: ${noteName(note)}.${more ? ` Naciśnij „Zaśpiewaj” przy ${other.which}m.` : ''}`);
    (more ? other.sing : save.disabled ? f.select : save).focus();
  }

  const finish = async (voice, message) => {
    rest();
    save.disabled = true;
    try { await keepVoice(voice); } catch (e) {
      if (e.status === 401) modal.close(); // logowanie jest pod oknem
      actionFailed(e, voice ? 'Nie udało się zapisać głosu' : 'Nie udało się usunąć głosu');
      check();
      if (voice) save.focus();
      return;
    }
    onChange();
    modal.close();
    toast(message, { type: 'ok' });
  };
  save.addEventListener('click', () => finish({ low: low.get(), high: high.get() }, 'Zapisano Twój głos'));
  forget?.addEventListener('click', () => finish(null, 'Usunięto Twój głos'));
  cancel.addEventListener('click', () => modal.close());

  const modal = openModal({ title: 'Twój głos', testid: 'voice-dialog', onClose: () => { rest(); silence(); }, footer: [forget, cancel, save],
    body: [h('p', { text: 'Podaj najniższy i najwyższy dźwięk, który śpiewasz bez wysiłku. Podpowiemy, w jakiej tonacji będzie Ci najwygodniej.' }),
      fields.map((f) => f.el), live, meter, error,
      h('p.muted', { testid: 'voice-privacy', text: `${canSing() ? 'Śpiewu nie nagrywamy ani nigdzie nie wysyłamy.' : 'Mikrofon działa tylko na stronie z HTTPS, więc wybierz dźwięki z listy i sprawdź je przyciskiem „Posłuchaj”.'} Zapisujemy tylko te dwa dźwięki, ${session.user ? 'na Twoim koncie' : 'w tej przeglądarce'}.` })] });
  check();
  return modal;
}
