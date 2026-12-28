// „Moja muzyka” → Konto → Powiadomienia: co pokazuje dzwonek i czy wysyłać e-mail z nowościami.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { NOTIFY_HREF } from '../components/bell.js';
import { render } from '../router.js';
import { session } from '../session.js';

const KINDS = {
  followed: ['Nowe utwory obserwowanych wykonawców', 'Gdy w sklepie przybędzie coś od wykonawcy, którego obserwujesz.'],
  watched: ['Nowe w obserwowanych gatunkach i wyszukiwaniach', 'Gdy w sklepie przybędzie coś, co pasuje do obserwowanego gatunku, kolekcji albo wyszukiwania.'],
  request: ['Odpowiedzi na zgłoszenia', 'Gdy brakujący utwór zostanie dodany albo obsługa sklepu odpisze.'],
  access: ['Koniec pełnego dostępu', 'Tydzień wcześniej i gdy się skończy.'],
  access_reply: ['Odpowiedź na prośbę o dostęp', 'Gdy obsługa sklepu ją rozpatrzy.'],
  support_reply: ['Odpowiedzi od obsługi', 'Gdy obsługa sklepu odpisze na Twoją wiadomość.'],
  broadcast: ['Wiadomości od sklepu', 'Informacje, które sklep wysyła do klientów.'],
};
const EVERY = [['', 'Nie wysyłaj'], ['week', 'Raz w tygodniu'], ['month', 'Raz w miesiącu']];
const failed = (e) => { if (e.status === 401) { session.expire(); render(); } else toastError(e, 'Nie udało się zapisać'); };
export const slotName = (iso) => new Date(iso).toLocaleString('pl-PL', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });

export async function notify(body, signal) {
  const [kinds, digest] = await Promise.all([session.features.has('inbox') ? accounts.inboxChoices(signal) : {}, accounts.digest(signal)]);
  const parts = [];
  if (Object.keys(kinds).length) parts.push(bellCard(kinds));
  if (digest.offered) parts.push(digestCard(digest));
  body.append(h('a.btn.ghost.sm.back-konto', { href: '#/me/konto' }, icon('chevronLeft'), 'Konto'),
    ...(parts.length ? [h('h2.prefs-title', { text: 'Powiadomienia' }), h('p.muted', { text: 'Każda zmiana zapisuje się od razu.' }), h('div.prefs', { testid: 'notify' }, parts)]
      : [emptyState('bell', 'Powiadomienia są wyłączone', 'Administrator sklepu na razie ich nie udostępnia.')]));
}

function bellCard(kinds) {
  const rows = Object.entries(KINDS).filter(([k]) => k in kinds).map(([kind, [name, text]]) => {
    const box = h('input', { type: 'checkbox', checked: kinds[kind], testid: `notify-${kind}` });
    box.addEventListener('change', async () => {
      box.disabled = true;
      try {
        await accounts.saveInboxChoices({ [kind]: box.checked });
        toast('Zapisano', { type: 'ok' });
        session.syncNews().catch(() => {});
      } catch (e) { box.checked = !box.checked; failed(e); } finally { box.disabled = false; box.focus({ preventScroll: true }); }
    });
    return h('label.check-row', box, h('span', h('b', { text: name }), h('span.muted', { text })));
  });
  return h('section.card-panel', { testid: 'notify-bell' }, h('h2', { text: 'Pod dzwonkiem' }), h('p.muted', { text: 'Dzwonek jest na górze strony, obok konta.' }), rows);
}

function digestCard(d) {
  const next = h('p.hint', { id: 'digest-next', role: 'status', testid: 'digest-next' });
  const say = (s) => { next.textContent = s.every ? `Następny: ${slotName(s.next)}, na adres ${session.user.email}. Gdy nic nowego nie przybędzie, nie wyślemy nic.` : 'Teraz nic nie wysyłamy.'; };
  let now = d.every || '';
  const boxes = EVERY.map(([value, label]) => {
    const input = h('input', { type: 'radio', name: 'digest-every', value, checked: value === now, testid: `digest-${value || 'off'}` });
    input.addEventListener('change', async () => {
      boxes.forEach((b) => { b.disabled = true; });
      try {
        const s = await accounts.saveDigest(value || null);
        now = value;
        say(s);
        toast(value ? 'Zapisano' : 'E-maile z nowościami wyłączone', { type: 'ok' });
      } catch (e) { boxes.forEach((b) => { b.checked = b.value === now; }); failed(e); } finally { boxes.forEach((b) => { b.disabled = false; }); boxes.find((b) => b.checked)?.focus({ preventScroll: true }); }
    });
    return Object.assign(input, { row: h('label.check-row', input, h('span', h('b', { text: label }))) });
  });
  say(d);
  return h('section.card-panel', { testid: 'notify-digest' }, h('h2', { text: 'E-mail z nowościami' }),
    h('p.muted', { text: 'Nowe utwory obserwowanych, z Twoich gatunków i z całego sklepu. Wypiszesz się tu albo linkiem w wiadomości.' }),
    h('div', { role: 'radiogroup', 'aria-label': 'Jak często', 'aria-describedby': 'digest-next' }, boxes.map((b) => b.row)), next);
}

/** Karta w zakładce „Konto”, która tu prowadzi. */
export const notifyCard = () => h('section.card-panel.row', { testid: 'notify-card' }, h('div', h('h2', { text: 'Powiadomienia' }),
  h('p.muted', { text: [session.features.has('inbox') && 'co pokazuje dzwonek', session.features.has('digest') && 'e-mail z nowościami'].filter(Boolean).join(', ').replace(/^./, (c) => c.toUpperCase()) + '.' })),
h('a.btn', { href: NOTIFY_HREF, testid: 'notify-open' }, icon('bell'), 'Wybierz'));
