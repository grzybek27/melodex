// Atrapa innych wersji dema (docs/API.md, „Inne wersje dema”). Utwór 2 zawsze kończy się błędem; tonacja trwa ok. 1,5 s, instrumental ok. 4 s.
const KEY = 'melodex-mock-demo-versions';
const cfg = { keys: 'all', instrumental: 'all', vocals: false, daily_keys: 100, daily_instrumental: 10, ...JSON.parse(sessionStorage.getItem(KEY) || 'null') };
const jobs = new Map(); // „id|półtony|wersja” -> czas zlecenia
const used = { keys: new Set(), instrumental: new Set() };
export const stemsState = { enabled: true, online: true };

/** Uprawnienia do listy funkcji w /api/auth/me. */
export function versionRights(full, on) {
  const ok = (level) => level !== 'off' && (full || level === 'all');
  return [on.demo && on.pitch && ok(cfg.keys) && 'demo-keys', ...(on.demo && stemsState.enabled && ok(cfg.instrumental) ? ['demo-instrumental', cfg.vocals && 'demo-vocals'] : [])].filter(Boolean);
}

function status(id, n, variant) {
  const start = jobs.get(`${id}|${n}|${variant}`);
  if (!start) return null;
  const p = (Date.now() - start) / (variant ? 4000 : 1500);
  return id === 2 && p > 0.5 ? 'error' : p >= 1 ? 'ready' : p < 0.3 ? 'queued' : 'processing';
}

/** Response albo null, gdy to inna ścieżka. `who`: {admin, full, signedIn}; `on`: włączone funkcje. */
export function versionsFetch(u, path, method, body, { json, err, track, who, on }) {
  if (path === '/api/settings/demo/variants') {
    if (!who.admin) return err(401, 'Wymagane zalogowanie administratora.');
    if (method === 'PUT') { Object.assign(cfg, body); sessionStorage.setItem(KEY, JSON.stringify(cfg)); }
    return json({ ...cfg, max_daily: 1000, features: { demo: on.demo, pitch: on.pitch, stems: stemsState.enabled }, stems_online: stemsState.online });
  }
  const m = /^\/api\/tracks\/(\d+)\/demo(?:\/(info|variants))?$/.exec(path);
  const variant = u.searchParams.get('variant') || '';
  if (!m || !(m[2] === 'variants' || (!m[2] && method === 'POST') || (m[2] === 'info' && variant))) return null;
  const t = track(Number(m[1]));
  if (!t) return err(404, 'Nie znaleziono utworu');
  if (!who.signedIn) return err(401, 'Zaloguj się');
  const can = versionRights(who.full, on), keys = can.includes('demo-keys'), variants = ['instrumental', 'vocals'].filter((v) => can.includes(`demo-${v}`));
  if (m[2] === 'info') return json({ status: status(t.id, Number(u.searchParams.get('semitones')), variant) || 'none', start: Math.round(t.duration * 0.35), duration: 30, source: 'audio', confidence: 0.7 });
  const left = (kind, free) => (free || cfg[`daily_${kind}`] == null ? null : Math.max(0, cfg[`daily_${kind}`] - used[kind].size));
  if (m[2] === 'variants') {
    const items = [...jobs.keys()].map((k) => k.split('|')).filter(([id, n, v]) => Number(id) === t.id && (!v || variants.includes(v)) && (keys || n === '0'))
      .map(([, n, v]) => { const s = status(t.id, Number(n), v); return { semitones: Number(n), variant: v, status: s, error: s === 'error' && v ? 'Nie udało się przygotować tej wersji' : null }; });
    return json({ keys, variants, available: variants.length > 0 && stemsState.online, left: { keys: left('keys', who.full), instrumental: left('instrumental', who.admin) }, items });
  }
  const { semitones: n = 0, variant: v = '' } = body || {};
  if (!n && !v) return err(422, 'Wybierz inną tonację albo wersję');
  if ((n && !keys) || (v && !variants.includes(v))) return err(403, 'Ta wersja dema jest niedostępna dla Twojego konta');
  const now = status(t.id, n, v);
  if (!now || now === 'error') {
    const kind = v ? 'instrumental' : 'keys', entry = v ? String(t.id) : `${t.id}|${n}`;
    if (v && !stemsState.online) return err(503, 'Ta wersja jest chwilowo niedostępna. Spróbuj później.');
    if (!used[kind].has(entry) && left(kind, who.admin || (!v && who.full)) === 0) return err(429, `Dzienny limit nowych ${v ? 'instrumentali' : 'tonacji'} jest wykorzystany. Gotowe wersje nadal działają.`);
    used[kind].add(entry);
    jobs.set(`${t.id}|${n}|${v}`, Date.now());
  }
  return json({ status: status(t.id, n, v) }, now === 'ready' ? 200 : 202);
}
