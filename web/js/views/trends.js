// Ustawienia → „Statystyki”: ruch w sklepie w czasie i ustawienia jego zbierania (docs/API.md, /api/settings/trends).
import { api } from '../api.js';
import { h, fmtNum, fmtDate, plural, artistHref, store } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { confirmDialog } from '../components/lists.js';
import { bindForm } from '../components/form.js';
import { kpi, chartCard, hbars, timeline } from '../charts.js';
import { segmented } from './me-history.js';

const PERIODS = [['7', '7 dni'], ['30', '30 dni'], ['90', '90 dni'], ['12m', '12 miesięcy']];
const BEFORE = { 7: 'poprzednich 7 dni', 30: 'poprzednich 30 dni', 90: 'poprzednich 90 dni', '12m': 'tego samego okresu rok wcześniej' };
const KEEP = [[12, '1 rok'], [24, '2 lata'], [60, '5 lat'], ['', 'Bez końca']];
const nDays = (n) => plural(n, 'dzień', 'dni', 'dni');
const num = (v) => (v == null ? '–' : v.toLocaleString('pl-PL', { maximumFractionDigits: 1 }));
const day = (iso, opts = { day: 'numeric', month: 'short' }) => new Date(`${iso}T12:00:00`).toLocaleDateString('pl-PL', opts); // data lokalna, nie UTC
const full = (iso) => day(iso, { day: 'numeric', month: 'short', year: 'numeric' });
const isMonth = (p) => /^\d{4}-\d{2}$/.test(p);
const monthName = (p) => day(`${p}-01`, { month: 'long', year: 'numeric' });
/** Z czym porównujemy, w dopełniaczu. Miesiąc, który jeszcze trwa, ma obok siebie te same dni poprzedniego. */
const before = (r) => BEFORE[r.period] || (day(r.to, { month: 'numeric' }) === day(next(r.to), { month: 'numeric' }) ? 'tych samych dni poprzedniego miesiąca' : 'poprzedniego miesiąca');
const next = (iso) => { const d = new Date(`${iso}T12:00:00`); d.setDate(d.getDate() + 1); return d.toLocaleDateString('sv'); };

