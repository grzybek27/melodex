// Atrapa pulpitu: składa odpowiedź z pozostałych endpointów atrapy, więc liczby zgadzają się z kartami, do których prowadzi.
//   &todo=none → nic do zrobienia     &todo=all → wszystkie rodzaje spraw naraz
const MODE = new URLSearchParams(location.search).get('todo');
const WEEK = 7 * 86400e3;
const ALL = [['folders', 1], ['scan_errors', 5], ['scan', 1], ['update', 1], ['update_stems', 1], ['queue', 2], ['processing', 3], ['access', 2], ['ending', 3], ['sharing', 2], ['support', 3], ['requests', 2], ['reports', 3], ['visibility', 4], ['comments', 22], ['mail', 1]];

export async function dashboard(mockFetch) {
  const unavailable = [];
  const ask = async (name, path, pick) => {
    const r = await mockFetch(path);
    if (name === 'server' && r.status === 404) return undefined; // atrapa bez „Stanu serwera”
    if (r.ok) return pick(await r.json());
    unavailable.push(name);
    return null;
  };
  const [accounts, library, access, ending, sharing, support, requests, reports, comments, mail, update, queue, processing, server, first_steps] = await Promise.all([
    ask('accounts', '/api/users?sort=newest&limit=1000', (u) => ({ total: u.total, new: u.items.filter((x) => Date.now() - Date.parse(x.created_at) < WEEK).length, latest: u.items.slice(0, 3).map(({ name, created_at }) => ({ name, created_at })) })),
    ask('library', '/api/scan', ({ running, processed, total, last_scan }) => ({ tracks: total, scan: { running, processed, total, last_scan } })),
    ask('access', '/api/settings/joining', (j) => j.waiting),
    ask('ending', '/api/settings/ending?days=7', (e) => (e.reminder ? e.soon.total : 0)),
    ask('sharing', '/api/settings/sharing', (s) => s.items.length),
    ask('support', '/api/settings/support', (s) => s.waiting),
    ask('requests', '/api/requests?status=new&limit=1', (r) => r.total),
    ask('reports', '/api/settings/reports?limit=1', (r) => r.total),
    ask('comments', '/api/comments/reported?limit=1', (r) => r.total),
    ask('mail', '/api/settings/mail', (m) => m.enabled),
    ask('update', '/api/settings/update', (s) => ['melodex', 'stems'].map((k) => s[k].last?.state === 'error')),
    ask('queue', '/api/settings/stems/queue', (q) => {
      const of = (status) => q.items.filter((x) => x.status === status);
      return { state: 'online', paused: q.paused, waiting: of('queued').length, failed: of('error').length, now: of('processing').map(({ kind, title, artist, progress }) => ({ kind, title, artist, progress })) };
    }),
    ask('processing', '/api/settings/processing', ({ run, next }) => {
      const sum = (k) => Object.values(run.progress).reduce((n, x) => n + x[k], 0);
      return { run: run && { scanning: run.scanning, done: sum('done') + sum('failed'), left: sum('left'), seconds: run.seconds, finish: run.finish }, next, last_failed: 0, lyrics_failed: 0 };
    }),
    ask('server', '/api/settings/status', (s) => s),
    ask('first_steps', '/api/settings/first-steps', (s) => s),
  ]);
  const found = MODE === 'none' ? [] : MODE === 'all' ? ALL
    : [['update', update?.[0]], ['update_stems', update?.[1]], ['queue', queue?.failed], ['processing', processing?.last_failed], ['access', access], ['ending', ending], ['sharing', sharing], ['support', support], ['requests', requests], ['reports', reports], ['comments', comments], ['mail', mail === false && !first_steps?.on]];
  const todo = found.filter(([, n]) => n).map(([kind, n]) => ({ kind, count: Number(n) }));
  if (server && MODE !== 'none') {
    const same = { folder: 'folders', update: 'update', scan: 'scan' };
    todo.unshift(...server.problems.filter((p) => !todo.some((x) => x.kind === same[p.id])).map(({ id, title, hint }) => ({ kind: 'server', count: 1, id, title, hint })));
  }
  return { todo, unavailable, accounts, library, processing, queue, first_steps, ...(server === undefined ? {} : { server: server && { ok: server.ok, problems: server.problems.length } }) };
}
