// Ustawienia → Wiadomości: rozmowy z klientami (tę kartę ma też pomocnik) i wiadomości do klientów. docs/API.md, „Wiadomości”.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { confirmDialog } from '../components/lists.js';
import { field, bindForm, required } from '../components/form.js';
import { aboutTrack, chatLog, TEXT_MAX } from '../components/chat.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';

const PAGE = 20, SENT_PAGE = 10;
const LINK = /^(#\/|https?:\/\/[^\s/?#]+)\S*$/i;
const people = (n) => `${fmtNum(n)} ${n === 1 ? 'osoby' : 'osób'}`;

export function messagesSettings(signal, onExpired, open) {
  const failed = (e, prefix) => { if (e.name === 'AbortError') return; if (e.status === 401) onExpired(); else toastError(e, prefix); };
  const cards = [supportCard(signal, failed, () => {}, open), broadcast(signal, failed, open)];
  window.addEventListener('melodex:inbox', () => cards.forEach((c) => c.load()), { signal }); // dzwonek włącza się w innej karcie
  window.addEventListener('melodex:mail', () => cards[0].load(), { signal });
  return cards.map((c) => c.el);
}

/** Włącznik funkcji. `read()` i `save(on)` zwracają ustawienia, `draw` je pokazuje. */
function toggle(testid, title, text, read, save, draw, failed) {
  const box = h('input', { type: 'checkbox', testid, disabled: true });
  let asked = 0, shown = 0;
  const load = async () => { // także po zmianach w innych kartach
    const my = ++asked;
    try {
      const s = await read();
      if (my > shown) { shown = my; draw(s); }
    } catch (e) { failed(e, 'Nie udało się wczytać ustawień wiadomości'); }
  };
  box.addEventListener('change', async () => {
    box.disabled = true;
    shown = Infinity; // odpowiedź na pytanie sprzed zapisu cofnęłaby włącznik
    try { draw(await save(box.checked)); toast(box.checked ? 'Włączono' : 'Wyłączono', { type: 'ok' }); } catch (e) { box.checked = !box.checked; failed(e, 'Nie udało się zapisać'); } finally { shown = asked; box.disabled = false; box.focus({ preventScroll: true }); }
  });
  return { box, load, el: h('label.check-row', box, h('span', h('b', { text: title }), h('span.muted', { text }))) };
}

const bellNote = (testid, text, open) => h('div.bell-off', { testid, hidden: true }, h('p.note.warn', icon('info'), text), h('button.btn', { type: 'button', testid: `${testid}-open`, text: 'Ustaw dzwonek', on: { click: () => open('inbox-on') } }));

// ---------- rozmowy ----------
/** `onChange()` po każdej zmianie. Pomocnik nie ma tu włącznika ani usuwania, za to widzi, że wiadomości są wyłączone. */
export function supportCard(signal, failed, onChange, open = null) {
  const admin = session.isAdmin;
  let settings = { on: true }, state = 'open', items = [];
  const noteText = h('span'), note = bellNote('support-bell-off', noteText, open);
  const show = (s) => {
    settings = s;
    on.box.checked = s.on;
    on.box.disabled = false;
    note.hidden = !s.on || s.bell;
    offText.hidden = s.on;
    noteText.textContent = `Dzwonek nie pokazuje teraz odpowiedzi. Klient zobaczy je w „Mojej muzyce”, w zakładce „Wiadomości”${s.mail ? ', i dostanie e-mail' : ''}.`;
  };
  const offText = h('p.note.warn', { testid: 'support-switched-off', hidden: true }, icon('info'), h('span', { text: 'Administrator wyłączył wiadomości. Rozmowy możesz czytać, ale nie odpiszesz.' }));
  const on = toggle('support-on', 'Klienci mogą pisać do obsługi', 'Po wyłączeniu nikt nie napisze ani nie dostanie odpowiedzi, ale rozmowy zostają.', () => accounts.support(signal), accounts.saveSupport, show, failed);
  const list = h('div', { testid: 'support-threads', tabindex: '-1' }, spinner('Wczytywanie…'));
  const more = h('button.btn', { type: 'button', testid: 'support-more', text: 'Pokaż starsze', hidden: true, on: { click: () => loadList(true) } });
  const tabs = [['open', 'Otwarte'], ['closed', 'Zamknięte']].map(([id, text]) => h('button', { type: 'button', testid: `support-${id}`, 'aria-pressed': String(id === state), text, on: { click: () => {
    state = id;
    items = [];
    tabs.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.testid === `support-${id}`)));
    loadList();
  } } }));

  const row = (t) => h('li', { testid: 'support-thread', dataset: { id: t.id } },
    h('div.t-text', h('span.t-title', { text: t.subject }), h('div.t-sub', { title: fmtDate(t.updated_at, true), text: `${t.user.name}, ${fmtAgo(t.updated_at)}` }),
      h('blockquote.access-quote.chat-snippet', { text: `${t.last.staff ? `${t.last.author || 'Ty'}: ` : ''}${t.last.text}` })),
    t.user.blocked ? h('span.badge.warn', { text: 'Konto zablokowane' }) : t.waiting && !t.closed ? h('span.badge.new', { testid: 'support-waiting', text: 'Czeka' }) : null,
    h('div.actions-inline', h('button.btn.sm', { type: 'button', testid: 'support-read', text: t.closed ? 'Zobacz' : 'Odpowiedz', 'aria-label': `${t.closed ? 'Zobacz' : 'Odpowiedz'}: ${t.subject}, ${t.user.name}`, on: { click: () => dialog(t) } }),
      admin && h('button.btn.sm.ghost', { type: 'button', testid: 'support-delete', text: 'Usuń', 'aria-label': `Usuń rozmowę: ${t.subject}, ${t.user.name}`, on: { click: () => confirmDialog({
        title: 'Usunąć rozmowę?', text: `„${t.subject}”, ${t.user.name}. Zniknie także u klienta i nie da się jej odzyskać.`, label: 'Usuń',
        run: async () => { await accounts.deleteSupport(t.id); toast('Usunięto rozmowę', { type: 'ok' }); await loadList(); list.focus({ preventScroll: true }); } }) } })));

  async function loadList(older = false) {
    const asked = state;
    try {
      const r = await accounts.supportAll({ state, limit: older ? PAGE : Math.min(100, Math.max(PAGE, items.length)), offset: older ? items.length : 0 }, signal);
      if (asked !== state) return;
      items = older ? [...items, ...r.items.filter((t) => !items.some((x) => x.id === t.id))] : r.items;
      more.hidden = items.length >= r.total;
      list.replaceChildren(...(items.length ? [h('p.muted', { role: 'status', testid: 'support-count', text: state === 'closed' ? `Zamknięte: ${fmtNum(r.total)}` : `Otwarte: ${fmtNum(r.total)}, czeka na odpowiedź: ${fmtNum(r.waiting)}` }), h('ul.groups-list', items.map(row))]
        : [h('p.muted', { role: 'status', testid: 'support-empty', text: state === 'closed' ? 'Nie ma zamkniętych rozmów.' : 'Nie ma otwartych rozmów.' })]));
    } catch (e) {
      if (signal.aborted) return;
      failed(e, 'Nie udało się wczytać rozmów');
      if (!items.length) list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  }

  async function dialog(row_) {
    let t;
    try { t = await accounts.supportOne(row_.id); } catch (e) { failed(e, 'Nie udało się otworzyć rozmowy'); loadList(); return; }
    const log = h('div.chat-scroll', { tabindex: '0', role: 'region', 'aria-label': 'Przebieg rozmowy' });
    const text = field('support-answer', 'Odpowiedź', { multiline: true, rows: 4, maxlength: TEXT_MAX, autofocus: true });
    const end = h('input', { type: 'checkbox', testid: 'support-end' });
    const send = h('button.btn.primary', { type: 'submit', testid: 'support-answer-send', text: 'Wyślij odpowiedź' });
    const flip = h('button.btn', { type: 'button', testid: 'support-flip' });
    const form = h('form.chat-form', { testid: 'support-answer-form', novalidate: true }, text.el, h('label.check-row', end, h('span', { text: 'Zamknij rozmowę po wysłaniu' })), h('div.actions-inline', send, flip));
    const off = h('p.note.warn', { testid: 'support-off-note', hidden: settings.on }, icon('info'), h('span', { text: `Wiadomości są wyłączone, więc klient nie zobaczyłby odpowiedzi.${admin ? ' Włącz je, żeby odpisać.' : ''}` }));
    const draw = () => {
      log.replaceChildren(chatLog(t.messages, { mine: (m) => m.staff, who: (m) => (m.staff ? `${m.author || 'Ty'} (obsługa)` : t.user.name) }));
      log.scrollTop = log.scrollHeight;
      flip.textContent = t.closed ? 'Otwórz ponownie' : 'Zamknij rozmowę';
    };
    const trouble = (e) => { if (e.status === 401) { m.close(); failed(e); } return null; };
    bindForm(form, send, { check: () => [required(text, 'Wpisz odpowiedź.')], onError: trouble, send: async () => {
      t = await accounts.replySupport(t.id, { text: text.value, close: end.checked });
      m.close();
      toast(t.closed ? 'Wysłano i zamknięto rozmowę' : 'Wysłano odpowiedź', { type: 'ok' });
      onChange();
      await loadList();
    } });
    flip.addEventListener('click', async () => {
      flip.disabled = true;
      try { t = await accounts.closeSupport(t.id, !t.closed); draw(); toast(t.closed ? 'Rozmowa zamknięta' : 'Rozmowa otwarta', { type: 'ok' }); onChange(); await loadList(); } catch (e) { if (e.status === 401) m.close(); failed(e); } finally { flip.disabled = false; }
    });
    const m = openModal({ title: t.subject, testid: 'support-dialog', wide: true, body: [h('p.muted', { text: [t.user.name, t.user.email, t.user.blocked && 'konto zablokowane'].filter(Boolean).join(', ') }), aboutTrack(t.track), log, off, form] });
    if (!settings.on) { text.el.hidden = send.hidden = true; end.closest('label').hidden = true; }
    draw();
    m.el.querySelector('[data-testid="chat-track"] a')?.addEventListener('click', () => m.close());
  }

  on.load();
  loadList();
  return { load: on.load, el: h('section.card-panel', { testid: 'settings-support' }, h('h2', { text: 'Wiadomości od klientów' }), h('p.muted', { text: `Zalogowany klient pisze z „Mojej muzyki” albo od razu przy utworze. ${admin ? 'Nowe rozmowy widać też na Pulpicie.' : 'Twoją odpowiedź zobaczy podpisaną „Obsługa sklepu”, bez Twojej nazwy.'}` }),
    ...(admin ? [on.el, note] : [offText]), h('div.segmented', { role: 'group', 'aria-label': 'Które rozmowy' }, tabs), list, more) };
}

