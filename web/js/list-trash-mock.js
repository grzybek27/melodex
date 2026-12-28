// Atrapa kosza na usunięte listy (docs/KONTA.md). Stan jest w `db` z accounts-mock.js.
import { liveOptions } from './live-mock.js';

export const TRASH_PATHS = /^\/api\/(me\/deleted-lists(\/|$)|settings\/list-trash$)/;
const DAY = 86400e3, KEEP_DAYS = 30, MAX_LISTS = 200;

export const trashOn = (db) => db.listTrash !== false;

/** Usunięcie listy. Gdy strona obiecała powrót, a kosz jest już wyłączony, nic nie znika. */
export function deleteToTrash(l, { url, db, done, json, err, now, summary }) {
  const on = trashOn(db), its = (c) => c.target === `list:${l.id}`;
  if (!on && url.searchParams.get('promised') === 'true') return err(409, 'Administrator wyłączył kosz, więc tej listy nie dałoby się przywrócić. Nic nie usunięto. Zamknij to okno i zdecyduj jeszcze raz.');
  const kept = { id: db.nextId++, owner: l.owner, track_count: summary(l).track_count, deleted_at: now(), list: l, comments: db.panel.comments.filter(its) };
  db.lists = db.lists.filter((x) => x !== l);
  db.panel.comments = db.panel.comments.filter((c) => !its(c));
  if (on) (db.trash ||= []).unshift(kept);
  return done(json({ trash_id: on ? kept.id : null }));
}

export function trashFetch({ path, method, body, u, db, done, json, err, empty, summary }) {
  if (path === '/api/settings/list-trash') {
    if (u.role !== 'admin') return err(403, 'Tylko administrator');
    if (method === 'PUT') db.listTrash = body.on;
    return done(json({ on: trashOn(db) }));
  }
  const left = (x) => Math.ceil((Date.parse(x.deleted_at) + KEEP_DAYS * DAY - Date.now()) / DAY);
  db.trash = (db.trash || []).filter((x) => left(x) > 0);
  const mine = db.trash.filter((x) => x.owner === u.id), m = /^\/api\/me\/deleted-lists(?:\/(\d+)(?:\/restore)?)?$/.exec(path);
  if (!m) return err(404, 'Nie znaleziono');
  const drop = (gone) => { db.trash = db.trash.filter((x) => !gone.includes(x)); };
  if (!m[1] && method === 'GET') return done(json({ on: trashOn(db), days: KEEP_DAYS, nearly_full: mine.length >= 0.8 * MAX_LISTS, items: mine.map((x) => ({ id: x.id, name: x.list.name, track_count: x.track_count, deleted_at: x.deleted_at, days_left: left(x), shared: !!x.list.members?.length, live: !!x.list.rule })) }));
  const one = mine.find((x) => x.id === +m[1]);
  if (method === 'DELETE') { drop(m[1] ? [one] : mine); return done(empty()); }
  if (!one) return err(404, 'Tej listy nie ma już w koszu');
  const own = db.lists.filter((x) => x.owner === u.id), { limit } = liveOptions(db), l = one.list;
  if (own.length >= MAX_LISTS) return err(422, `Masz już ${MAX_LISTS} list, czyli tyle, ile można. Usuń jedną z nich i spróbuj ponownie. Ta poczeka w koszu.`);
  if (l.rule && own.filter((x) => x.rule).length >= limit) return err(422, `Limit list, które same się uzupełniają, to ${limit} na konto. Usuń jedną z nich albo zamień ją na zwykłą listę i spróbuj ponownie. Ta poczeka w koszu.`);
  const members = db.users.filter((x) => l.members?.includes(x.id)), full = members.filter((x) => db.lists.filter((y) => y.members?.includes(x.id)).length >= MAX_LISTS);
  if (full.length && !body?.without_full) {
    const names = full.map((x) => x.name).join(', '), most = `${MAX_LISTS} list, czyli tyle, ile można`;
    return err(409, full.length === 1 ? `${names} współtworzy już ${most}. Przywróć listę bez tej osoby albo poproś ją, żeby opuściła jedną z innych list.`
      : `Te osoby współtworzą już po ${most}: ${names}. Przywróć listę bez nich albo poproś je, żeby opuściły jedną z innych list.`);
  }
  l.members = members.filter((x) => !full.includes(x)).map((x) => x.id);
  db.lists.push(l);
  db.panel.comments.push(...one.comments);
  drop([one]);
  return done(json(summary(l)));
}
