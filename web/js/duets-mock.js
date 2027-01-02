// Atrapa podziału na głosy (docs/API.md, /api/me/duets). Woła ją accounts-mock.js.
export const duetOf = (db, u, trackId) => { const duet = u && db.duets?.[`${u.id}/${trackId}`]; return duet ? { duet } : {}; };

export function duetsFetch({ path, method, body, u, db, done, json, err, empty, can }) {
  const m = /^\/api\/me\/duets\/(\d+)$/.exec(path);
  if (!m) return null;
  if (!u) return err(401, 'Zaloguj się');
  const key = `${u.id}/${m[1]}`, all = (db.duets ||= {});
  if (method === 'DELETE') { delete all[key]; return done(empty()); }
  if (!can) return err(403, 'Pełne utwory i pobieranie wymagają zgody administratora');
  if (body.parts.some(Boolean)) all[key] = { names: body.names.map((n) => n.trim()), parts: body.parts }; else delete all[key];
  return done(json({ duet: all[key] || null }));
}
