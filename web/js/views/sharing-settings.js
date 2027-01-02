// Ustawienia → Użytkownicy → „Dzielenie konta”: z których kont korzysta naraz podejrzanie dużo urządzeń (docs/API.md, /api/settings/sharing).
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtNum, plural } from '../util.js';
import { spinner } from '../components/ui.js';
import { field } from '../components/form.js';
import { toast } from '../components/toast.js';

const MAX = 20;
const nDevices = (n) => plural(n, 'urządzenie', 'urządzenia', 'urządzeń');

/** {el, load()}; `onManage(user, back)` otwiera konto, `back()` mówi, gdzie ma potem wrócić fokus. */
export function sharingCard(signal, failed, onManage) {
  let saved = null, seq = 0;
  const on = h('input', { type: 'checkbox', testid: 'sharing-on', disabled: true, on: { change: () => save({ on: on.checked }, on) } });
  const limit = field('sharing-limit', 'Ostrzegaj powyżej tylu urządzeń naraz', { type: 'number', min: 1, max: MAX, inputmode: 'numeric', disabled: true, hint: 'Telefon, komputer i tablet jednej osoby to już 3.' });
  limit.input.addEventListener('change', () => {
    const n = Number(limit.value);
    if (!Number.isInteger(n) || n < 1 || n > MAX) { limit.setError(`Wpisz liczbę od 1 do ${MAX}.`); return; }
    save({ limit: n }, limit.input);
  });
  const list = h('div', { testid: 'sharing-list', tabindex: '-1', role: 'group', 'aria-label': 'Konta do sprawdzenia' }, spinner('Wczytywanie…'));

  function show(s) {
    saved = s;
    on.checked = s.on; on.disabled = false; limit.input.value = s.limit; limit.input.disabled = !s.on;
    list.replaceChildren(...(s.items.length ? [h('ul.groups-list', s.items.map(row))] : [h('p.muted', { testid: 'sharing-empty', text: s.on ? 'Żadne konto nie wygląda na dzielone.' : 'Ostrzeżenia są wyłączone.' })]));
  }
  function row(x) {
    const open = h('button.btn.sm', { type: 'button', testid: 'sharing-open', 'aria-label': `Otwórz konto: ${x.user.name}`, text: 'Otwórz konto', on: { click: () => onManage(x.user, () => (open.isConnected ? open : list)) } });
    const fine = h('button.btn.sm.ghost', { type: 'button', testid: 'sharing-fine', 'aria-label': `W porządku: ${x.user.name}`, title: 'Przez 30 dni nie ostrzegaj o tym koncie', text: 'W porządku' });
    fine.addEventListener('click', async () => {
      fine.disabled = true;
      try { await accounts.sharingFine(x.user.id); toast(`Przez 30 dni bez ostrzeżeń: ${x.user.name}`, { type: 'ok' }); show({ ...saved, items: saved.items.filter((y) => y !== x) }); list.focus({ preventScroll: true }); } catch (e) { fine.disabled = false; failed(e, 'Nie udało się zapisać'); }
    });
    return h('li', { testid: 'sharing-row', dataset: { id: x.user.id } }, h('div.t-text', h('span.t-title', { text: x.user.name }), h('span.t-sub', { text: x.user.email }),
      h('span.t-sub', { text: `Naraz ${nDevices(x.devices)} z ${plural(x.addresses, 'miejsca', 'miejsc', 'miejsc')} w sieci · ${x.days === 1 ? 'jeden dzień' : `w ${fmtNum(x.days)} dniach`} · ostatnio ${fmtAgo(x.last_at)}` })),
    h('div.actions-inline', open, fine));
  }
  async function save(changes, from) {
    if (Object.entries(changes).every(([k, v]) => saved[k] === v)) return;
    on.disabled = limit.input.disabled = true;
    try { show(await accounts.saveSharing(changes)); toast('Zapisano', { type: 'ok' }); } catch (e) { show(saved); failed(e, 'Nie udało się zapisać'); } finally { from.focus({ preventScroll: true }); }
  }
  async function load() {
    const my = ++seq;
    try { const s = await accounts.sharing(signal); if (my === seq) show(s); } catch (e) {
      if (my !== seq || signal.aborted) return;
      failed(e, 'Nie udało się wczytać ostrzeżeń');
      if (!saved) list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }
  load();
  return { load, el: h('section.card-panel', { testid: 'settings-sharing' }, h('h2', { text: 'Dzielenie konta' }),
    h('p.muted', { text: 'Konta, z których korzysta naraz wiele urządzeń, więc hasło mogła dostać więcej niż jedna osoba. Melodex niczego nie blokuje i nie pokazuje, czego ktoś słuchał.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Ostrzegaj o dzieleniu konta' }), h('span.muted', { text: 'Sprawa pojawi się też na Pulpicie. Klient o niczym się nie dowie.' }))),
    h('div.live-per-user', limit.el), list) };
}
