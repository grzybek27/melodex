// Kto widzi utwór (tylko administrator): wszyscy, nikt poza administratorem albo wszyscy od wybranej chwili. Pliki zostają na miejscu.
import { api } from '../api.js';
import { h, nTracks, plural, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { emptyState } from './ui.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { field, bindForm } from './form.js';
import { actionFailed } from './track-actions.js';
import { render } from '../router.js';

/** Stan: [nazwa, opis] dla jednego utworu i dla wielu. */
const STATES = {
  visible: [['Widoczny', 'Jest w katalogu dla wszystkich.'], ['Widoczne', 'Są w katalogu dla wszystkich.']],
  hidden: [['Ukryty', 'Widzi go tylko administrator, dopóki go nie pokaże.'], ['Ukryte', 'Widzi je tylko administrator, dopóki ich nie pokaże.']],
  premiere: [['Premiera', 'Do wybranej chwili ukryty, potem sam pojawi się w katalogu jako nowość.'], ['Premiera', 'Do wybranej chwili ukryte, potem same pojawią się w katalogu jako nowości.']],
};
const WEEKDAY = ['w niedzielę', 'w poniedziałek', 'we wtorek', 'w środę', 'w czwartek', 'w piątek', 'w sobotę'];

const YEARS = 5; // dalszej premiery serwer nie przyjmie
const pad = (n) => String(n).padStart(2, '0');
const dayOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const timeOf = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const midnight = (d, shift = 0) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + shift);
const stateOf = (t) => (!t.hidden ? 'visible' : t.hidden.premiere ? 'premiere' : 'hidden');

