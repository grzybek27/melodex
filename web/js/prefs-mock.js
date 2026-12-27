// Atrapa personalizacji (docs/KONTA.md). Stan trwa w obrębie karty.
import { isAdmin, userId } from './accounts-mock.js';
import { shopLayout } from './home-mock.js';
import { packsAvailable } from './packs-mock.js';

const KEY = 'melodex-mock-prefs';
const db = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { on: { on: true, layout: true, genres: true, followed: true, tiles: true, start: true, hint: true }, users: {} };
const store = () => sessionStorage.setItem(KEY, JSON.stringify(db));
const EMPTY = { sections: null, genres: [], tiles: 'normal', start: 'home' };
const mine = () => ({ ...EMPTY, ...db.users[userId()] });

export const PREFS_PATHS = /^\/api\/(me\/prefs(\/hint)?|me\/genres\/new|settings\/personal)$/;
export function prefsOptions() {
  const s = db.on, out = Object.fromEntries(['layout', 'genres', 'followed', 'tiles', 'start'].map((k) => [k, s.on && s[k]]));
  return { ...out, followed: out.followed && out.layout };
}
export const chosenGenres = () => (prefsOptions().genres ? mine().genres : []);
export const prefsLook = () => { const may = prefsOptions(), p = mine(); return { tiles: may.tiles ? p.tiles : 'normal', start: may.start ? p.start : 'home' }; };
export const prefsHintOn = () => !!userId() && db.on.hint && Object.values(prefsOptions()).some(Boolean) && !db.users[userId()];

export function layoutFor(shop) {
  if (!userId()) return shop;
  const may = prefsOptions(), p = mine();
  let out = shop.filter((s) => s.on && (s.id !== 'mygenres' || may.genres) && (s.id !== 'packs' || packsAvailable()));
  for (const [id, on] of [['followed', false], ['mygenres', p.genres.length > 0]]) {
    if (!may[id === 'mygenres' ? 'genres' : 'followed'] || out.some((s) => s.id === id)) continue;
    const at = out.findIndex((s) => s.id === 'foryou');
    out.splice(at < 0 ? out.length : at + 1, 0, { id, on });
  }
  if (may.layout && p.sections) {
    const saved = p.sections.filter((s) => out.some((x) => x.id === s.id));
    out = [...saved, ...out.filter((s) => !saved.some((x) => x.id === s.id))];
  }
  return out;
}

export function prefsFetch({ path, method, body, url, json, err, empty, allTracks }) {
  if (!userId()) return err(401, 'Zaloguj się');
  if (path === '/api/settings/personal') {
    if (!isAdmin()) return err(403, 'Tylko administrator');
    if (method === 'PUT') { Object.assign(db.on, body); store(); }
    return json(db.on);
  }
  if (path === '/api/me/genres/new') {
    const by = chosenGenres().map((g) => allTracks().filter((t) => t.genre === g).sort((a, b) => b.added_at.localeCompare(a.added_at)));
    const items = Array.from({ length: 12 }, (_, i) => by.map((l) => l[i])).flat().filter(Boolean);
    return json({ items: items.slice(0, +url.searchParams.get('limit') || 12) });
  }
  const may = prefsOptions();
  if (path.endsWith('/hint')) { db.users[userId()] ||= { ...EMPTY }; store(); return empty(); }
  if (method === 'DELETE') db.users[userId()] = { ...EMPTY };
  if (method === 'PUT') {
    if (Object.keys(body).some((k) => !may[k === 'sections' ? 'layout' : k])) return err(409, 'Administrator wyłączył tę możliwość. Odśwież stronę');
    db.users[userId()] = { ...mine(), ...body };
  }
  store();
  const p = mine(), shop = shopLayout();
  return json({ options: may, sections: layoutFor(shop.sections), custom: !!p.sections, picked_title: shop.title, genres: p.genres, tiles: p.tiles, start: p.start });
}