/** {el, options, reload()}: karta z wykresami i karta ustawień zbierania. Dane pobiera dopiero po pokazaniu kategorii i wtedy woła `onShow`. */
export function trendsSettings(signal, onUnauthorized, onShow) {
  let period = store.get('trends.period', '30'), top = 'plays', seq = 0, data = null;
  if (!PERIODS.some(([p]) => p === period) && !isMonth(period)) period = '30';
  const body = h('div', spinner('Wczytywanie…'));
  const status = h('p.sr-only', { role: 'status', testid: 'trends-status' });
  const exportButton = (kind, text) => {
    const b = h('button.btn.sm', { type: 'button', testid: `trends-csv-${kind}` }, icon('download'), text);
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await api.trendsCsv(kind, period); } catch (e) { if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się pobrać pliku'); } finally { b.disabled = false; }
    });
    return b;
  };
  const show = (p) => { period = p; store.set('trends.period', p); mark(); reload(true); };
  const spans = segmented('Okres', PERIODS, period, show, 'trends-period');
  const month = h('select.field', { testid: 'trends-month', 'aria-label': 'Wybierz miesiąc', on: { change: () => show(month.value || '30') } }, h('option', { value: '', text: 'Wybierz miesiąc' }));
  /** Okres jest wybrany w jednym miejscu: na przełączniku albo na liście miesięcy. */
  function mark() {
    PERIODS.forEach(([p], i) => spans.children[i].setAttribute('aria-pressed', String(p === period)));
    month.value = isMonth(period) ? period : '';
    month.classList.toggle('on', isMonth(period));
  }
  function fillMonths(list) {
    if (list.length !== month.length - 1 || month.options[1]?.value !== list[0]) month.replaceChildren(month.firstChild, ...list.map((m) => h('option', { value: m, text: monthName(m) })));
    month.hidden = !list.length;
    mark();
  }
  const el = h('section.stats-overview.trends', { testid: 'settings-trends' },
    h('div.trends-head', h('h2', { text: 'Ruch w sklepie' }), h('div.trends-pick', spans, month)),
    status, body, h('div.set-actions', exportButton('days', 'Dni (CSV)'), exportButton('tracks', 'Utwory (CSV)')));

  async function reload(say = false) {
    const my = ++seq;
    el.setAttribute('aria-busy', 'true');
    try {
      const r = await api.trends(period, signal);
      if (my !== seq || signal.aborted) return;
      fillMonths(r.months);
      if (isMonth(period) && !r.months.includes(period)) { show('30'); return; }   // tych danych już nie trzymamy
      data = r;
      draw();
      if (say) status.textContent = `Pokazuję okres: ${isMonth(period) ? monthName(period) : PERIODS.find(([p]) => p === period)[1]}`;
    } catch (e) {
      if (my !== seq || signal.aborted || e.name === 'AbortError') return;
      if (e.status === 401) { onUnauthorized(); return; }
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }), h('button.btn', { type: 'button', testid: 'trends-retry', text: 'Spróbuj ponownie', on: { click: () => reload() } }));
    } finally { if (my === seq) el.removeAttribute('aria-busy'); }
  }

  function draw() {
    const r = data, t = r.totals;
    const change = ({ value, previous }) => {
      if (value == null) return 'brak danych z tego okresu';
      if (previous == null) return 'bez porównania: za mało wcześniejszych danych';
      if (value === previous) return `tyle samo co w czasie ${before(r)}`;
      if (!previous) return `wcześniej 0 (${before(r)})`;
      const p = Math.round((value / previous - 1) * 100);
      return `${p > 0 ? '▲ +' : p < 0 ? '▼ −' : ''}${p ? fmtNum(Math.abs(p)) : 'mniej niż 1'}% wobec ${before(r)}`;
    };
    const tile = (key, label, extra) => {
      const box = kpi(label, num(t[key].value), change(t[key]));
      box.dataset.testid = `trends-kpi-${key}`;
      if (extra) box.append(h('div.kpi-sub', { text: extra }));
      return box;
    };
    const months = r.period === '12m';
    // Miesiąc, w którym zbieranie dopiero ruszyło, wyglądałby bez dopisku na słabszy, niż był.
    const span = (p) => Math.round((Date.parse(p.to) - Date.parse(p.from)) / 864e5) + 1;
    const partial = (p) => (months && p.days_with_data && p.days_with_data < span(p) ? `dane z ${p.days_with_data} z ${span(p)} dni` : null);
    const chart = (key, title, sub, unit, note) => {
      const items = r.series.map((p) => ({
        name: months ? day(p.from, { month: 'long', year: 'numeric' }) : day(p.from, { weekday: 'short', day: 'numeric', month: 'short' }),
        short: months ? day(p.from, { month: 'short', year: '2-digit' }) : day(p.from), count: p[key], note: [note?.(p), partial(p)].filter(Boolean).join(', ') }));
      return chartCard(title, sub, timeline(items, { label: title, unit }), { testid: `trends-chart-${key}`, table: table(items, months ? 'Miesiąc' : 'Dzień', title, note || months) });
    };
    const per = months ? 'według miesięcy' : 'dzień po dniu';
    body.replaceChildren(
      h('div.trends-notes', { testid: 'trends-notes' }, notes(r).map((text) => h('p.muted', { text }))),
      h('div.kpis', tile('plays', 'Odsłuchy', t.demos.value ? `w tym dema: ${num(t.demos.value)}` : null), tile('downloads', 'Pobrania'),
        tile('new_accounts', 'Nowe konta'), tile('active_accounts', 'Aktywne konta dziennie')),
      h('div.charts',
        chart('plays', 'Odsłuchy', `Całe utwory i dema, ${per}`, '', (p) => (p.demos ? `w tym dema: ${num(p.demos)}` : null)),
        chart('downloads', 'Pobrania', `Utwory pobrane pojedynczo i w paczkach, ${per}`),
        chart('new_accounts', 'Nowe konta', `Założone konta, ${per}`),
        chart('active_accounts', 'Aktywne konta', months ? 'Ile kont dziennie zaglądało do sklepu, średnio w miesiącu' : 'Ile kont zajrzało do sklepu, dzień po dniu')),
      ranking());
    el.classList.toggle('no-data', r.days_with_data === 0);
  }

  /** Najpopularniejsze w okresie; przełącznik zmienia obie listy naraz. */
  function ranking() {
    const host = h('div.charts');
    const show = () => {
      const unit = top === 'plays' ? 'odtw.' : 'pobr.', none = () => h('p.muted.tl-none', { text: top === 'plays' ? 'W tym okresie nikt niczego nie słuchał.' : 'W tym okresie nikt niczego nie pobrał.' });
      const songs = data.tracks[top].map((t) => ({ name: t.title ? `${t.title} – ${t.artist}` : 'Usunięty utwór', count: t[top], href: t.available ? `#/t/${t.id}` : null }));
      const artists = data.artists[top].map((a) => ({ name: a.name, count: a.count, href: a.available ? artistHref(a.name) : null }));
      host.replaceChildren(
        chartCard('Utwory', null, songs.length ? hbars(songs, { unit, share: false }) : none(), { testid: 'trends-top-tracks' }),
        chartCard('Wykonawcy', null, artists.length ? hbars(artists, { unit, share: false }) : none(), { testid: 'trends-top-artists' }));
    };
    show();
    return h('div', h('div.trends-head', h('h3', { text: 'Najpopularniejsze w tym okresie' }),
      segmented('Według', [['plays', 'Odsłuchy'], ['downloads', 'Pobrania']], top, (v) => { top = v; show(); }, 'trends-top')), host);
  }

  const seen = new IntersectionObserver((entries) => {
    if (!entries.some((e) => e.isIntersecting)) return;
    seen.disconnect();
    reload();
    onShow();
  });
  seen.observe(el);
  signal.addEventListener('abort', () => seen.disconnect(), { once: true });
  return { el, options: optionsCard(signal, onUnauthorized, reload), reload: () => { if (data) reload(); } };
}

