// Atrapa podglądu linku (docs/API.md, /api/settings/link-preview). Samej strony /u/… tu nie ma, bo oddaje ją serwer. Woła ją mock.js.
//   &site=http://192.168.1.50:8080 → serwer zna tylko ten adres i nie działa on z internetu
import { mockState } from './accounts-mock.js';

const SITE = new URLSearchParams(location.search).get('site');

/** `ask(ścieżka)` czyta pozostałe części atrapy: nazwę sklepu i utwory. */
export async function linkPreviewFetch({ method, body, json, err, ask }) {
  const { db, save } = mockState();
  if (method === 'PUT') {
    if (typeof body?.enabled !== 'boolean') return err(422, 'Nieprawidłowe dane');
    db.linkPreview = body.enabled;
    save();
  }
  const [{ name }, { items }] = await Promise.all([ask('/api/brand'), ask('/api/tracks?sort=added&order=desc&limit=100')]);
  const t = items.find((x) => x.cover_url?.startsWith('data:')) || items[0];
  return json({ enabled: db.linkPreview !== false, site: SITE || 'https://muzyka.example.com', reachable: !SITE,
    example: t ? { id: t.id, shop: name, title: `${t.artist} – ${t.title}`, text: `${name}: posłuchaj fragmentu tego utworu.`, image: t.cover_url || '/icons/maskable-512.png', side: 512 } : null });
}
