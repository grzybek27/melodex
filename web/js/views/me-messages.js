// „Moja muzyka” → Wiadomości: rozmowy klienta z obsługą sklepu. Adresy: lista, /nowa (także ?utwor=id) i /<id rozmowy>.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, trackLabel } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { field, bindForm, required } from '../components/form.js';
import { aboutTrack, chatLog, TEXT_MAX } from '../components/chat.js';
import { toast } from '../components/toast.js';
import { actionFailed } from '../components/track-actions.js';
import { navigate, render } from '../router.js';
import { session } from '../session.js';

const HREF = '#/me/wiadomosci', NEW = `${HREF}/nowa`;
const back = () => h('a.btn.ghost.sm.back-konto', { href: HREF, testid: 'chat-back' }, icon('chevronLeft'), 'Wszystkie rozmowy');
const underBell = () => !!session.inbox?.kinds.includes('support_reply');
const status = (t) => (t.closed ? 'Zamknięta' : t.waiting ? 'Czeka na odpowiedź' : 'Obsługa odpisała');

export function messages(body, signal, { id, query }) {
  if (id === 'nowa') return compose(body, signal, Number(query.get('utwor')) || null);
  return id ? conversation(body, signal, id) : list(body, signal);
}

async function list(body, signal) {
  const { items } = await accounts.supportThreads(signal);
  const add = (cls) => h(`a.btn.primary${cls}`, { href: NEW, testid: 'support-new' }, icon('plus'), 'Nowa wiadomość');
  if (!items.length) { body.append(emptyState('message', 'Masz pytanie albo problem?', 'Napisz do obsługi sklepu. Odpowiedź znajdziesz tutaj.', add(''))); return; }
  body.append(h('section.section.my-requests', h('div.section-head', h('h2', { text: 'Wiadomości do obsługi' }), add('.sm')),
    h('ul.requests', { testid: 'support-list' }, items.map((t) => h('li.request', { testid: 'support-row' }, h('div.request-main',
      h('div.request-name', h('a.chat-open', { href: `${HREF}/${t.id}`, testid: 'support-open', text: t.subject }), t.news ? h('span.badge.new', { testid: 'support-news', text: 'Nowa odpowiedź' }) : h('span.badge', { text: status(t) })),
      h('p.chat-snippet', { text: `${t.last.staff ? 'Obsługa' : 'Ty'}: ${t.last.text}` }),
      h('div.muted', { title: fmtDate(t.updated_at, true), text: fmtAgo(t.updated_at) })))))));
}

async function compose(body, signal, trackId) {
  const track = trackId && await api.track(trackId, signal).catch(() => null); // utwór właśnie zniknął: zostaje zwykła wiadomość
  const subject = field('support-subject', 'Temat', { maxlength: 100, autocomplete: 'off', value: track ? 'Problem z utworem' : '' });
  const text = field('support-text', 'Wiadomość', { multiline: true, rows: 6, maxlength: TEXT_MAX, placeholder: track ? 'np. plik się nie pobiera albo opis jest błędny' : null });
  const btn = h('button.btn.primary', { type: 'submit', testid: 'support-send', text: 'Wyślij' });
  const form = h('form.stack-form.chat-form', { testid: 'support-form', novalidate: true }, track ? aboutTrack({ ...track, name: trackLabel(track) }) : null, subject.el, text.el, btn);
  bindForm(form, btn, {
    check: () => [required(subject, 'Wpisz temat.'), required(text, 'Wpisz wiadomość.')],
    send: async () => {
      const t = await accounts.startSupport({ subject: subject.value, text: text.value, ...(track ? { track_id: track.id } : {}) });
      toast(`Wysłano. Odpowiedź znajdziesz tutaj${underBell() ? ' i pod dzwonkiem' : ''}.`, { type: 'ok', timeout: 6000 });
      navigate(`${HREF}/${t.id}`, { replace: true });
    },
    onError,
  });
  body.append(back(), h('section.card-panel', h('h2', { text: 'Napisz do obsługi' }), h('p.muted', { text: `Wiadomość przeczyta obsługa sklepu. Odpowiedź przyjdzie tutaj${session.mail ? ' i na Twój e-mail' : ''}.` }), form));
}
const onError = (e) => { if (e.status === 401) { actionFailed(e); render(); } return null; };

async function conversation(body, signal, id) {
  let t;
  try { t = await accounts.supportThread(id, signal); } catch (e) {
    if (e.status !== 404 && e.status !== 422) throw e;
    body.append(back(), emptyState('message', 'Nie ma tej rozmowy', 'Mogła zostać usunięta przez obsługę sklepu.'));
    return undefined;
  }
  const badge = h('span.badge', { testid: 'chat-status', role: 'status' }), log = h('div'), info = h('p.muted', { testid: 'chat-closed' });
  const draw = () => {
    badge.textContent = status(t);
    info.textContent = t.closed ? 'Ta rozmowa jest zamknięta. Jeśli coś dopiszesz, otworzy się ponownie.' : '';
    info.hidden = !t.closed;
    log.replaceChildren(chatLog(t.messages, { mine: (m) => !m.staff, who: (m) => (m.staff ? 'Obsługa sklepu' : 'Ty') }));
    if (t.news) accounts.supportSeen(t.id).then(() => session.syncNews()).catch(() => {});
  };
  const text = field('support-text', 'Twoja wiadomość', { multiline: true, rows: 4, maxlength: TEXT_MAX });
  const btn = h('button.btn.primary', { type: 'submit', testid: 'support-send', text: 'Wyślij' });
  const form = h('form.stack-form.chat-form', { testid: 'support-form', novalidate: true }, info, text.el, btn);
  bindForm(form, btn, {
    check: () => [required(text, 'Wpisz wiadomość.')],
    send: async () => {
      t = await accounts.writeSupport(t.id, text.value);
      text.input.value = '';
      draw();
      toast('Wysłano', { type: 'ok' });
    },
    onError,
  });
  draw();
  body.append(back(), h('section.card-panel', h('div.request-name', h('h2', { text: t.subject }), badge), aboutTrack(t.track), log, form));
  // Odpowiedź przyszła przy otwartej rozmowie: dopisuje się sama, a zaczęty tekst zostaje.
  const fresh = async () => {
    if (!session.news.support) return;
    try { const now = await accounts.supportThread(id, signal); if (now.news) { t = now; draw(); } } catch { /* następna próba przy kolejnym odświeżeniu */ }
  };
  session.addEventListener('news', fresh);
  return () => session.removeEventListener('news', fresh);
}

/** Karta w zakładce „Konto”. */
export const supportCard = () => h('section.card-panel.row', { testid: 'support-card' }, h('div', h('h2', { text: 'Pomoc' }), h('p.muted', { text: 'Pytanie albo problem? Napisz do obsługi sklepu.' })),
  h('a.btn', { href: HREF, testid: 'support-card-open' }, icon('message'), 'Wiadomości'));
/** Link przy utworze. */
export const reportLink = (track, text = 'Zgłoś problem z utworem') => h('a.track-report', { href: `${NEW}?utwor=${track.id}`, testid: 'track-report', text });
/** Link w stopce. */
export const footLink = () => h('a', { href: NEW, testid: 'foot-support', text: 'Napisz do nas' });
