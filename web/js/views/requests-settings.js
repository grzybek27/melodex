// Ustawienia → Zgłoszenia: na jakie utwory i jakich wykonawców czekają użytkownicy.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, fmtNum, plural, debounce } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { openModal } from '../components/modal.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { STATUS, requestName, statusBadge, nVotes } from '../components/request-track.js';
import { spotifyField, spotifyLine } from '../components/spotify-link.js';
import { productHref } from '../components/product.js';
import { hiddenBadge } from '../components/visibility.js';
import { session } from '../session.js';

const PAGE = 20;
const nRequests = (n) => plural(n, 'zgłoszenie', 'zgłoszenia', 'zgłoszeń');

/** Okno z wyszukiwarką: load(q) -> [{name, sub, value}], wybór woła run(value). */
function pickDialog({ title, text, q, load, run, extra = null }) {
  const input = field('pick-search', 'Szukaj', { type: 'search', value: q, autocomplete: 'off', autofocus: true });
  const list = h('ul.list-picks', { testid: 'pick-list' }), info = h('p.muted', { role: 'status' }), err = h('p.field-error', { role: 'alert' });
  let turn = 0;
  const choose = async (b, value) => {
    b.disabled = true;
    err.textContent = '';
    try { await run(value); m.close(); } catch (e) { b.disabled = false; err.textContent = e.message; }
  };
  const look = async () => {
    const my = ++turn;
    try {
      const items = await load(input.value.trim());
      if (my !== turn) return;
      info.textContent = items.length ? '' : 'Nic nie znaleziono.';
      list.replaceChildren(...items.map((i) => {
        const b = h('button.list-pick', { type: 'button', testid: 'pick-item' }, h('span.t-text', h('span.t-title', { text: i.name }), h('span.t-sub', { text: i.sub })), icon('check'));
        b.addEventListener('click', () => choose(b, i.value));
        return h('li', b);
      }));
    } catch (e) { if (my === turn) info.textContent = e.message; }
  };
  input.input.addEventListener('input', debounce(look, 300));
  const skip = extra && h('button.btn', { type: 'button', testid: 'pick-skip', text: extra });
  skip?.addEventListener('click', () => choose(skip, null));
  const m = openModal({ title, body: [h('p.muted', { text }), input.el, info, list, err], footer: skip, testid: 'pick-dialog' });
  look();
}

