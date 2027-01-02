// Link, z którego wybrana osoba bez konta posłucha całego utworu (docs/API.md, „Pełny utwór z linku”). Tylko administrator.
import { api } from '../api.js';
import { h, fmtAgo, fmtDate, plural } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { copyField, copyText, pageUrl } from './copy-field.js';
import { field, bindForm } from './form.js';
import { toast, toastError } from './toast.js';

const DAYS = [[1, '1 dzień'], [7, '7 dni'], [30, '30 dni'], [90, '90 dni'], [365, 'rok']], PLAYS_MAX = 1000, NOTE_MAX = 80;
const DEAD = { expired: 'Termin minął', spent: 'Odsłuchy wykorzystane', gone: 'Utworu nie ma w bibliotece' };

/** Wiersz z linkiem; `name`: czy pokazać tytuł utworu, `onRemoved` po usunięciu. */
export function linkRow(x, { name = false, onRemoved, failed }) {
  const alive = x.state === 'ok', what = name ? `${x.track.artist} – ${x.track.title}` : x.note || 'Link bez opisu';
  const facts = [alive ? `do ${fmtDate(x.until)}` : DEAD[x.state], x.plays_max ? `odsłuchy: ${x.plays} z ${x.plays_max}` : plural(x.plays, 'odsłuch', 'odsłuchy', 'odsłuchów'), x.last_at ? `ostatni ${fmtAgo(x.last_at)}` : null];
  const copy = h('button.btn.sm', { type: 'button', testid: 'track-link-copy', 'aria-label': `Kopiuj link: ${what}`, text: 'Kopiuj' });
  copy.addEventListener('click', async () => { copy.textContent = (await copyText(pageUrl(x.path))) ? 'Skopiowano' : 'Nie udało się'; });
  const remove = h('button.btn.sm.ghost', { type: 'button', testid: 'track-link-remove', 'aria-label': `Usuń link: ${what}`, text: 'Usuń' });
  remove.addEventListener('click', async () => {
    remove.disabled = true;
    try { await api.deleteTrackLink(x.id); toast('Link usunięty, od razu przestał działać', { type: 'ok' }); onRemoved(x); } catch (e) { remove.disabled = false; failed(e, 'Nie udało się usunąć linku'); }
  });
  return h('li', { testid: 'track-link-row', dataset: { state: x.state } },
    h('div.t-text', name && x.state !== 'gone' ? h('a.t-title', { href: `#/t/${x.track.id}`, text: what }) : h('span.t-title', { text: what }),
      name && x.note ? h('span.t-sub', { text: x.note }) : null, h('span.t-sub', { text: facts.filter(Boolean).join(' · ') })),
    h('div.actions-inline', alive ? copy : null, remove));
}

export const trackLinkButton = (t) => h('button.btn', { type: 'button', testid: 'track-link-open', on: { click: () => openLinks(t) } }, icon('share'), 'Pełny utwór z linku');

function openLinks(t) {
  const failed = (e, msg) => toastError(e, msg);
  const made = h('div', { testid: 'track-link-made' }), list = h('ul.groups-list', { testid: 'track-link-list' }), had = h('div', { hidden: true }, h('h3', { text: 'Wysłane wcześniej' }), list);
  const off = h('p.note.warn', { testid: 'track-link-off', hidden: true }, icon('info'), h('span', 'Linki do pełnych utworów są wyłączone. ', h('a', { href: '#/settings/klienci', text: 'Otwórz ustawienia', on: { click: () => m.close() } })));
  const days = h('select.field', { id: 'track-link-days', testid: 'track-link-days' }, DAYS.map(([v, text]) => h('option', { value: v, text, selected: v === 7 })));
  const plays = field('track-link-plays', 'Ile razy można posłuchać', { type: 'number', min: 1, max: PLAYS_MAX, inputmode: 'numeric', placeholder: 'bez limitu', hint: 'Puste pole to dowolnie wiele razy.' });
  const note = field('track-link-note', 'Dla kogo', { maxlength: NOTE_MAX, autocomplete: 'off', placeholder: 'np. Studio tańca', hint: 'Widzisz to tylko Ty.' });
  const make = h('button.btn.primary', { type: 'submit', testid: 'track-link-make', text: 'Utwórz link' });
  const form = h('form', { testid: 'track-link-form', novalidate: true }, note.el, h('div.link-limits', h('div.form-field', h('label.label', { for: 'track-link-days', text: 'Jak długo działa' }), days), plays.el), make);
  const limit = () => (plays.value.trim() ? Number(plays.value) : null);
  const add = (x, first = false) => { const row = linkRow(x, { failed, onRemoved: () => { row.remove(); had.hidden = !list.children.length; if (made.dataset.id === String(x.id)) made.replaceChildren(); m.el.querySelector('[data-testid=track-link-note]').focus(); } }); if (first) list.prepend(row); else list.append(row); had.hidden = false; };
  bindForm(form, make, {
    check: () => [[plays, (plays.input.validity.badInput || (limit() !== null && !(Number.isInteger(limit()) && limit() >= 1 && limit() <= PLAYS_MAX))) && `Wpisz liczbę od 1 do ${PLAYS_MAX} albo zostaw puste.`]],
    async send() {
      const x = await api.createTrackLink({ track_id: t.id, days: Number(days.value), plays: limit(), note: note.value.trim() });
      made.dataset.id = x.id;
      made.replaceChildren(copyField(x.path, { label: 'Link do pełnego utworu', testid: 'track-link-new', hint: `Działa do ${fmtDate(x.until)} włącznie.` }));
      made.querySelector('button').focus();
      note.input.value = '';
      add(x, true);
    },
  });
  const m = openModal({ title: `Pełny utwór z linku: ${t.title}`, testid: 'track-link', body: h('div.track-link',
    h('p.muted', { text: 'Osoba z linkiem posłucha całego utworu bez zakładania konta. Nie dostanie przycisku pobierania ani dostępu do reszty sklepu.' }), off, form, made, had) });
  api.trackLinks(t.id).then((r) => { off.hidden = r.on; form.hidden = !r.on; r.items.forEach((x) => add(x)); }).catch((e) => failed(e, 'Nie udało się wczytać linków'));
}
