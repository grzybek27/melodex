// Atrapa pomocników (docs/KONTA.md, „Pomocnik”): ustawienia, działy i liczby spraw, które czekają.
export const AREAS = ['support', 'requests', 'access', 'comments'];
export const helpersOf = (db) => (db.helpers ||= { on: true, support: true, requests: true, access: true, comments: true, emails: false });
export const isHelper = (u) => !!u && !!u.helper && u.role === 'user';
export const areasOf = (db, u) => (isHelper(u) && helpersOf(db).on ? AREAS.filter((a) => helpersOf(db)[a]) : []);
/** Administrator albo pomocnik z tym działem. */
export const staff = (db, u, area) => u?.role === 'admin' || areasOf(db, u).includes(area);
export const emailFor = (db, u, email) => (isHelper(u) && !helpersOf(db).emails ? null : email);

/** Wpis do dziennika „Dziennik zmian”. */
export const logStaff = (db, u, action, target, detail = null) => { (db.log ||= []).unshift({ id: db.nextId++, at: new Date().toISOString(), actor: u.name, action, target, detail }); };

export function deskOf(db, u, full) {
  const areas = areasOf(db, u);
  if (!areas.length) return null;
  const user = (id) => db.users.find((x) => x.id === +id && !x.blocked);
  const count = {
    support: () => (db.support?.on === false ? [] : db.support?.threads || []).filter((t) => t.waiting && !t.closed && user(t.user)).length,
    requests: () => (db.panel.requests?.items || []).filter((r) => r.status === 'new' && Object.keys(r.votes).some(user)).length,
    access: () => (db.joining?.asks || []).filter((r) => r.status === 'open' && r.user !== u.id && user(r.user) && !full(user(r.user))).length,
    comments: () => db.panel.comments.filter((c) => c.reports.length && user(c.user)).length,
  };
  return { areas, waiting: Object.fromEntries(areas.map((a) => [a, count[a]()])) };
}

export function helpersFetch({ method, body, db, done, json }) {
  if (method === 'PUT') Object.assign(helpersOf(db), body);
  return done(json(helpersOf(db)));
}
