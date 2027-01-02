// Ustawienia → System → „Dziennik zmian”: kto i co zmienił w sklepie (docs/API.md, /api/settings/journal).
import { api } from '../api.js';
import { h, debounce, fmtDate, plural } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { ACTIONS } from './users.js';

const PAGE = 20;

export function journalSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  let items = [], seq = 0;
  const on = h('input', { type: 'checkbox', testid: 'journal-on', disabled: true });
  const pick = (id, label, all) => h('select.field', { testid: id, 'aria-label': label, on: { change: () => load() } }, h('option', { value: '', text: all }));
  const area = pick('journal-area', 'Dział', 'Wszystkie działy'), actor = pick('journal-actor', 'Kto', 'Wszystkie osoby');
  const q = h('input.field', { type: 'search', testid: 'journal-search', 'aria-label': 'Szukaj w dzienniku', placeholder: 'Szukaj, np. tytułu', autocomplete: 'off', maxlength: '100' });
  q.addEventListener('input', debounce(() => load(), 300));
  const list = h('ul.users-log', { testid: 'journal' }), count = h('p.muted', { role: 'status', testid: 'journal-count' });
  const more = h('button.btn', { type: 'button', testid: 'journal-more', text: 'Pokaż starsze', hidden: true, on: { click: () => load(true) } });

  /** Nowe działy i osoby dochodzą do wyboru, a to, co wybrane, zostaje. */
  function options(select, all) {
    const have = new Set([...select.options].map((o) => o.value));
    select.append(...all.filter(([v]) => !have.has(v)).map(([value, text]) => h('option', { value, text })));
  }
  const row = (e) => {
    const what = e.text ?? `${ACTIONS[e.action] || e.action}${e.detail ? ` ${e.detail}` : ''}`, detail = e.text == null ? '' : e.detail;
    return h('li', { testid: 'journal-row' }, h('div', `${what}${e.target || detail ? ': ' : ''}`, e.target ? h('b', { text: e.target }) : null, detail ? `${e.target ? ', ' : ''}${detail}` : ''),
      h('div.muted', { text: `${e.actor}${e.helper ? ' (pomocnik)' : ''}, ${fmtDate(e.at, true)}` }));
  };
  async function load(older = false) {
    const my = ++seq, first = items.length;
    try {
      const r = await api.journal({ area: area.value, actor: actor.value, q: q.value.trim(), limit: PAGE, offset: older ? first : 0 }, signal);
      if (my !== seq || signal.aborted) return;
      on.checked = r.on; on.disabled = false;
      options(area, r.areas.map((a) => [a.id, a.name])); options(actor, r.actors.map((a) => [a, a]));
      items = older ? [...items, ...r.items.filter((e) => !items.some((x) => x.id === e.id))] : r.items;
      list.replaceChildren(...items.map(row));
      more.hidden = items.length >= r.total;
      count.textContent = r.total ? plural(r.total, 'wpis', 'wpisy', 'wpisów') : area.value || actor.value || q.value.trim() ? 'Nic nie pasuje do wybranych filtrów.' : r.on ? 'Nie ma jeszcze żadnych wpisów.' : 'Dziennik jest wyłączony.';
    } catch (e) { if (my === seq) failed(e, 'Nie udało się wczytać dziennika zmian'); }
  }
  on.addEventListener('change', async () => {
    on.disabled = true;
    try { on.checked = (await api.saveJournal(on.checked)).on; toast(on.checked ? 'Dziennik zmian włączony' : 'Dziennik zmian wyłączony', { type: 'ok' }); load(); } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });
  load();
  return h('section.card-panel', { testid: 'settings-journal' }, h('h2', { text: 'Dziennik zmian' }),
    h('p.muted', { text: 'Kto i kiedy zmienił coś w sklepie: ustawienia, opisy utworów, konta, wygląd i odpowiedzi klientom. Widać, co zmieniono, ale bez haseł i treści wiadomości.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Zapisuj zmiany' }), h('span.muted', { text: 'Zostaje 5000 ostatnich wpisów. Zmiany na kontach zapisują się zawsze.' }))),
    h('div.journal-filters', area, actor, q), count, list, more);
}
