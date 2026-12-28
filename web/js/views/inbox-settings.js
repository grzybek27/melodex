// Ustawienia → Konto → „Powiadomienia pod dzwonkiem” i „E-mail z nowościami” (docs/API.md, /api/settings/inbox i /api/settings/digest).
import { api } from '../api.js';
import { h, fmtDate, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { field, bindForm } from '../components/form.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';
import { slotName } from './me-notify.js';

const ROWS = [
  ['on', 'Pokaż dzwonek zalogowanym', 'Ikona na górze strony, obok konta. Każdy sam wybiera, o czym chce wiedzieć.'],
  ['followed', 'Nowe utwory obserwowanych wykonawców', 'Gdy w sklepie przybędzie coś od obserwowanego wykonawcy.'],
  ['watched', 'Nowe w obserwowanych gatunkach i wyszukiwaniach', 'Gdy w sklepie przybędzie coś, co pasuje do obserwowanego gatunku, kolekcji albo wyszukiwania.'],
  ['request', 'Odpowiedzi na zgłoszenia', 'Gdy zmienisz stan zgłoszonego utworu albo odpiszesz.'],
  ['access', 'Koniec pełnego dostępu', 'Tydzień przed końcem i po nim.'],
  ['access_reply', 'Odpowiedź na prośbę o dostęp', 'Gdy ją przyjmiesz albo odrzucisz.'],
  ['support_reply', 'Odpowiedzi od obsługi', 'Gdy odpiszesz na wiadomość klienta.'],
  ['broadcast', 'Wiadomości do klientów', 'Te, które wysyłasz w kategorii „Wiadomości”.'],
];
const DAYS = ['poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota', 'niedziela'];

export function inboxSettings(signal, onUnauthorized) {
  const boxes = {};
  const sync = () => { for (const [id, b] of Object.entries(boxes)) b.disabled = id !== 'on' && !boxes.on.checked; };
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const change = async (id) => {
    const box = boxes[id];
    for (const b of Object.values(boxes)) b.disabled = true;
    try {
      const s = await api.saveInboxSwitches({ [id]: box.checked });
      for (const [k, b] of Object.entries(boxes)) b.checked = s[k];
      toast('Zapisano', { type: 'ok' });
      window.dispatchEvent(new Event('melodex:inbox'));
      session.load().catch(() => {}); // dzwonek administratora od razu się zgadza
    } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { sync(); box.focus({ preventScroll: true }); }
  };
  const rows = ROWS.map(([id, name, text]) => {
    boxes[id] = h('input', { type: 'checkbox', testid: `inbox-${id}`, disabled: true, on: { change: () => change(id) } });
    return h('label.check-row', { class: id === 'on' ? '' : 'sub' }, boxes[id], h('span', h('b', { text: name }), h('span.muted', { text })));
  });
  api.inboxSwitches(signal).then((s) => { for (const [k, b] of Object.entries(boxes)) b.checked = s[k]; sync(); }).catch((e) => failed(e, 'Nie udało się wczytać powiadomień'));
  return h('section.card-panel', { testid: 'settings-inbox' }, h('h2', { text: 'Powiadomienia pod dzwonkiem' }),
    h('p.muted', { text: 'Wiadomości dla klientów na stronie sklepu. Nie widzisz, kto co dostał.' }), rows);
}

export function digestSettings(signal, onUnauthorized, open) {
  const body = h('div', spinner('Wczytywanie…'));
  let state = null;
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function draw(s) {
    state = s;
    const info = h('div.digest-info', { testid: 'digest-info' });
    const tell = () => info.replaceChildren(...facts(state).map(([name, text, bad]) => h('p', { class: bad ? 'field-error' : '' }, h('span.muted', { text: `${name}: ` }), text)));
    const on = h('input', { type: 'checkbox', testid: 'digest-enabled', checked: s.enabled, disabled: !s.mail && !s.enabled });
    on.addEventListener('change', async () => {
      on.disabled = true;
      try {
        state = await api.saveDigestSettings({ enabled: on.checked });
        tell();
        toast(state.enabled ? 'E-maile z nowościami włączone' : 'E-maile z nowościami wyłączone', { type: 'ok' });
        session.load().catch(() => {});
      } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = !state.mail && !state.enabled; on.focus({ preventScroll: true }); }
    });
    const pick = (id, label, items, value) => {
      const input = h('select.field', { id, testid: id }, items.map(([v, text]) => h('option', { value: v, text })));
      input.value = value;
      return { input, el: h('div.form-field', h('label.label', { for: id, text: label }), input) };
    };
    const day = pick('digest-weekday', 'Dzień', DAYS.map((d, i) => [i, d]), s.weekday);
    const hour = pick('digest-hour', 'Godzina', Array.from({ length: 24 }, (_, i) => [i, `${i}:00`]), s.hour);
    const count = pick('digest-count', 'Utworów w części', [3, 5, 8, 10, 15, 20, s.count].filter((v, i, a) => a.indexOf(v) === i).sort((a, b) => a - b).map((n) => [n, n]), s.count);
    const intro = field('digest-intro', 'Własny wstęp (opcjonalnie)', { multiline: true, value: s.intro, maxlength: 500, hint: 'Kilka zdań na początku każdej wiadomości.' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'digest-save' }, icon('check'), 'Zapisz');
    const look = h('button.btn', { type: 'button', testid: 'digest-preview', text: 'Zobacz wiadomość' });
    const test = h('button.btn', { type: 'button', testid: 'digest-test', disabled: !s.mail, text: 'Wyślij próbę do mnie' });
    const result = h('p', { role: 'status', testid: 'digest-result' });
    const say = (text, bad = false) => { result.className = bad ? 'field-error' : 'muted'; result.textContent = text; };
    test.addEventListener('click', async () => {
      test.disabled = true;
      say('Wysyłam…');
      try { say(`Wysłano na ${(await api.testDigest()).to}. Sprawdź skrzynkę, także spam.`); } catch (e) { if (e.status === 401) onUnauthorized(); say(e.message, true); } finally { test.disabled = false; }
    });
    look.addEventListener('click', async () => {
      look.disabled = true;
      try { preview(await api.digestPreview()); } catch (e) { failed(e, 'Nie udało się przygotować podglądu'); } finally { look.disabled = false; }
    });
    const form = h('form.stack-form.digest-form', { testid: 'digest-form', novalidate: true }, h('div.digest-when', day.el, hour.el, count.el),
      h('p.hint', { text: 'Co tydzień w ten dzień, a co miesiąc w pierwszy taki dzień miesiąca, według zegara serwera. Wiadomość ma części: od obserwowanych, z ulubionych gatunków i pozostałe nowe.' }), intro.el, result, h('div.actions-inline', save, look, test));
    bindForm(form, save, {
      send: async () => {
        state = await api.saveDigestSettings({ weekday: +day.input.value, hour: +hour.input.value, count: +count.input.value, intro: intro.value });
        intro.input.value = state.intro;
        tell();
        toast('Zapisano', { type: 'ok' });
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return e.status === 422 ? [intro, e.message] : null; },
    });
    tell();
    body.replaceChildren(...(s.mail ? [] : [h('p.note.warn', { testid: 'digest-no-mail' }, icon('info'), h('span', { text: 'Najpierw ustaw i włącz serwer poczty.' })),
      h('button.btn', { type: 'button', testid: 'digest-mail', text: 'Ustaw pocztę', on: { click: () => open('mail-host') } })]),
    h('label.check-row', on, h('span', h('b', { text: 'Wysyłaj e-maile z nowościami' }), h('span.muted', { text: 'Tylko osobom, które same się zapiszą. Gdy nic nowego nie przybyło, nikt nic nie dostaje.' }))), info, form);
  }

  const load = async () => {
    try {
      const s = await api.digestSettings(signal);
      if (!signal.aborted && s.mail !== state?.mail) draw(s); // bez zmiany poczty nie ruszamy wpisanego wstępu
    } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else if (!state) body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  };
  window.addEventListener('melodex:mail', load, { signal }); // pocztę włącza się w sąsiedniej karcie
  load();
  return h('section.card-panel', { testid: 'settings-digest' }, h('h2', { text: 'E-mail z nowościami' }), h('p.muted', { text: 'Nowe utwory raz w tygodniu albo w miesiącu, dobrane do każdej osoby.' }), body);
}

