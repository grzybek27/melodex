// „Zgłoś pomyłkę” na stronie utworu: rodzaj, chwila, która właśnie gra, i krótki opis (docs/API.md, „Zgłaszanie pomyłek”).
import { api } from '../api.js';
import { h, fmtTime } from '../util.js';
import { session } from '../session.js';
import { player } from '../player.js';
import { icon } from './icons.js';
import { field, bindForm, required } from './form.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';
import { actionFailed } from './track-actions.js';

/** Rodzaj: [nazwa dla klienta, nazwa dla administratora, funkcja sklepu, bez której go nie ma]. */
export const MISTAKES = {
  mute: ['Słychać niepożądane słowo albo wyciszono za dużo', 'Wyciszanie', 'clean'],
  lyrics: ['Tekst piosenki się nie zgadza', 'Tekst'],
  key: ['Zła tonacja', 'Tonacja', 'pitch'],
  tempo: ['Złe tempo', 'Tempo', 'bpm'],
  tags: ['Zły tytuł, wykonawca albo okładka', 'Opis utworu'],
  other: ['Coś innego', 'Inne'],
};
const TIMED = ['mute', 'lyrics'];

/** `contact`: link do wiadomości do sklepu albo null. */
export const mistakeButton = (t, contact) => h('button.track-report', { type: 'button', testid: 'mistake-open', text: 'Zgłoś pomyłkę', on: { click: () => mistakeDialog(t, contact) } });

function mistakeDialog(t, contact) {
  // Demo ma własny czas, więc miejsce znamy tylko przy całym utworze. Zapamiętane przy otwarciu, bo utwór gra dalej.
  const at = player.current?.id === t.id && !player.demo && player.time > 0 ? Math.round(player.time * 10) / 10 : null;
  const here = h('input', { type: 'checkbox', testid: 'mistake-here', checked: true });
  const place = at == null ? h('p.hint', { text: 'Napisz w opisie, w której minucie to słychać.' })
    : h('label.check-row', here, h('span', h('b', { text: `Dotyczy chwili ${fmtTime(at)}` }), h('span.muted', { text: 'To miejsce, w którym utwór był przy otwarciu tego okna.' })));
  const when = h('div', { testid: 'mistake-place', hidden: true }, place);
  const note = field('mistake-note', 'Opis (opcjonalnie)', { multiline: true, maxlength: 500 });
  const label = note.el.querySelector('label');
  const send = h('button.btn.primary', { type: 'submit', testid: 'mistake-send', text: 'Wyślij' });
  let kind = null;
  const missed = h('p.field-error', { role: 'alert', testid: 'mistake-kind-error' });
  const choices = Object.entries(MISTAKES).filter(([, [, , needs]]) => !needs || session.features.has(needs)).map(([id, [text]]) => {
    const r = h('input', { type: 'radio', name: 'mistake', value: id, testid: `mistake-${id}` });
    r.addEventListener('change', () => { kind = id; when.hidden = !TIMED.includes(id); label.textContent = id === 'other' ? 'Co jest nie tak?' : 'Opis (opcjonalnie)'; note.setError(''); what.setError(''); });
    return h('label.check-row', r, h('span', { text }));
  });
  const what = { input: choices[0].querySelector('input'), setError: (msg) => { missed.textContent = msg || ''; } };
  const form = h('form.dialog-form', { testid: 'mistake-form', novalidate: true }, h('fieldset.plain', h('legend', { text: 'Co się nie zgadza?' }), choices, missed), when, note.el, send);
  bindForm(form, send, {
    check: () => [[what, !kind && 'Wybierz, co się nie zgadza.'], ...(kind === 'other' ? [required(note, 'Napisz, co jest nie tak.')] : [])],
    send: async () => {
      await api.reportMistake(t.id, { kind, note: note.value.trim(), ...(TIMED.includes(kind) && at != null && here.checked ? { at } : {}) });
      m.close();
      toast('Zgłoszone. Dziękujemy!', { type: 'ok' });
    },
    onError: (e) => { if (e.status === 401) { m.close(); actionFailed(e); } return null; },
  });
  const m = openModal({ title: 'Zgłoś pomyłkę', testid: 'mistake-dialog', body: [h('p.muted', { text: `${t.artist} – ${t.title}` }), form,
    contact ? h('p.mistake-contact', icon('message'), h('span', 'Chcesz dostać odpowiedź? ', contact)) : null].filter(Boolean) });
  contact?.addEventListener('click', () => m.close());
}