/** Skąd biorą się puste miejsca: brak danych to nie zero. */
function notes(r) {
  const out = [];
  if (!r.enabled) out.push('Zbieranie jest wyłączone, więc nowe odsłuchy i pobrania nie trafiają na wykresy.');
  if (!r.since) return out;
  if (r.since > r.from) out.push(`Dane są zbierane od ${full(r.since)}, więc z wcześniejszych dni ich nie ma.`);
  const missing = r.days - r.days_with_data - (r.since > r.from ? Math.round((Date.parse(r.since) - Date.parse(r.from)) / 864e5) : 0);
  if (missing > 0) out.push(`Z ${missing === 1 ? 'jednego dnia' : `${nDays(missing)}`} nie ma danych, bo serwer nie działał albo zbieranie było wyłączone.`);
  if (r.cleared) out.push(`${fmtDate(r.cleared.at, true)} wyczyszczono ${[r.cleared.plays && 'odsłuchy', r.cleared.downloads && 'pobrania'].filter(Boolean).join(' i ')}, więc z wcześniejszych dni ich nie ma.`);
  return out;
}

function table(items, first, title, note) {
  const cell = (it) => h('td', { text: it.count == null ? 'brak danych' : num(it.count) });
  return h('details', h('summary', { text: 'Pokaż jako tabelę' }), h('div.trends-table', { tabindex: '0', role: 'region', 'aria-label': `${title}, tabela` }, h('table.data-table',
    h('thead', h('tr', [first, ...(note ? ['Szczegóły'] : []), 'Liczba'].map((c) => h('th', { scope: 'col', text: c })))),
    h('tbody', [...items].reverse().map((it) => h('tr', h('td', { text: it.name }), note ? h('td', { text: it.note || '' }) : null, cell(it)))))));
}

function optionsCard(signal, onUnauthorized, changed) {
  const body = h('div', spinner('Wczytywanie…'));
  const stop = (e) => { if (e.status === 401) onUnauthorized(); };
  function draw(s) {
    const on = h('input', { type: 'checkbox', checked: s.enabled, testid: 'trends-enabled' });
    const keep = h('select.field', { id: 'trends-keep', testid: 'trends-keep' }, KEEP.map(([v, text]) => h('option', { value: String(v), text })));
    keep.value = String(s.keep_months ?? '');
    const save = h('button.btn.primary', { type: 'submit', testid: 'trends-save' }, icon('check'), 'Zapisz');
    const form = h('form', { novalidate: true, testid: 'trends-form' },
      h('label.check-row', on, h('span', h('b', { text: 'Zbieraj statystyki w czasie' }), h('span.muted', { text: 'Tylko liczby z całego sklepu. Nie zapisuje się, kto czego słuchał. Wyłączenie nie usuwa zebranych danych.' }))),
      h('div.form-field', h('label.label', { for: 'trends-keep', text: 'Jak długo je trzymać' }), keep, h('p.hint', { text: 'Starsze dni usuwają się same. Do porównania z poprzednim rokiem potrzebne są co najmniej 2 lata.' })),
      h('div.actions-inline', save));
    const send = async () => {
      const next = await api.saveTrendsSettings({ enabled: on.checked, keep_months: keep.value ? Number(keep.value) : null });
      toast('Zapisano ustawienia statystyk', { type: 'ok' });
      if (signal.aborted) return;
      draw(next);
      changed();
      body.querySelector('[data-testid="trends-save"]').focus({ preventScroll: true });
    };
    bindForm(form, save, {
      send: async () => {
        const less = keep.value && (!s.keep_months || Number(keep.value) < s.keep_months);
        if (!less) { await send(); return; }
        const months = Number(keep.value), limit = new Date();
        limit.setMonth(limit.getMonth() - months, 1);
        confirmDialog({ title: 'Skrócić czas trzymania?', text: `Dane starsze niż ${limit.toLocaleDateString('pl-PL', { day: 'numeric', month: 'long', year: 'numeric' })} zostaną od razu usunięte. Nie da się tego cofnąć.`, label: 'Skróć i usuń', run: send });
      },
      onError: (e) => { stop(e); return null; },
    });
    body.replaceChildren(form);
  }
  api.trendsSettings(signal).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => {
    if (signal.aborted) return;
    stop(e);
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-trends-options' }, h('h2', { text: 'Zbieranie statystyk' }), h('p.muted', { text: 'Z tych danych powstają wykresy ruchu w sklepie.' }), body);
}