/** „we wtorek, 5 stycznia 2027 o 18:00, czyli za 8 dni” */
function premiereText(at) {
  const days = Math.round((midnight(at) - midnight(new Date())) / 86_400_000); // zmiana czasu skraca albo wydłuża dobę o godzinę
  return `${WEEKDAY[at.getDay()]}, ${at.toLocaleDateString('pl-PL', { day: 'numeric', month: 'long', year: 'numeric' })} o ${timeOf(at)}, czyli ${days < 1 ? 'dzisiaj' : days === 1 ? 'jutro' : `za ${plural(days, 'dzień', 'dni', 'dni')}`}`;
}
/** „5 sty, 18:00”; rok tylko wtedy, gdy nie jest bieżący. */
function premiereShort(iso) {
  const at = new Date(iso);
  return at.toLocaleString('pl-PL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
}

// ---------- znaki ----------
/** Na kaflu i w wierszu. Słuchacz nie dostaje takich utworów, więc znak widzi tylko administrator. */
export function hiddenBadge(t) {
  if (!t.hidden) return null;
  const at = t.hidden.premiere;
  return h('span.hidden-badge', { testid: 'hidden-badge' }, icon(at ? 'clock' : 'eyeOff'), h('span', { text: at ? `Premiera ${premiereShort(at)}` : 'Ukryty' }));
}
/** Na stronie utworu, całym zdaniem. */
export function hiddenNote(t) {
  if (!t.hidden) return null;
  const at = t.hidden.premiere;
  return h('p.hidden-note', { testid: 'hidden-note' }, icon(at ? 'clock' : 'eyeOff'),
    h('span', h('b', { text: at ? `Premiera ${premiereText(new Date(at))}.` : 'Ukryty.' }), at ? ' Do tego czasu widzi go tylko administrator.' : ' Widzi go tylko administrator.'));
}
/** Właściciel listy ma wiedzieć, czemu jest krótsza; które to utwory, wie tylko administrator. */
const unavailableText = (n) => `${plural(n, 'utwór jest teraz niedostępny', 'utwory są teraz niedostępne', 'utworów jest teraz niedostępnych')}. ${n === 1 ? 'Wróci na swoje miejsce, gdy znów pojawi' : 'Wrócą na swoje miejsce, gdy znów pojawią'} się w katalogu.`;
export const unavailableNote = (n) => h('p.muted.unavailable-note', { testid: 'list-unavailable', text: n ? unavailableText(n) : '' });
/** Gdy poza nimi nic nie ma: zamiast „lista jest pusta” i notki pod spodem. */
export const unavailableState = (n) => emptyState('clock', 'Teraz nic tu nie ma', unavailableText(n));

// ---------- okno ----------
/** `tracks`: jeden utwór na jego stronie albo cały album. */
export function visibilityButton(tracks, label = 'Widoczność') {
  const b = h('button.btn.edit-open', { type: 'button', testid: 'visibility-open', 'aria-haspopup': 'dialog', 'aria-label': tracks.length === 1 ? `${label}: ${trackLabel(tracks[0])}` : null }, icon(tracks.every((t) => t.hidden) ? 'eyeOff' : 'eye'), label);
  b.addEventListener('click', () => visibilityDialog(tracks));
  return b;
}

/** onSaved() zaraz po zapisie; redraw() odświeża to, na co patrzy administrator (domyślnie całą stronę). */
export function visibilityDialog(tracks, { onSaved = () => {}, redraw = refreshPage } = {}) {
  const ids = [...new Set(tracks.map((t) => t.id))], many = ids.length > 1;
  const states = new Set(tracks.map(stateOf)), dates = new Set(tracks.map((t) => t.hidden?.premiere).filter(Boolean));
  const differ = states.size > 1 ? 'Te utwory mają teraz różną widoczność.' : dates.size > 1 ? 'Te utwory mają teraz różne daty premiery.' : null;
  const now = new Date(), start = dates.size === 1 ? new Date([...dates][0]) : midnight(now, 1);

  const radios = Object.entries(STATES).map(([v, texts]) => {
    const [title, text] = texts[many ? 1 : 0];
    const r = h('input', { type: 'radio', name: 'visibility', value: v, testid: `visibility-${v}`, checked: !differ && states.has(v) });
    r.addEventListener('change', sync);
    return { v, r, el: h('label.check-row', r, h('span', h('b', { text: title }), h('span.muted', { text }))) };
  });
  const day = field('visibility-day', 'Dzień', { type: 'date', value: dayOf(start), min: dayOf(now), max: dayOf(new Date(now.getFullYear() + YEARS, now.getMonth(), now.getDate())) });
  const time = field('visibility-time', 'Godzina', { type: 'time', value: timeOf(start) });
  const says = h('p.hint', { role: 'status', testid: 'visibility-when' });
  const when = h('div.visibility-when', h('div.visibility-fields', day.el, time.el), says);
  const none = h('p.field-error', { role: 'alert', testid: 'visibility-none' });

  const chosen = () => radios.find((x) => x.r.checked)?.v;
  const moment = () => { const at = new Date(`${day.value}T${time.value}`); return Number.isNaN(at.getTime()) ? null : at; };
  function sync() {
    none.textContent = '';
    when.hidden = chosen() !== 'premiere';
    const at = moment();
    says.textContent = !at ? '' : at <= new Date() ? 'Ta chwila już minęła.' : `${many ? 'Pojawią' : 'Pojawi'} się ${premiereText(at)}.`;
  }
  day.input.addEventListener('input', sync);
  time.input.addEventListener('input', sync);

  const save = h('button.btn.primary', { type: 'submit', testid: 'visibility-save' }, icon('check'), 'Zapisz');
  const form = h('form.edit-form.visibility-form', { testid: 'visibility-form', novalidate: true }, differ && h('p.hint', { testid: 'visibility-differ', text: differ }),
    h('fieldset.plain', h('legend.sr-only', { text: 'Kto widzi' }), radios.map((x) => x.el)), when, none,
    h('p.hint', { text: `Ukrycie zdejmuje ${many ? 'utwory' : 'utwór'} także z list i ulubionych słuchaczy. Po pokazaniu ${many ? 'wrócą' : 'wróci'} na swoje miejsce. Pliki na dysku się nie zmieniają.` }),
    h('div.edit-foot', h('button.btn.ghost', { type: 'button', testid: 'visibility-cancel', text: 'Anuluj', on: { click: () => m.close() } }), save));
  bindForm(form, save, {
    check: () => (chosen() !== 'premiere' ? [] : [
      [day, !day.value ? 'Wybierz dzień.' : time.value && (!moment() ? 'Sprawdź datę.' : moment() <= new Date() && 'Ta chwila już minęła. Wybierz późniejszą.')],
      [time, !time.value && 'Wpisz godzinę.'],
    ]),
    send: async () => {
      const state = chosen();
      if (!state) { none.textContent = 'Wybierz jedną z trzech możliwości.'; radios[0].r.focus(); return; }
      const { changed } = await api.setVisibility({ ids, state, ...(state === 'premiere' ? { at: moment().toISOString() } : {}) });
      m.close();
      onSaved();
      toast(!changed ? 'Nic się nie zmieniło' : state === 'visible' ? `Widoczne dla wszystkich: ${nTracks(changed)}` : state === 'hidden' ? `Ukryto: ${nTracks(changed)}` : `Zaplanowano premierę: ${nTracks(changed)}`, { type: changed ? 'ok' : 'info' });
      api.invalidate();
      await redraw(); // także bez zmian: ktoś mógł zrobić to samo przed chwilą, a strona pokazuje dawny stan
    },
    onError: (e) => {
      if (e.status === 401) { m.close(); actionFailed(e); return null; }
      return e.status === 422 && chosen() === 'premiere' ? [day, `${e.message}.`] : null;
    },
  });
  const m = openModal({ title: `Widoczność: ${many ? nTracks(ids.length) : trackLabel(tracks[0])}`, body: form, testid: 'visibility-dialog' });
  sync();
  (radios.find((x) => x.r.checked) || radios[0]).r.focus();
}

async function refreshPage() {
  await render();
  document.querySelector('#view [data-testid="visibility-open"]')?.focus({ preventScroll: true }); // nowy przycisk w miejscu tego, który otworzył okno
}
