// Atrapa układu strony głównej i ogłoszenia. Stan trwa w obrębie karty.
import { isAdmin, signedIn, canDownload, myGroup } from './accounts-mock.js';
import { layoutFor, prefsHintOn } from './prefs-mock.js';
import { shopPacks } from './packs-mock.js';
import { TRACK_SECTIONS } from './track-page.js';

const KEY = 'melodex-mock-home';
const ON = { featured: true, picked: false, packs: true, new: true, popular: false, recent: true, foryou: true, mygenres: false, followed: false, label: true, collection: true, genre: true, decade: true };
let saved = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { sections: Object.entries(ON).map(([id, on]) => ({ id, on })), list_id: null, title: 'Wybrane przez nas', notice: null, items: [], href: null };
const set = (next) => { saved = { ...saved, ...next }; sessionStorage.setItem(KEY, JSON.stringify(saved)); };
const today = () => new Date().toLocaleDateString('sv'); // RRRR-MM-DD
export const shopLayout = () => saved;
const trackDefault = () => Object.keys(TRACK_SECTIONS).map((id) => ({ id, on: true }));
const trackLayout = () => JSON.parse(sessionStorage.getItem(`${KEY}-track`) || 'null') || trackDefault();
/** Widoczne sekcje strony utworu, po kolei. */
export const trackSections = () => trackLayout().filter((s) => s.on).map((s) => s.id);
const active = (n) => !!n && (!n.until || today() <= n.until);

/** `ask(ścieżka)`: odczyt z atrapy jako obecny użytkownik. */
export async function homeFetch({ path, method, body, json, err, ask, tracks }) {
  if (path === '/api/home') {
    const n = saved.notice, packs = shopPacks(tracks()), on = layoutFor(saved.sections).filter((s) => s.on && (s.id !== 'packs' || packs.length)).map((s) => s.id);
    const fits = active(n) && { all: true, guests: !signedIn(), users: signedIn(), limited: signedIn() && !canDownload(), group: !!n.group_id && n.group_id === myGroup() }[n.audience];
    return json({ sections: on, picked: on.includes('picked') && saved.items.length ? { title: saved.title, href: saved.href, items: saved.items } : null, packs: on.includes('packs') ? packs.slice(0, 12) : null,
      notice: fits ? { id: [n.kind, n.text, n.link, n.label].join('|'), text: n.text, kind: n.kind, link: n.link, label: n.label } : null, hint: prefsHintOn() });
  }
  if (!isAdmin()) return err(signedIn() ? 403 : 401, 'Tylko administrator');
  if (path === '/api/settings/track-page') {
    if (method === 'PUT') {
      if (String(body.sections.map((s) => s.id).sort()) !== String(Object.keys(TRACK_SECTIONS).sort())) return err(422, 'Lista sekcji jest niepełna. Odśwież stronę i spróbuj ponownie');
      sessionStorage.setItem(`${KEY}-track`, JSON.stringify(body.sections));
    }
    return json({ sections: trackLayout(), default: trackDefault() });
  }
  if (path === '/api/settings/home' && method === 'PUT') {
    if (body.sections.find((s) => s.id === 'picked').on && !body.list_id) return err(422, 'Wybierz listę, z której mają być utwory');
    const list = body.list_id ? await ask(`/api/lists/${body.list_id}`) : null;
    set({ ...body, title: body.title || 'Wybrane przez nas', items: (list?.items || []).map((x) => x.track).filter(Boolean).slice(0, 12), href: list?.visibility === 'public' ? '#/shared/mock-public' : null });
  }
  if (path === '/api/settings/notice') {
    if (method === 'DELETE') set({ notice: null });
    else {
      if (body.link && !/^(#\/|https?:\/\/[^\s/?#]+)\S*$/i.test(body.link)) return err(422, 'Adres musi zaczynać się od https:// albo od #/ (strona w sklepie)');
      if (body.until && body.until < today()) return err(422, 'Ta data już minęła');
      if (body.audience === 'group' && !body.group_id) return err(422, 'Wybierz grupę, która ma zobaczyć ogłoszenie');
      set({ notice: body });
    }
  }
  const { items: _i, href: _h, ...out } = saved;
  const lists = (await ask('/api/lists')).items.filter((l) => l.role === 'owner').map((l) => ({ id: l.id, name: l.name, count: l.track_count }));
  return json({ ...out, lists, notice_active: active(saved.notice) });
}
