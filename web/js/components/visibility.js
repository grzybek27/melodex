// Kto widzi utwór (tylko administrator): wszyscy, tylko wybrane grupy kont, nikt poza administratorem albo wszyscy od wybranej chwili. Pliki zostają na miejscu.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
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
  groups: [['Tylko dla grup', 'Widzą go tylko administrator i konta z wybranych grup.'], ['Tylko dla grup', 'Widzą je tylko administrator i konta z wybranych grup.']],
  hidden: [['Ukryty', 'Widzi go tylko administrator, dopóki go nie pokaże.'], ['Ukryte', 'Widzi je tylko administrator, dopóki ich nie pokaże.']],
  premiere: [['Premiera', 'Do wybranej chwili ukryty, potem sam pojawi się w katalogu jako nowość.'], ['Premiera', 'Do wybranej chwili ukryte, potem same pojawią się w katalogu jako nowości.']],
};
const WEEKDAY = ['w niedzielę', 'w poniedziałek', 'we wtorek', 'w środę', 'w czwartek', 'w piątek', 'w sobotę'];

const YEARS = 5; // dalszej premiery serwer nie przyjmie
const pad = (n) => String(n).padStart(2, '0');
const dayOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const timeOf = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const midnight = (d, shift = 0) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + shift);
const stateOf = (t) => (t.hidden ? (t.hidden.premiere ? 'premiere' : 'hidden') : t.groups ? 'groups' : 'visible');
const groupIds = (t) => (t.groups || []).map((g) => g.id);
const groupNames = (t) => t.groups.map((g) => `„${g.name}”`).join(', ');
/** Dane do setVisibility(), które przywracają obecny stan utworu. */
export const visibilityOf = (t) => ({ state: stateOf(t), ...(t.hidden?.premiere ? { at: t.hidden.premiere } : {}), ...(t.groups && stateOf(t) !== 'hidden' ? { groups: groupIds(t) } : {}) });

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
/** Na kaflu i w wierszu. Słuchacz nie dostaje ukrytych utworów ani nazw grup, więc znak widzi tylko administrator. */
export function hiddenBadge(t) {
  if (!t.hidden && !t.groups) return null;
  if (!t.hidden) return h('span.hidden-badge.for-groups', { testid: 'groups-badge', title: `Tylko dla: ${groupNames(t)}` }, icon('user'), h('span', { text: t.groups.length === 1 ? `Tylko: ${t.groups[0].name}` : `Tylko dla ${t.groups.length} grup` }));
  const at = t.hidden.premiere;
  return h('span.hidden-badge', { testid: 'hidden-badge' }, icon(at ? 'clock' : 'eyeOff'), h('span', { text: at ? `Premiera ${premiereShort(at)}` : 'Ukryty' }));
}
/** Na stronie utworu, całym zdaniem. */
export function hiddenNote(t) {
  if (!t.hidden && !t.groups) return null;
  if (!t.hidden) return h('p.hidden-note', { testid: 'groups-note' }, icon('user'), h('span', h('b', { text: `Tylko dla: ${groupNames(t)}.` }), ' Pozostali słuchacze go nie widzą.'));
  const at = t.hidden.premiere;
  return h('p.hidden-note', { testid: 'hidden-note' }, icon(at ? 'clock' : 'eyeOff'),
    h('span', h('b', { text: at ? `Premiera ${premiereText(new Date(at))}.` : 'Ukryty.' }), at ? ` Do tego czasu widzi go tylko administrator${t.groups ? `, a potem tylko: ${groupNames(t)}` : ''}.` : ' Widzi go tylko administrator.'));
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
  const assigned = new Set(tracks.map((t) => groupIds(t).join()));
  const differ = states.size > 1 ? 'Te utwory mają teraz różną widoczność.' : dates.size > 1 ? 'Te utwory mają teraz różne daty premiery.' : assigned.size > 1 ? 'Te utwory są teraz dla różnych grup.' : null;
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

  const limited = h('input', { type: 'checkbox', testid: 'visibility-limited', checked: !differ && states.has('premiere') && !!tracks[0].groups });
  limited.addEventListener('change', sync);
  when.append(h('label.check-row', limited, h('span', h('b', { text: 'Tylko dla wybranych grup' }), h('span.muted', { text: `Po premierze zobaczą ${many ? 'je' : 'go'} tylko te grupy.` }))));
  const list = h('div.visibility-list', h('p.muted', { text: 'Wczytywanie grup…' })), noGroup = h('p.field-error', { role: 'alert', testid: 'visibility-groups-error' });
  const pick = h('fieldset.plain.visibility-groups', { testid: 'visibility-picker' }, h('legend.label', { text: 'Grupy' }), list, noGroup);
  const boxes = () => [...list.querySelectorAll('input')], picked = () => boxes().filter((b) => b.checked).map((b) => Number(b.value));
  list.addEventListener('change', () => { noGroup.textContent = ''; });
  accounts.groups().then(({ items }) => {
    list.replaceChildren(...(items.length ? items.map((g) => h('label.check-row', h('input', { type: 'checkbox', testid: 'visibility-group', value: String(g.id), checked: !differ && groupIds(tracks[0]).includes(g.id) }),
      h('span', h('b', { text: g.name }), h('span.muted', { text: plural(g.members, 'konto', 'konta', 'kont') }))))
      : [h('p.muted', { testid: 'visibility-no-groups' }, 'Nie masz jeszcze żadnej grupy. Dodasz ją w ', h('a', { href: '#/settings/uzytkownicy', text: 'Ustawienia → Użytkownicy', on: { click: () => m.close() } }), '.')]));
  }).catch((e) => { list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); });

  const chosen = () => radios.find((x) => x.r.checked)?.v;
  const forGroups = () => chosen() === 'groups' || (chosen() === 'premiere' && limited.checked);
  const moment = () => { const at = new Date(`${day.value}T${time.value}`); return Number.isNaN(at.getTime()) ? null : at; };
  function sync() {
    none.textContent = '';
    when.hidden = chosen() !== 'premiere';
    pick.hidden = !forGroups();
    if (!pick.hidden) (chosen() === 'premiere' ? when : radios.find((x) => x.v === 'groups').el).after(pick);
    noGroup.textContent = '';
    const at = moment();
    says.textContent = !at ? '' : at <= new Date() ? 'Ta chwila już minęła.' : `${many ? 'Pojawią' : 'Pojawi'} się ${premiereText(at)}.`;
  }
  day.input.addEventListener('input', sync);
  time.input.addEventListener('input', sync);

  const save = h('button.btn.primary', { type: 'submit', testid: 'visibility-save' }, icon('check'), 'Zapisz');
  const form = h('form.edit-form.visibility-form', { testid: 'visibility-form', novalidate: true }, differ && h('p.hint', { testid: 'visibility-differ', text: differ }),
    h('fieldset.plain', h('legend.sr-only', { text: 'Kto widzi' }), radios.map((x) => x.el), when, pick), none,
    h('p.hint', { text: `Kto nie widzi ${many ? 'utworów, nie ma ich' : 'utworu, nie ma go'} także na swoich listach i w ulubionych. Po pokazaniu ${many ? 'wrócą' : 'wróci'} na swoje miejsce. Pliki na dysku się nie zmieniają.` }),
    h('div.edit-foot', h('button.btn.ghost', { type: 'button', testid: 'visibility-cancel', text: 'Anuluj', on: { click: () => m.close() } }), save));
  bindForm(form, save, {
    check: () => (chosen() !== 'premiere' ? [] : [
      [day, !day.value ? 'Wybierz dzień.' : time.value && (!moment() ? 'Sprawdź datę.' : moment() <= new Date() && 'Ta chwila już minęła. Wybierz późniejszą.')],
      [time, !time.value && 'Wpisz godzinę.'],
    ]),
    send: async () => {
      const state = chosen();
      if (!state) { none.textContent = 'Wybierz jedną z możliwości.'; radios[0].r.focus(); return; }
      const groups = forGroups() ? picked() : [];
      if (forGroups() && !groups.length) { noGroup.textContent = boxes().length ? 'Zaznacz przynajmniej jedną grupę.' : 'Najpierw dodaj grupę.'; (boxes()[0] || radios.find((x) => x.r.checked).r).focus(); return; }
      const { changed } = await api.setVisibility({ ids, state, ...(state === 'premiere' ? { at: moment().toISOString() } : {}), ...(groups.length ? { groups } : {}) });
      m.close();
      onSaved();
      toast(!changed ? 'Nic się nie zmieniło' : state === 'visible' ? `Widoczne dla wszystkich: ${nTracks(changed)}` : state === 'groups' ? `Tylko dla grup: ${nTracks(changed)}` : state === 'hidden' ? `Ukryto: ${nTracks(changed)}` : `Zaplanowano premierę: ${nTracks(changed)}`, { type: changed ? 'ok' : 'info' });
      api.invalidate();
      await redraw(); // także bez zmian: ktoś mógł zrobić to samo przed chwilą, a strona pokazuje dawny stan
    },
    onError: (e) => {
      if (e.status === 401) { m.close(); actionFailed(e); return null; }
      if (e.status === 409 && /grupy/.test(e.message)) { noGroup.textContent = e.message; return null; }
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
