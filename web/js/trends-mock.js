// Atrapa statystyk w czasie: liczby wyliczone z numeru dnia, zbierane od 100 dni, z trzydniową przerwą. Ustawienia trwają w obrębie karty.
const KEY = 'melodex-mock-trends', SINCE = 99, GAP = [70, 72];
const DAY = 864e5;
const iso = (d) => d.toLocaleDateString('sv');
const ago = (n) => { const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - n); return d; };
let conf = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { enabled: true, keep_months: 24 };

const noise = (n) => { const x = Math.sin(n * 12.9898) * 43758.5453; return x - Math.floor(x); };
function value(n, cleared) {
  if (n > SINCE || (n >= GAP[0] && n <= GAP[1])) return null;
  const weekend = [0, 6].includes(ago(n).getDay()) ? 1.6 : 1, plays = Math.round((150 - n) * 0.6 * weekend * (0.7 + noise(n) * 0.6));
  const gone = (k) => cleared && n > 0 && cleared.items.some((x) => x[k]);
  return { plays: gone('plays') ? null : plays, demos: gone('plays') ? null : Math.round(plays * 0.6), downloads: gone('downloads') ? null : Math.round(plays * 0.2 * noise(n + 500)),
    new_accounts: noise(n + 900) > 0.7 ? 1 + Math.round(noise(n + 77) * 2) : 0, active_accounts: Math.round(4 + noise(n + 300) * 14) };
}
const KINDS = ['plays', 'demos', 'downloads', 'new_accounts', 'active_accounts'];
function sum(list, kind) {
  const known = list.map((v) => v?.[kind]).filter((v) => v != null), total = known.reduce((a, b) => a + b, 0);
  return { n: known.length, value: !known.length ? null : kind === 'active_accounts' ? Math.round((total / known.length) * 10) / 10 : total };
}

export function trendsFetch({ path, method, body, params, json, err, tracks, cleared }) {
  if (path.endsWith('/settings')) {
    if (method === 'PUT') { conf = { ...conf, ...body }; sessionStorage.setItem(KEY, JSON.stringify(conf)); }
    return json(conf);
  }
  const period = params.get('period') || '30', now = ago(0);
  const month = /^\d{4}-\d{2}$/.test(period) ? period.split('-').map(Number) : null;
  if (!month && !['7', '30', '90', '12m'].includes(period)) return err(422, 'Nieprawidłowy okres');
  if (month && period > iso(now).slice(0, 7)) return err(422, 'Ten miesiąc jeszcze się nie zaczął');
  const start = month ? new Date(month[0], month[1] - 1, 1, 12) : period === '12m' ? new Date(now.getFullYear(), now.getMonth() - 11, 1, 12) : ago(Number(period) - 1);
  const last = month ? new Date(Math.min(now, new Date(month[0], month[1], 0, 12))) : now, skip = Math.round((now - last) / DAY);
  const len = Math.round((last - start) / DAY) + 1;
  const days = Array.from({ length: len }, (_, i) => ({ day: iso(ago(skip + len - 1 - i)), v: value(skip + len - 1 - i, cleared) }));
  const months = [...new Set(Array.from({ length: SINCE + 1 }, (_, n) => iso(ago(n)).slice(0, 7)))];
  if (path.endsWith('/csv')) {
    const rows = params.get('kind') === 'days' ? [['Dzień', 'Odsłuchy', 'W tym dema', 'Pobrania', 'Nowe konta', 'Aktywne konta'], ...days.map((d) => [d.day, ...KINDS.map((k) => d.v?.[k] ?? '')])]
      : [['Wykonawca', 'Tytuł', 'Odsłuchy', 'W tym dema', 'Pobrania'], ...tracks.filter((t) => t.plays).map((t) => [t.artist, t.title, t.plays, 0, t.downloads])];
    return new Response(`\ufeff${rows.map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(';')).join('\r\n')}`, { headers: { 'Content-Type': 'text/csv; charset=utf-8' } });
  }
  const before = Array.from({ length: len }, (_, i) => value(skip + (period === '12m' ? 365 : len) + i, cleared));
  const groups = period === '12m' ? Object.values(days.reduce((m, d) => { (m[d.day.slice(0, 7)] ||= []).push(d); return m; }, {})) : days.map((d) => [d]);
  const rank = (key) => tracks.filter((t) => t[key]).sort((a, b) => b[key] - a[key]).slice(0, 10)
    .map((t) => ({ id: t.id, available: true, title: t.title, artist: t.artist, plays: t.plays, demos: Math.floor(t.plays / 2), downloads: t.downloads }));
  const artists = (key) => { const m = new Map(); for (const t of tracks) m.set(t.artist, (m.get(t.artist) || 0) + t[key]); return [...m].filter(([, n]) => n).sort((a, b) => b[1] - a[1]).slice(0, 10).map(([name, count]) => ({ name, count, available: true })); };
  return json({
    period, months, from: days[0].day, to: iso(last), since: iso(ago(SINCE)), enabled: conf.enabled, days: len, days_with_data: days.filter((d) => d.v).length,
    cleared: cleared ? { at: cleared.at, day: iso(now), plays: cleared.items.some((x) => x.plays), downloads: cleared.items.some((x) => x.downloads) } : null,
    series: groups.map((g) => ({ from: g[0].day, to: g.at(-1).day, days_with_data: g.filter((d) => d.v).length, ...Object.fromEntries(KINDS.map((k) => [k, sum(g.map((d) => d.v), k).value])) })),
    totals: Object.fromEntries(KINDS.map((k) => { const a = sum(days.map((d) => d.v), k), b = sum(before, k); return [k, { value: a.value, previous: a.n >= len * 0.9 && b.n >= len * 0.9 ? b.value : null }]; })),
    tracks: { plays: rank('plays'), downloads: rank('downloads') }, artists: { plays: artists('plays'), downloads: artists('downloads') },
  });
}
