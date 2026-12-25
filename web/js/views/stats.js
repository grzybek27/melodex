// Statystyki biblioteki: kafle KPI, top wykonawców, rozkłady bitrate/długości/lat, donut formatów, rankingi.
import { api } from '../api.js';
import { h, fmtNum, fmtLong, fmtSize, fmtTime, artistHref, plural } from '../util.js';
import { kpi, chartCard, hbars, columns, donut, dataTable } from '../charts.js';
import { trackCover } from '../components/cover.js';
import { productHref, categoryHref } from '../components/product.js';
import { emptyLibrary } from './common.js';

export async function statsView(root) {
  const st = await api.stats();
  if (!st.tracks) { root.append(emptyLibrary()); return; }

  const avgDur = st.total_duration / st.tracks;
  const brKnown = (st.bitrates || []).filter((b) => /^\d+$/.test(b.name));
  const brCount = brKnown.reduce((a, b) => a + b.count, 0);
  // Średnia z pola avg_bitrate (jeśli backend je poda) albo z kubełków liczbowych; przy przedziałach ("257–320") tylko udział jakości.
  const avgBr = Number.isFinite(st.avg_bitrate) ? Math.round(st.avg_bitrate)
    : brCount && brCount === (st.bitrates || []).reduce((a, b) => a + b.count, 0) ? Math.round(brKnown.reduce((a, b) => a + Number(b.name) * b.count, 0) / brCount) : null;
  const hiShare = pctOf(st.bitrates, (b) => (parseInt(b.name, 10) || 0) >= 256, st.tracks);

  root.append(h('div.page-head', h('div', h('a.back-link', { href: '#/settings/statystyki', text: '← Ustawienia' }), h('h1', { text: 'Statystyki' }), h('div.sub', { text: 'Przegląd biblioteki na podstawie metadanych plików.' }))));
  root.append(h('div.kpis', { testid: 'kpis' },
    kpi('Utwory', fmtNum(st.tracks), `${fmtNum(st.albums)} albumów · ${fmtNum(st.genres)} gatunków`),
    kpi('Wykonawcy', fmtNum(st.artists), `śr. ${(st.tracks / Math.max(1, st.artists)).toLocaleString('pl-PL', { maximumFractionDigits: 1 })} utworu na wykonawcę`),
    kpi('Łączny czas', fmtLong(st.total_duration), `śr. ${fmtTime(avgDur)} na utwór`),
    kpi('Rozmiar', fmtSize(st.total_size), `śr. ${fmtSize(st.total_size / st.tracks)} na plik`),
    st.bitrates?.length ? (avgBr
      ? kpi('Średni bitrate', `${fmtNum(avgBr)} kb/s`, `${hiShare} plików w jakości ≥ 256 kb/s`)
      : kpi('Wysoka jakość', hiShare, 'plików z bitrate ≥ 256 kb/s')) : null));

  const charts = h('div.charts');
  root.append(charts);

  if (st.top_artists?.length) {
    const items = st.top_artists.map((a) => ({ ...a, href: artistHref(a.name) }));
    charts.append(chartCard('Najwięcej utworów', 'Wykonawcy z największą liczbą utworów', hbars(items, { unit: 'utw.' }),
      { testid: 'chart-top-artists', table: dataTable(st.top_artists, ['Wykonawca', 'Utwory']) }));
  }
  if (st.formats?.length) {
    const items = st.formats.map((f) => ({ ...f, name: String(f.name).toUpperCase() }));
    // Przy jednym formacie wykres kołowy nic nie mówi — zwykłe zdanie.
    const body = items.length > 1 ? donut(items) : h('p.single-fact', h('b', { text: items[0].name }), ` — ${plural(items[0].count, 'plik', 'pliki', 'plików')}, wszystkie w tym formacie.`);
    charts.append(chartCard('Formaty plików', 'Udział formatów w bibliotece', body,
      { testid: 'chart-formats', table: dataTable(items, ['Format', 'Utwory']) }));
  }
  if (st.bitrates?.length) {
    const items = st.bitrates;
    charts.append(chartCard('Jakość (bitrate)', 'Liczba utworów według przepływności, kb/s', columns(items),
      { testid: 'chart-bitrates', table: dataTable(items, ['Bitrate', 'Utwory']) }));
  }
  if (st.durations?.length) {
    charts.append(chartCard('Długość utworów', 'Liczba utworów w przedziałach długości', columns(st.durations),
      { testid: 'chart-durations', table: dataTable(st.durations, ['Długość', 'Utwory']) }));
  }
  if (st.top_genres?.length) {
    charts.append(chartCard('Gatunki', 'Najczęstsze gatunki (z tagów)', hbars(st.top_genres.map((g) => ({ ...g, href: categoryHref(`genre:${g.name}`) }))),
      { testid: 'chart-genres', table: dataTable(st.top_genres, ['Gatunek', 'Utwory']) }));
  }
  if (st.years?.length > 1) {
    charts.append(chartCard('Rok wydania', 'Liczba utworów według roku (z tagów)', columns(st.years, { height: 160 }),
      { wide: true, testid: 'chart-years', table: dataTable(st.years, ['Rok', 'Utwory']) }));
  }

  const ranks = h('div.charts');
  if (st.most_played?.length) ranks.append(chartCard('Najczęściej odtwarzane', null, rankList(st.most_played, 'plays', 'odtw.'), { testid: 'rank-played' }));
  if (st.most_downloaded?.length) ranks.append(chartCard('Najczęściej pobierane', null, rankList(st.most_downloaded, 'downloads', 'pobr.'), { testid: 'rank-downloaded' }));
  if (ranks.children.length) root.append(ranks);
}

function pctOf(list, pred, total) {
  const n = (list || []).filter(pred).reduce((a, b) => a + b.count, 0);
  return `${Math.round((n / Math.max(1, total)) * 100)}%`;
}

function rankList(tracks, key, unit) {
  return h('ol.rank', tracks.map((t, i) => h('li.q-item', { dataset: { trackId: String(t.id) } },
    h('span.rank-n', { text: String(i + 1) }),
    trackCover(t, 64),
    h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', h('a', { href: artistHref(t), text: t.artist }))),
    h('span.rank-v', { text: `${fmtNum(t[key])} ${unit}` }))));
}
