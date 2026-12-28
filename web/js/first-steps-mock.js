// Atrapa „Pierwszych kroków” (docs/API.md, /api/settings/first-steps). Woła ją mock.js.
//   &setup=1 → świeża instalacja: lista jest po założeniu konta     &steps=1 → lista od razu
import { mockState } from './accounts-mock.js';

const qs = new URLSearchParams(location.search);
const NEW = qs.get('setup') === '1' || qs.get('steps') === '1';

/** `ask(ścieżka)` czyta pozostałe części atrapy, więc kroki zgadzają się z ustawieniami. */
export async function firstStepsFetch({ method, body, json, err, ask }) {
  const { db, save } = mockState(), s = (db.firstSteps ||= { on: NEW, skipped: [], access: false });
  if (method === 'PUT') {
    if (!Object.keys(body).every((k) => ['on', 'skipped', 'access'].includes(k))) return err(422, 'Nieznane pole');
    if (body.on && !s.on) s.skipped = [];
    Object.assign(s, body);
  }
  const [{ tracks }, shop, scan] = await Promise.all(['/api/health', '/api/brand', '/api/scan'].map(ask));
  const done = { music: tracks > 0 || scan.running, brand: shop.name !== 'Melodex' || !!shop.logo, mail: !!db.panel.mail?.enabled, access: s.access || !!db.newAccess };
  const steps = ['music', 'brand', 'mail', 'access'].map((id) => ({ id, state: done[id] ? 'done' : s.skipped.includes(id) ? 'skipped' : 'todo' }));
  const left = steps.some((x) => x.state === 'todo'), on = s.on && left;
  if (!left && (tracks || !scan.running)) s.on = false;
  save();
  return json({ on, steps, tracks, full: !!db.newAccess?.can_download });
}