export function requestsSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const on = h('input', { type: 'checkbox', id: 'requests-enabled', testid: 'requests-enabled', disabled: true });
  const links = h('input', { type: 'checkbox', testid: 'request-links', disabled: true });
  const linksRow = h('label.check-row', links, h('span', h('b', { text: 'Pole na link do Spotify' }), h('span.muted', { text: 'Serwer pyta Spotify, czy utwór z linku istnieje i jaki ma tytuł. Wysyła tylko numer utworu z linku.' })));
  links.addEventListener('change', async () => {
    links.disabled = true;
    try {
      links.checked = (await accounts.saveSettings({ request_links: links.checked })).request_links;
      if (links.checked) session.features.add('request-links'); else session.features.delete('request-links');
      toast(links.checked ? 'Linki do Spotify włączone' : 'Linki do Spotify wyłączone', { type: 'ok' });
    } catch (e) { links.checked = !links.checked; failed(e, 'Nie udało się zapisać'); } finally { links.disabled = false; }
  });
  on.addEventListener('change', async () => {
    on.disabled = true;
    try {
      on.checked = (await accounts.saveSettings({ requests: on.checked })).requests;
      if (on.checked) session.features.add('requests'); else session.features.delete('requests');
      toast(on.checked ? 'Zgłaszanie włączone' : 'Zgłaszanie wyłączone', { type: 'ok' });
    } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; }
  });

  // --- najbardziej wyczekiwani wykonawcy ---
  const wanted = h('div', { testid: 'wanted-artists' });
  const drawWanted = (items) => {
    const max = Math.max(1, ...items.map((a) => a.people));
    wanted.replaceChildren(h('h3', { text: 'Najbardziej wyczekiwani wykonawcy' }), items.length
      ? h('ol.wanted', items.map((a) => h('li', h('button.link-btn', { type: 'button', testid: 'wanted-artist', text: a.artist, title: `Pokaż zgłoszenia: ${a.artist}`, on: { click: () => { search.value = a.artist; reload(); search.scrollIntoView({ block: 'center' }); } } }),
        h('span.wanted-bar', { 'aria-hidden': 'true' }, h('i', { style: { width: `${(a.people / max) * 100}%` } })),
        h('span.muted', { text: `${nVotes(a.people)} · ${nRequests(a.requests)}` }))))
      : h('p.muted', { text: 'Pojawią się, gdy ktoś zgłosi utwór i poda wykonawcę.' }));
  };

  // --- lista zgłoszeń ---
  const search = h('input.field', { type: 'search', id: 'requests-search', testid: 'requests-search', placeholder: 'Tytuł albo wykonawca', 'aria-label': 'Szukaj w zgłoszeniach', autocomplete: 'off' });
  const status = h('select.field', { testid: 'requests-filter', 'aria-label': 'Pokaż zgłoszenia o statusie' });
  const sort = h('select.field', { testid: 'requests-sort', 'aria-label': 'Kolejność' }, h('option', { value: 'votes', text: 'Najwięcej osób' }), h('option', { value: 'newest', text: 'Najnowsze' }));
  const info = h('p.muted', { role: 'status', testid: 'requests-count' }), list = h('ul.requests', { testid: 'requests' });
  const more = h('button.btn', { type: 'button', testid: 'requests-more', text: 'Pokaż więcej', hidden: true });
  let items = [], total = 0, turn = 0;

  const drawFilter = (counts) => {
    const was = status.value;
    const all = Object.values(counts).reduce((a, b) => a + b, 0);
    status.replaceChildren(h('option', { value: '', text: `Wszystkie (${fmtNum(all)})` }), ...Object.entries(STATUS).map(([v, text]) => h('option', { value: v, text: `${text} (${fmtNum(counts[v])})` })));
    status.value = was;
  };
  async function load(append) {
    const my = ++turn;
    const r = await accounts.requests({ q: search.value.trim(), status: status.value, sort: sort.value, limit: append ? PAGE : Math.min(100, Math.max(PAGE, append === null ? items.length : 0)), offset: append ? items.length : 0 }, signal);
    if (my !== turn) return;
    items = append ? [...items, ...r.items.filter((x) => !items.some((y) => y.id === x.id))] : r.items;
    total = r.total;
    drawFilter(r.counts);
    info.textContent = total ? nRequests(total) : search.value.trim() || status.value ? 'Żadne zgłoszenie nie pasuje.' : 'Nikt jeszcze nic nie zgłosił.';
    list.replaceChildren(...items.map(row));
    more.hidden = items.length >= total;
  }
  const reload = () => load(false).catch((e) => failed(e, 'Nie udało się wczytać zgłoszeń'));
  const artists = () => accounts.wantedArtists(signal).then((r) => drawWanted(r.items));
  /** Po zmianie: ta sama liczba wierszy i świeże podsumowanie. */
  const refresh = () => Promise.all([load(null), artists()]).catch((e) => failed(e, 'Nie udało się wczytać zgłoszeń'));
  search.addEventListener('input', debounce(reload, 300));
  status.addEventListener('change', reload);
  sort.addEventListener('change', reload);
  more.addEventListener('click', async () => { more.disabled = true; try { await load(true); } catch (e) { failed(e, 'Nie udało się wczytać zgłoszeń'); } finally { more.disabled = false; } });

  const save = async (r, changes, text = 'Zapisano') => { await accounts.updateRequest(r.id, changes); toast(text, { type: 'ok' }); await refresh(); };
  const pickTrack = (r) => pickDialog({ title: 'Który to utwór?', text: 'Osoby, które na niego czekają, dostaną link w swoich zgłoszeniach.', q: requestName(r).replace(' – ', ' '), extra: 'Dodane, bez wskazywania utworu',
    load: async (q) => (await api.tracks({ q, limit: 8 }, signal)).items.map((t) => ({ name: t.title, sub: t.hidden ? `${t.artist} · ukryty` : t.artist, value: t.id })),
    run: (id) => save(r, { status: 'added', track_id: id }, 'Oznaczono jako dodane') });
  const mergeInto = (r) => pickDialog({ title: 'Połącz z innym zgłoszeniem', text: `„${requestName(r)}” zniknie, a czekające osoby przejdą do wybranego zgłoszenia.`, q: r.artist || r.title,
    load: async (q) => (await accounts.requests({ q, limit: 20 }, signal)).items.filter((x) => x.id !== r.id).map((x) => ({ name: requestName(x), sub: `${STATUS[x.status]} · ${nVotes(x.votes)}`, value: x.id })),
    run: async (id) => { await accounts.mergeRequest(r.id, id); toast('Połączono', { type: 'ok' }); await refresh(); } });
  function edit(r) {
    const t = field('edit-title', 'Tytuł', { value: r.title, maxlength: 200 }), a = field('edit-artist', 'Wykonawca', { value: r.artist, maxlength: 200 });
    const reply = field('edit-reply', 'Odpowiedź', { multiline: true, maxlength: 500, hint: 'Zobaczą ją osoby, które czekają na ten utwór.' });
    reply.input.value = r.reply || '';
    const link = spotifyField('edit-spotify', { value: r.spotify?.url || '', title: () => t.value, always: true });
    const btn = h('button.btn.primary', { type: 'submit', testid: 'edit-save', text: 'Zapisz' });
    const form = h('form.dialog-form', { testid: 'request-edit', novalidate: true }, t.el, a.el, link.el, reply.el, btn);
    bindForm(form, btn, { check: () => [required(t, 'Wpisz tytuł utworu.')],
      send: async () => { await save(r, { title: t.value.trim(), artist: a.value.trim(), reply: reply.value.trim(), ...(link.value !== (r.spotify?.url || '') ? { spotify: link.value } : {}) }); m.close(); },
      onError: (e) => (e.status === 422 && /link|Spotify/i.test(e.message) ? [link, e.message] : null) });
    const m = openModal({ title: 'Edytuj zgłoszenie', body: form, testid: 'request-edit-dialog' });
  }

  function row(r) {
    const state = h('select.field', { testid: 'request-state', 'aria-label': `Status: ${requestName(r)}` }, Object.entries(STATUS).map(([v, text]) => h('option', { value: v, text })));
    state.value = r.status;
    state.addEventListener('change', async () => {
      const next = state.value;
      if (next === 'added') { state.value = r.status; pickTrack(r); return; }
      state.disabled = true;
      try { await save(r, { status: next }); } catch (e) { state.value = r.status; failed(e, 'Nie udało się zapisać'); } finally { state.disabled = false; }
    });
    const button = (label, testid, click, cls = '') => h(`button.btn.sm.ghost${cls}`, { type: 'button', testid, text: label, 'aria-label': `${label}: ${requestName(r)}`, on: { click } });
    const song = (label, t) => [label, h('a', { href: productHref(t), text: `${t.artist} – ${t.title}` }), t.hidden ? ' ' : null, hiddenBadge(t)];
    const later = (r.track || r.candidate)?.hidden && h('div.muted', { testid: 'request-later', text: 'Kto na niego czeka, dowie się, gdy utwór pojawi się w katalogu.' });
    const known = r.candidate && h('div.request-known', { testid: 'request-candidate' }, h('span', song('W katalogu jest: ', r.candidate)),
      h('button.btn.sm', { type: 'button', testid: 'request-accept', text: 'To ten utwór', on: { click: async (e) => { e.target.disabled = true; try { await save(r, { status: 'added', track_id: r.candidate.id }, 'Oznaczono jako dodane'); } catch (x) { e.target.disabled = false; failed(x, 'Nie udało się zapisać'); } } } }));
    return h('li.request', { testid: 'request' },
      h('div.request-votes', { title: nVotes(r.votes) }, h('b', { text: fmtNum(r.votes) }), h('span', { text: plural(r.votes, 'osoba', 'osoby', 'osób').replace(/^\S+\s/, '') })),
      h('div.request-main', h('div.request-name', h('b', { text: r.title }), statusBadge(r.status)), r.artist ? h('div', { text: r.artist }) : null,
        h('div.muted', { title: fmtDate(r.created_at, true), text: `zgłoszone ${fmtAgo(r.created_at)}` }),
        r.track ? h('div', song('Utwór: ', r.track)) : null,
        spotifyLine(r),
        r.reply ? h('p.request-reply', h('b', { text: 'Odpowiedź: ' }), r.reply) : null, known, later,
        r.voters.length ? h('details', { testid: 'request-voters' }, h('summary', { text: r.voters.some((v) => v.note) ? 'Kto czeka i uwagi' : 'Kto czeka' }),
          h('ul', r.voters.map((v) => h('li', h('b', { text: v.name }), v.note ? `: ${v.note}` : ''))), r.votes > r.voters.length ? h('p.muted', { text: `i jeszcze ${fmtNum(r.votes - r.voters.length)}` }) : null) : null,
        h('div.request-actions', state, button('Edytuj', 'request-edit-open', () => edit(r)), button('Połącz', 'request-merge', () => mergeInto(r)),
          button('Usuń', 'request-delete', () => confirmDialog({ title: 'Usunąć zgłoszenie?', text: `${requestName(r)}. Zniknie też u osób, które na nie czekają. Nie da się tego cofnąć.`, label: 'Usuń', run: async () => { await accounts.deleteRequest(r.id); await refresh(); } })))));
  }

  drawFilter(Object.fromEntries(Object.keys(STATUS).map((s) => [s, 0])));
  accounts.settings().then((s) => { on.checked = s.requests; on.disabled = false; links.checked = s.request_links; links.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień zgłoszeń'));
  reload();
  artists().catch((e) => failed(e, 'Nie udało się wczytać zgłoszeń'));
  return [
    h('section.card-panel', { testid: 'settings-requests' }, h('h2', { text: 'Brakujące utwory' }),
      h('label.check-row', on, h('span', h('b', { text: 'Pozwól zgłaszać brakujące utwory' }), h('span.muted', { text: 'Zalogowani mogą zgłosić utwór, którego nie znaleźli. Po wyłączeniu zebrane zgłoszenia zostają.' }))), linksRow, wanted),
    h('section.card-panel', { testid: 'settings-requests-list' }, h('h2', { text: 'Zgłoszenia' }), h('div.request-tools', search, status, sort), info, list, more),
  ];
}