// ---------- wiadomość do klientów ----------
const STATE = { withdrawn: 'Cofnięta', expired: 'Wygasła' };

function broadcast(signal, failed, open) {
  let items = [], turn = 0;
  const noteText = h('span', { text: 'Dzwonek nie pokazuje teraz tych wiadomości, więc nikt by ich nie zobaczył. Włącz go, żeby wysyłać.' }), note = bellNote('broadcast-bell-off', noteText, open);
  const send = h('button.btn.primary', { type: 'submit', testid: 'broadcast-send', disabled: true, text: 'Dalej' });
  const show = (s) => {
    on.box.checked = s.on;
    on.box.disabled = false;
    note.hidden = !s.on || s.bell;
    form.hidden = !s.on;
    send.disabled = !s.bell;
  };
  const on = toggle('broadcast-on', 'Wiadomości do klientów', 'Po wyłączeniu wysłane wiadomości znikają spod dzwonka. Wrócą, gdy znowu włączysz.', () => accounts.broadcastSettings(signal), accounts.saveBroadcasts, show, failed);

  const who = h('select.field', { id: 'broadcast-group', testid: 'broadcast-group', 'aria-describedby': 'broadcast-count' }, h('option', { value: '', text: 'Wszyscy klienci' }));
  const count = h('p.hint', { id: 'broadcast-count', role: 'status', testid: 'broadcast-count' });
  const group = () => Number(who.value) || null;
  const recount = async () => {
    const my = ++turn;
    try { const n = (await accounts.broadcastAudience(group(), signal)).count; if (my === turn) count.textContent = n ? `Trafi do ${people(n)}.` : 'Nie ma tu nikogo, kto dostałby wiadomość.'; } catch (e) { if (my === turn && !signal.aborted) count.textContent = e.message; }
  };
  who.addEventListener('change', recount);
  document.addEventListener('melodex:groups', (e) => { // także po każdej zmianie kont i grup
    const was = who.value;
    who.replaceChildren(h('option', { value: '', text: 'Wszyscy klienci' }), ...e.detail.map((g) => h('option', { value: String(g.id), text: `Grupa: ${g.name}` })));
    who.value = e.detail.some((g) => String(g.id) === was) ? was : '';
    recount();
  }, { signal });

  const title = field('broadcast-title', 'Tytuł', { maxlength: 100, autocomplete: 'off' });
  const text = field('broadcast-text', 'Treść', { multiline: true, rows: 4, maxlength: 1000 });
  const link = field('broadcast-link', 'Link (opcjonalnie)', { maxlength: 500, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', placeholder: '#/packs', hint: 'Miejsce w sklepie, czyli część adresu od #/, albo strona zaczynająca się od https://.' });
  const form = h('form.stack-form.chat-form', { testid: 'broadcast-form', novalidate: true, hidden: true }, h('div.form-field', h('label.label', { for: 'broadcast-group', text: 'Do kogo' }), who, count), title.el, text.el, link.el, send);
  bindForm(form, send, {
    check: () => [required(title, 'Wpisz tytuł.'), required(text, 'Wpisz treść.'), [link, link.value.trim() && !LINK.test(link.value.trim()) && 'Link musi zaczynać się od #/ albo https://.']],
    send: async () => {
      const d = { title: title.value.trim(), text: text.value.trim(), link: link.value.trim(), group_id: group() };
      const n = (await accounts.broadcastAudience(d.group_id)).count;
      if (!n) throw new Error('Nie ma do kogo wysłać tej wiadomości.');
      const to = d.group_id ? who.selectedOptions[0].textContent : 'Wszyscy klienci';
      confirmDialog({ title: `Wysłać do ${people(n)}?`, text: `${to}. Wiadomość pojawi się pod dzwonkiem od razu. Kto założy konto później, już jej nie zobaczy.`, label: 'Wyślij',
        fields: [h('div.broadcast-look', { testid: 'broadcast-look' }, h('b', { text: d.title }), h('p', { text: d.text }), d.link ? h('p.muted', { text: `Link: ${d.link}` }) : null)],
        run: async () => {
          const r = await accounts.sendBroadcast(d);
          for (const f of [title, text, link]) f.input.value = '';
          toast(`Wysłano do ${people(r.count)}`, { type: 'ok' });
          await loadSent();
        } });
    },
    onError: (e) => { if (e.status === 401) failed(e); return /^Link/.test(e.message) ? [link, e.message] : null; },
  });

  const list = h('div', { testid: 'broadcasts-sent', tabindex: '-1' });
  const more = h('button.btn', { type: 'button', testid: 'broadcasts-more', text: 'Pokaż starsze', hidden: true, on: { click: () => loadSent(true) } });
  const row = (b) => h('li', { testid: 'broadcast-row' },
    h('div.t-text', h('span.t-title', { text: b.title }), h('div.t-sub', { title: fmtDate(b.sent_at, true), text: `${b.group ? `Grupa: ${b.group}` : 'Wszyscy klienci'}, wysłano do ${people(b.count)}, ${fmtAgo(b.sent_at)}` }),
      h('blockquote.access-quote', { text: b.text }), b.link ? h('div.t-sub', { text: `Link: ${b.link}` }) : null),
    STATE[b.state] ? h('span.badge', { class: b.state === 'withdrawn' ? 'warn' : '', testid: 'broadcast-state', text: STATE[b.state] }) : h('div.actions-inline', h('button.btn.sm', { type: 'button', testid: 'broadcast-withdraw', text: 'Cofnij', 'aria-label': `Cofnij wiadomość: ${b.title}`, on: { click: () => confirmDialog({
      title: 'Cofnąć wiadomość?', text: `„${b.title}” zniknie wszystkim spod dzwonka. Kto ją przeczytał, ten już ją zna.`, label: 'Cofnij',
      run: async () => { await accounts.withdrawBroadcast(b.id); toast('Wiadomość cofnięta', { type: 'ok' }); await loadSent(); list.focus({ preventScroll: true }); } }) } })));
  async function loadSent(older = false) {
    try {
      const r = await accounts.broadcasts({ limit: older ? SENT_PAGE : Math.min(100, Math.max(SENT_PAGE, items.length)), offset: older ? items.length : 0 }, signal);
      items = older ? [...items, ...r.items.filter((b) => !items.some((x) => x.id === b.id))] : r.items;
      more.hidden = items.length >= r.total;
      list.replaceChildren(...(items.length ? [h('h3.set-h3', { text: 'Wysłane' }), h('ul.groups-list', items.map(row))] : []));
    } catch (e) { failed(e, 'Nie udało się wczytać wysłanych wiadomości'); }
  }

  on.load();
  loadSent();
  return { load: on.load, el: h('section.card-panel', { testid: 'settings-broadcast' }, h('h2', { text: 'Wiadomość do klientów' }),
    h('p.muted', { text: 'Trafia pod dzwonek na 60 dni. Widzisz, do ilu osób poszła, ale nie to, kto ją przeczytał ani kto wyłączył takie wiadomości.' }), on.el, note, form, list, more) };
}
