// Zakładka „Historia”: własne statystyki, odsłuchane i pobrane utwory, wyłączenie zapisu i czyszczenie.
import { accounts } from '../accounts-api.js';
import { h, fmtNum, fmtLong, fmtAgo, artistHref, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState, spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { trackRows } from '../components/track-rows.js';
import { trackCover } from '../components/cover.js';
import { productHref } from '../components/product.js';
import { confirmDialog } from '../components/lists.js';
import { actionFailed } from '../components/track-actions.js';
import { kpi, chartCard, hbars, columns, dataTable } from '../charts.js';

const PAGE = 50;
const PERIODS = [[30, '30 dni'], [365, 'Rok'], [0, 'Od początku']];
const KINDS = [['play', 'Odsłuchane'], ['download', 'Pobrane']];

/** Przełącznik kilku wykluczających się opcji. */
export function segmented(label, options, value, onChange, testid) {
  const buttons = options.map(([v, text]) => h('button', { type: 'button', testid: `${testid}-${v}`, 'aria-pressed': String(v === value), text }));
  buttons.forEach((b, i) => b.addEventListener('click', () => {
    if (b.getAttribute('aria-pressed') === 'true') return;
    buttons.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    onChange(options[i][0]);
  }));
  return h('div.segmented', { role: 'group', 'aria-label': label }, buttons);
}

export async function history(body, signal) {
  const first = await accounts.history({ kind: 'play', limit: PAGE }, signal);
  const stats = statsBlock(signal);
  const list = listBlock(first, signal, () => stats.reload());
  const enabled = h('input', { type: 'checkbox', id: 'history-enabled', testid: 'history-enabled', checked: first.enabled });
  enabled.addEventListener('change', async () => {
    enabled.disabled = true;
    try {
      enabled.checked = (await accounts.setHistoryEnabled(enabled.checked)).enabled;
      toast(enabled.checked ? 'Historia jest zapisywana' : 'Historia nie jest już zapisywana', { type: 'ok' });
    } catch (e) { enabled.checked = !enabled.checked; actionFailed(e, 'Nie udało się zapisać'); } finally { enabled.disabled = false; }
  });
  const clear = h('button.btn', { type: 'button', testid: 'history-clear' }, icon('trash'), 'Wyczyść historię');
  clear.addEventListener('click', () => confirmDialog({
    title: 'Wyczyścić historię?', text: 'Znikną wszystkie odsłuchy, pobrania i Twoje statystyki. Nie da się tego cofnąć.', label: 'Wyczyść',
    run: async () => { await accounts.clearHistory(); toast('Historia wyczyszczona', { type: 'ok' }); await Promise.all([list.reload(), stats.reload()]); },
  }));
  body.append(stats.el, list.el, h('section.card-panel.history-settings', h('h2', { text: 'Zapisywanie historii' }),
    h('label.check-row', enabled, h('span', h('b', { text: 'Zapisuj, czego słucham i co pobieram' }), h('span.muted', { text: 'Historię widzisz tylko Ty. Bez niej polecane utwory są mniej trafne.' }))), clear));
  return () => list.destroy();
}

function statsBlock(signal) {
  const box = h('div', { testid: 'my-stats', 'aria-live': 'polite' }, spinner('Liczę statystyki…'));
  let days = 30, seq = 0;
  async function reload() {
    const my = ++seq;
    try {
      const s = await accounts.myStats(days, signal);
      if (my === seq) draw(s);
    } catch (e) { if (my === seq && e.name !== 'AbortError') box.replaceChildren(h('p.field-error', { role: 'alert', text: `Nie udało się policzyć statystyk: ${e.message}` })); }
  }
  function draw(s) {
    if (!s.plays && !s.downloads) {
      box.replaceChildren(h('p.muted', { testid: 'stats-empty', text: 'W tym okresie nic jeszcze nie ma. Statystyki pojawią się po pierwszych odsłuchach.' }));
      return;
    }
    // Dzień „2026-12-26” czytany jako data lokalna, nie UTC.
    const name = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('pl-PL', days === 30 ? { day: 'numeric', month: 'short' } : { month: 'short', year: '2-digit' });
    const perDay = s.days.map((d) => ({ name: name(d.date), count: d.plays }));
    const artists = s.artists.map((a) => ({ name: a.name, count: a.plays, href: artistHref(a.name) }));
    box.replaceChildren(
      h('div.kpis', kpi('Odsłuchy', fmtNum(s.plays)), kpi('Czas słuchania', fmtLong(s.seconds)), kpi('Pobrania', fmtNum(s.downloads))),
      h('div.charts',
        s.plays ? chartCard(days === 30 ? 'Odsłuchy dzień po dniu' : 'Odsłuchy w kolejnych miesiącach', 'Liczba odsłuchanych utworów', columns(perDay, { unit: 'odsł.', height: 160 }), { wide: true, testid: 'chart-my-days', table: dataTable(perDay, [days === 30 ? 'Dzień' : 'Miesiąc', 'Odsłuchy']) }) : null,
        artists.length ? chartCard('Najczęściej słuchani', null, hbars(artists, { unit: 'odsł.' }), { testid: 'chart-my-artists', table: dataTable(artists, ['Wykonawca', 'Odsłuchy']) }) : null,
        s.tracks.length ? chartCard('Ulubione utwory z odsłuchów', null, h('ol.rank', s.tracks.map(({ track: t, plays }, i) => h('li.q-item', h('span.rank-n', { text: String(i + 1) }), trackCover(t, 64),
          h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', h('a', { href: artistHref(t), text: t.artist }))),
          h('span.rank-v', { text: plural(plays, 'raz', 'razy', 'razy') })))), { testid: 'rank-my-tracks' }) : null));
  }
  reload();
  return { reload, el: h('section.section', h('div.section-head', h('h2', { text: 'Twoje statystyki' }), segmented('Okres', PERIODS, days, (d) => { days = d; reload(); }, 'period')), box) };
}

function listBlock(first, signal, onChange) {
  let kind = 'play', total = first.total, seq = 0;
  const empty = h('div');
  const more = h('button.btn', { type: 'button', testid: 'history-more', text: 'Pokaż więcej' });
  const rows = trackRows(first.items, {
    autoNext: false, removeLabel: 'Usuń z historii', note: (i) => fmtAgo(i.at),
    onRemove: async (item) => {
      try { await accounts.deleteHistoryItem(item.id); } catch (e) { actionFailed(e, 'Nie udało się usunąć'); return false; }
      total--;
      rows.draw(rows.items.filter((i) => i.id !== item.id));
      sync();
      onChange();
      return true;
    },
  });
  const sync = () => {
    more.hidden = rows.items.length >= total;
    empty.replaceChildren(rows.items.length ? '' : emptyState('clock', kind === 'play' ? 'Nic tu jeszcze nie ma' : 'Nic jeszcze nie pobrano', kind === 'play' ? 'Utwory pojawią się po odsłuchaniu.' : 'Pobrane utwory pojawią się tutaj.'));
  };
  async function load(append = false) {
    const my = ++seq;
    more.disabled = true;
    try {
      const r = await accounts.history({ kind, limit: PAGE, offset: append ? rows.items.length : 0 }, signal);
      if (my !== seq) return;
      total = r.total;
      rows.draw(append ? [...rows.items, ...r.items.filter((i) => !rows.items.some((x) => x.id === i.id))] : r.items);
      sync();
    } catch (e) { if (my === seq && e.name !== 'AbortError') actionFailed(e, 'Nie udało się wczytać historii'); } finally { more.disabled = false; }
  }
  more.addEventListener('click', () => load(true));
  sync();
  return {
    reload: () => load(), destroy: () => rows.destroy(),
    el: h('section.section', { testid: 'history' }, h('div.section-head', h('h2', { text: 'Historia' }), segmented('Rodzaj', KINDS, kind, (k) => { kind = k; load(); }, 'history')), rows.el, empty, h('div.actions', more)),
  };
}
