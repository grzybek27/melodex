// Ustawienia → Dźwięk → „Przegląd wyciszeń”: miejsca znalezione przez automat w całej bibliotece, po kolei do odsłuchania i oceny.
import { api } from '../api.js';
import { h, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { KINDS } from '../components/content-mark.js';
import { SOURCE, stamp, bare } from '../components/clean-places.js';
import { player } from '../player.js';

const AROUND = 2; // s oryginału przed miejscem i po nim
const DONE = { keep: 'Zostaje wyciszone', remove: 'Nie będzie wyciszane' };

export function reviewSettings(signal, onUnauthorized) {
  const kind = h('select.field', { id: 'review-kind', testid: 'review-kind' }, h('option', { value: '', text: 'Wszystkie rodzaje' }), Object.entries(KINDS).map(([id, name]) => h('option', { value: id, text: name })));
  const status = h('p.muted', { testid: 'review-status', role: 'status' }), list = h('div', { testid: 'review-list' });
  const more = h('button.btn', { type: 'button', testid: 'review-more', text: 'Pokaż następne', hidden: true });
  let next = null, seq = 0, until = null, begun = false;

  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const at = (name, fn) => player.addEventListener(name, fn, { signal });
  /** Odsłuch kończy się sam chwilę po sprawdzanym miejscu. */
  at('time', () => { if (until && player.current?.id === until.id && player.time >= until.end) { until = null; player.audio.pause(); } });
  at('state', paint);
  at('track', () => { if (until && player.current?.id !== until.id) until = null; paint(); });
  signal.addEventListener('abort', () => { if (until) player.audio.pause(); until = null; });

  function paint() {
    for (const b of list.querySelectorAll('[data-testid=review-listen]')) {
      const on = !!until && b._key === until.key && player.active;
      if (b._on === on) continue;
      b._on = on;
      b.replaceChildren(icon(on ? 'pause' : 'play'));
      b.setAttribute('aria-label', `${on ? 'Zatrzymaj' : 'Posłuchaj oryginału'}: ${b._name}`);
    }
  }

  function row(t, p) {
    const name = `${p.text || KINDS[p.kind]}, ${stamp(p.start)}`, key = {};
    const listen = h('button.icon-btn', { type: 'button', testid: 'review-listen', 'aria-label': `Posłuchaj oryginału: ${name}` }, icon('play'));
    Object.assign(listen, { _key: key, _name: name });
    listen.addEventListener('click', () => {
      if (until?.key === key && player.active) { until = null; player.pause(); paint(); return; }
      const start = Math.max(0, p.start - AROUND);
      const ready = player.playTrack(t, start, { anyway: true, whole: true, preview: true });
      until = { id: t.id, end: p.end + AROUND, key };
      ready?.catch?.(() => {});
      paint();
    });
    const el = h('li.clean-row', { testid: 'review-row' }), what = h('div.clean-what', h('b', { text: p.text || KINDS[p.kind] }), h('span.muted', { text: ` · ${KINDS[p.kind]} · ${stamp(p.start)}${p.source === 'line' ? ` · ${SOURCE.line}` : ''}` }));
    const button = (text, testid, run, cls = '') => h(`button.btn.sm${cls}`, { type: 'button', testid, 'aria-label': `${text}: ${name}`, text, on: { click: run } });
    const busy = (on) => { for (const b of el.querySelectorAll('.actions-inline button')) b.disabled = on; };
    /** Oceniony wiersz zostaje na miejscu z „Cofnij”, żeby lista nie skakała pod palcem. */
    async function decide(verdict) {
      busy(true);
      try {
        await api.decideClean({ track_id: t.id, place: bare(p), verdict });
        if (signal.aborted) return;
        draw(verdict === 'undo' ? null : verdict);
        const rows = [...list.querySelectorAll('[data-testid=review-row]')];
        const go = verdict === 'undo' ? el : rows.slice(rows.indexOf(el) + 1).find((r) => !r.dataset.done) || el;
        go.querySelector(go === el && verdict !== 'undo' ? '[data-testid=review-undo]' : '[data-testid=review-listen]').focus({ preventScroll: go === el });
        player.expire(t.id);
      } catch (e) { busy(false); failed(e, 'Nie udało się zapisać'); }
    }
    async function everywhere() {
      busy(true);
      try {
        const words = await api.contentWords(signal);
        await api.saveContentWords({ ...words, skip: [...words.skip, p.text] });
        if (signal.aborted) return;
        dispatchEvent(new Event('melodex:words'));
        toast(`Dodano do słownika: nie ruszaj „${p.text}”`, { type: 'ok' });
        await load(true);
        kind.focus({ preventScroll: true });
      } catch (e) { busy(false); failed(e, 'Nie udało się dodać do słownika'); }
    }
    function draw(verdict) {
      if (verdict) el.dataset.done = verdict; else delete el.dataset.done;
      el.replaceChildren(listen, what, h('div.actions-inline', ...(verdict
        ? [h('span.muted', { testid: 'review-verdict', text: DONE[verdict] }), button('Cofnij', 'review-undo', () => decide('undo'))]
        : [button('Wyciszaj', 'review-keep', () => decide('keep')), button('Nie wyciszaj', 'review-remove', () => decide('remove')),
          p.source === 'word' && p.text && p.text.length <= 60 ? button('Nie wyciszaj nigdzie', 'review-everywhere', everywhere) : null].filter(Boolean))));
    }
    draw(null);
    return el;
  }

  async function load(fresh) {
    const my = ++seq;
    if (fresh) { next = null; begun = true; if (until) player.pause(); until = null; list.replaceChildren(spinner('Wczytywanie…')); }
    const had = document.activeElement === more; // wyłączony przycisk gubi fokus
    more.disabled = true;
    try {
      let count = 0, first = null, untimed = 0;
      do { // serwer szuka najwyżej sekundę, więc pusta strona nie znaczy jeszcze końca
        const r = await api.cleanReview({ ...(kind.value ? { kind: kind.value } : {}), ...(next ? { after: next } : {}) }, signal);
        if (my !== seq || signal.aborted) return;
        if (fresh) { list.replaceChildren(); fresh = false; }
        next = r.next;
        untimed = r.untimed;
        for (const { track: t, places } of r.items) {
          const part = h('section', { testid: 'review-track' }, h('h3', h('a', { href: `#/t/${t.id}`, text: `${t.artist} – ${t.title}` })), h('ul.clean-list', places.map((p) => row(t, p))));
          first ||= part;
          list.append(part);
          count += places.length;
        }
      } while (next && !count);
      const all = list.querySelectorAll('[data-testid=review-row]').length;
      status.textContent = (all ? `Do sprawdzenia na tej liście: ${plural(all, 'miejsce', 'miejsca', 'miejsc')}.` : 'Nie ma nic do sprawdzenia.')
        + (untimed ? ` ${plural(untimed, 'utwór pokaże', 'utwory pokażą', 'utworów pokaże')} się tu dopiero po przygotowaniu wersji, bo nie znamy jeszcze czasów słów.` : '');
      if (had && first) first.querySelector('button').focus();
      more.hidden = !next;
    } catch (e) {
      if (my !== seq || signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else if (fresh) list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message })); else toastError(e, 'Nie udało się wczytać');
    } finally { more.disabled = false; }
  }
  kind.addEventListener('change', () => load(true));
  more.addEventListener('click', () => load(false));

  const root = h('section.card-panel', { testid: 'settings-review' },
    h('div.panel-head', h('div', h('h2', { text: 'Przegląd wyciszeń' }), h('p.muted', { text: 'Posłuchaj po kolei miejsc, w których cichnie wokal, i zdecyduj, czy tak ma zostać. Ocenione nie wracają na listę.' }))),
    h('div.form-field', h('label.label', { for: 'review-kind', text: 'Rodzaj' }), kind), status, list, more,
    h('p.note', icon('info'), h('span', { text: '„Nie wyciszaj” dotyczy jednego miejsca, a „Nie wyciszaj nigdzie” dopisuje słowo do własnego słownika. Te odsłuchy nie liczą się do statystyk.' })));
  // Szukanie czyta teksty całej biblioteki, więc zaczyna się dopiero wtedy, gdy ktoś dojdzie do tej karty.
  const seen = new IntersectionObserver((entries) => { if (!begun && entries.some((e) => e.isIntersecting)) { seen.disconnect(); load(true); } });
  seen.observe(root);
  signal.addEventListener('abort', () => seen.disconnect());
  return root;
}