/** [nazwa, tekst, czy to błąd] */
function facts(s) {
  const { week, month } = s.subscribers, all = week + month, st = s.state;
  const out = [['Zapisani', all ? `${fmtNum(all)} (co tydzień ${fmtNum(week)}, co miesiąc ${fmtNum(month)})` : 'jeszcze nikt']];
  if (s.next) out.push(['Następna wysyłka', slotName(s.next.week)]);
  if (st) {
    out.push(['Ostatnia wysyłka', [`${fmtDate(st.at, true)}, ${plural(st.sent, 'wiadomość', 'wiadomości', 'wiadomości')}`, st.empty && `bez nowości: ${fmtNum(st.empty)}`, st.waiting && `czeka: ${fmtNum(st.waiting)}`, st.failed && `nieudane: ${fmtNum(st.failed)}`].filter(Boolean).join(', ')]);
    if (st.error && (st.failed || st.waiting)) out.push(['Powód', st.error, true]);
  }
  return out;
}

function preview(p) {
  // Pusty sandbox: treść wiadomości nie uruchomi skryptu ani nie otworzy linku w panelu.
  const frame = h('iframe.digest-frame', { sandbox: '', srcdoc: p.html, title: 'Podgląd wiadomości', testid: 'digest-frame' });
  openModal({ title: 'Tak wygląda wiadomość', testid: 'digest-dialog', wide: true, body: p.empty ? [h('p.muted', { text: 'W bibliotece nie ma jeszcze utworów.' })]
    : [h('p', h('span.muted', { text: 'Temat: ' }), p.subject), p.recent ? null : h('p.muted', { testid: 'digest-old', text: 'W ostatnim tygodniu nic nie przybyło, więc to przykład na wcześniejszych utworach.' }), frame] });
}
