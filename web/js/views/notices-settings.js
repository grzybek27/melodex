// Ustawienia → System → „Powiadomienia e-mail”: wiadomość o poważnym problemie z serwerem (docs/API.md, /api/settings/notices).
import { req } from '../api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { field, bindForm } from '../components/form.js';
import { toast, toastError } from '../components/toast.js';

const URL_ = '/api/settings/notices';
const put = (d) => req(URL_, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(d) });

/** `open(target)` prowadzi do ustawienia o tym `target` (settings-index.js). */
export function noticesSettings(signal, onUnauthorized, open) {
  const body = h('div', spinner('Wczytywanie…'));
  let state = null;

  function draw(s) {
    state = s;
    const on = h('input', { type: 'checkbox', id: 'notices-enabled', testid: 'notices-enabled', checked: s.enabled, disabled: !s.mail && !s.enabled });
    on.addEventListener('change', async () => {
      on.disabled = true;
      try {
        state = await put({ enabled: on.checked });
        toast(state.enabled ? 'Powiadomienia włączone' : 'Powiadomienia wyłączone', { type: 'ok' });
      } catch (e) { on.checked = !on.checked; if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się zapisać'); } finally { on.disabled = !state.mail && !state.enabled; on.focus(); }
    });
    const to = field('notices-to', 'Adresy', { value: s.recipients.join(', '), placeholder: 'wszyscy administratorzy', inputmode: 'email', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false',
      hint: `Kilka adresów rozdziel przecinkami. Puste pole: wszyscy administratorzy (${s.admins.join(', ')}).` });
    const save = h('button.btn', { type: 'submit', testid: 'notices-save' }, icon('check'), 'Zapisz adresy');
    const test = h('button.btn', { type: 'button', testid: 'notices-test', disabled: !s.mail, text: 'Wyślij próbną wiadomość' });
    const result = h('p', { role: 'status', testid: 'notices-result' });
    const say = (text, bad = false) => { result.className = bad ? 'field-error' : 'muted'; result.textContent = text; };
    test.addEventListener('click', async () => {
      test.disabled = true;
      say('Wysyłam…');
      try { say(`Wysłano na: ${(await req(`${URL_}/test`, { method: 'POST' })).to.join(', ')}. Sprawdź skrzynkę, także spam.`); } catch (e) {
        if (e.status === 401) onUnauthorized();
        say(e.message, true);
      } finally { test.disabled = false; }
    });
    const form = h('form.stack-form.notices-form', { testid: 'notices-form', novalidate: true }, to.el, result, h('div.actions-inline', save, test));
    bindForm(form, save, {
      send: async () => {
        state = await put({ recipients: to.value.split(/[,;\s]+/).filter(Boolean) });
        to.input.value = state.recipients.join(', ');
        toast('Zapisano adresy', { type: 'ok' });
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return e.status === 422 ? [to, e.message] : null; },
    });
    body.replaceChildren(...(s.mail ? [] : [h('p.note.warn', { testid: 'notices-no-mail' }, icon('info'), h('span', { text: 'Najpierw ustaw serwer poczty. Bez niego Melodex niczego nie wyśle.' })),
      h('button.btn', { type: 'button', testid: 'notices-mail', text: 'Ustaw pocztę', on: { click: () => open('mail-host') } })]),
    h('label.check-row', on, h('span', h('b', { text: 'Wysyłaj powiadomienia' }), h('span.muted', { text: 'Jedna wiadomość, gdy problem trwa ponad 10 minut, i jedna, gdy minie.' }))), form);
  }

  const load = async () => {
    try {
      const s = await req(URL_, { signal });
      if (!signal.aborted && s.mail !== state?.mail) draw(s); // bez zmiany poczty nie ruszamy wpisanych adresów
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else if (!state) body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  };
  window.addEventListener('hashchange', () => { if (location.hash.startsWith('#/settings/system')) load(); }, { signal }); // poczta jest w innej kategorii
  load();
  return h('section.card-panel', { testid: 'settings-notices' }, h('h2', { text: 'Powiadomienia e-mail' }),
    h('p.muted', { text: 'Melodex napisze, gdy kończy się miejsce albo pamięć, zniknie folder z muzyką lub nie uda się aktualizacja.' }), body);
}
