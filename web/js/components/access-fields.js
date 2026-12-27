// Termin pełnego dostępu i limit pobrań: opisy i pola wspólne dla okna konta, zmian zbiorczych, nowych kont i własnego konta.
import { h, fmtNum, fmtDate } from '../util.js';
import { field } from './form.js';

/** Data bez godziny („2026-12-31”) nie może przejść przez strefę przeglądarki. */
export const dayName = (day) => day.split('-').reverse().join('.');
export const limitName = (l) => `${fmtNum(l.count)} na ${l.period === 'day' ? 'dzień' : 'miesiąc'}`;
export const accessName = (u) => (u.can_download ? 'Pełne utwory' : 'Tylko demo');
/** Dopiski pod dostępem: termin, limit albo kiedy dostęp się skończył. */
export const accessNotes = (u) => (u.can_download ? [u.access_until && `do ${dayName(u.access_until)}`, u.download_limit && limitName(u.download_limit)] : [u.access_until && `pełne do ${dayName(u.access_until)}`]).filter(Boolean);
/** quota: pole `quota` z /api/auth/me. */
export const quotaText = (q) => (q.left ? `Pobrania ${q.period === 'day' ? 'dzisiaj' : 'w tym miesiącu'}: zostało ${fmtNum(q.left)} z ${fmtNum(q.count)}.`
  : `Limit pobrań jest wyczerpany (${limitName(q)}). Następne od ${fmtDate(q.resets_at, true)}.`);

// Przeglądarka oddaje „” także dla niedokończonej daty i tekstu w polu liczby, a puste pole znaczy tu „bez ograniczeń”.
const number = (f, max) => {
  const n = Number(f.value);
  return (f.input.validity.badInput || (f.value && !(Number.isInteger(n) && n >= 1 && n <= max))) && `Wpisz liczbę od 1 do ${fmtNum(max)} albo zostaw puste.`;
};
const optional = (f) => (f.value ? Number(f.value) : null);

/** Pola zwracają {el, check(), read()}; check() daje pary [pole, błąd|false] jak w bindForm. */
export function untilField(id, value = null) {
  const f = field(id, 'Pełny dostęp do dnia', { type: 'date', value: value || '', hint: 'Puste: bez końca. Ten dzień liczy się cały, do północy według zegara serwera.' });
  return { el: f.el, field: f, check: () => [[f, f.input.validity.badInput && 'Wybierz cały dzień albo wyczyść pole.']], read: () => f.value || null, set: (v) => { f.input.value = v || ''; } };
}

export function daysField(id, value = null, { empty = 'bez końca', hint = 'Dzień założenia konta jest dodatkowo.' } = {}) {
  const f = field(id, 'Na ile dni', { type: 'number', inputmode: 'numeric', min: 1, max: 3650, placeholder: empty, value: value ?? '', hint });
  return { el: f.el, field: f, check: () => [[f, number(f, 3650)]], read: () => optional(f) };
}

export function limitField(id, value = null) {
  const f = field(id, 'Limit pobrań', { type: 'number', inputmode: 'numeric', min: 1, max: 100000, placeholder: 'bez limitu' });
  const period = h('select.field', { id: `${id}-period`, testid: `${id}-period` }, h('option', { value: 'day', text: 'na dzień' }), h('option', { value: 'month', text: 'na miesiąc' }));
  const set = (v) => { f.input.value = v?.count ?? ''; period.value = v?.period || 'day'; };
  set(value);
  return {
    el: h('div', h('div.limit-row', f.el, h('div.form-field', h('label.label', { for: `${id}-period`, text: 'Okres' }), period)),
      h('p.hint', { text: 'Liczy się każdy utwór, także w ZIP-ie, innej tonacji oraz sam wokal i podkład. Słuchanie jest bez limitu.' })),
    check: () => [[f, number(f, 100000)]], read: () => (f.value ? { count: Number(f.value), period: period.value } : null), set,
  };
}

/** Pokazuje błędy przy polach; false, gdy coś trzeba poprawić. */
export function valid(...parts) {
  const all = parts.flatMap((p) => p.check());
  for (const [f, msg] of all) f.setError(msg);
  const first = all.find(([, msg]) => msg);
  first?.[0].input.focus();
  return !first;
}
