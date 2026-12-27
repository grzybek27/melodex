// Atrapa kopii zapasowej (docs/API.md, /api/settings/backup). Woła ją mock.js.
//   &backup=empty → jeszcze bez kopii    &backup=error → ostatnia nocna się nie udała    &backup=fail → przywracanie kończy się powrotem do poprzedniego stanu
const MODE = new URLSearchParams(location.search).get('backup');
const URL_ = '/api/settings/backup';
const SLUG = { manual: 'reczna', nightly: 'nocna', before_restore: 'przed' };
const RESTART_MS = 2500;
const ago = (days) => new Date(Date.now() - days * 86400e3).toISOString();
const item = (kind, created_at, size) => ({ name: `melodex-1.3.0-${created_at.slice(0, 19).replace(/[-:]/g, '').replace('T', '-')}-${SLUG[kind]}.zip`, kind, created_at, size });

const state = { enabled: true, at: '03:00', keep: 7, restoring: null, restore: null,
  error: MODE === 'error' ? { at: ago(0.3), message: 'Brakuje miejsca na dysku' } : null,
  items: MODE === 'empty' ? [] : [...[0.4, 1.4, 2.4, 3.4, 4.4, 5.4, 6.4].map((d, i) => item('nightly', ago(d), 9.4e6 - i * 4e4)), item('manual', ago(9), 8.9e6)] };

/** Woła tylko administrator. `password`: jego hasło; `limited()` i `failed()`: wspólny limit prób z logowaniem. */
export function backupFetch({ path, method, body, json, err, password, limited, failed, logout }) {
  const at = (m, p) => method === m && path === URL_ + p;
  if (state.restoring && Date.now() > state.restoring.until) {
    const { created_at } = state.restoring;
    state.restoring = null;
    state.items.unshift(item('before_restore', ago(0), 9.5e6));
    if (MODE === 'fail') state.restore = { at: ago(0), ok: false, created_at, error: 'Melodex nie uruchomił się z tą kopią. Konta, listy i ustawienia są takie jak przed przywracaniem.' };
    else {
      state.restore = { at: ago(0), ok: true, created_at, error: null };
      logout();
      return err(401, 'Wymagane logowanie administratora');
    }
  }
  const out = (status = 200) => json({ enabled: state.enabled, at: state.at, keep: state.keep, max_keep: 60, max_manual: 20, next: null, busy: !!state.restoring, restoring: !!state.restoring,
    items: state.items, last: state.items[0] || null, error: state.error, restore: state.restore }, status);

  if (at('GET', '')) return out();
  if (at('PUT', '')) {
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(body.at) || !(body.keep >= 1 && body.keep <= 60)) return err(422, 'Nieprawidłowe dane');
    Object.assign(state, { enabled: !!body.enabled, at: body.at, keep: body.keep });
    return out();
  }
  if (at('POST', '')) {
    state.items.unshift(item('manual', ago(0), 9.5e6));
    state.error = null;
    return out(201);
  }
  if (at('POST', '/upload')) return /;base64,UEs/.test(body?.dataUrl || '') ? json({ created_at: ago(30), version: '1.2.1', size: 8e6 }) // „UEs” = „PK”, początek pliku ZIP
    : err(422, 'To nie jest poprawna kopia zapasowa Melodexa albo plik jest uszkodzony');
  const m = /^\/([^/]+)\/(link|delete|restore)$/.exec(path.slice(URL_.length));
  if (!m || method !== 'POST') return null;
  if (limited()) return err(429, 'Za dużo nieudanych prób. Spróbuj za minutę.');
  if (body?.password !== password) { failed(); return err(403, 'Nieprawidłowe hasło'); }
  const found = m[1] === 'upload' && m[2] === 'restore' ? { created_at: ago(30) } : state.items.find((x) => x.name === m[1]);
  if (!found) return err(404, 'Nie ma już tej kopii');
  if (m[2] === 'link') return json({ url: 'data:application/zip;base64,UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==' }); // pusty ZIP
  if (m[2] === 'delete') { state.items = state.items.filter((x) => x !== found); return out(); }
  state.restoring = { until: Date.now() + RESTART_MS, created_at: found.created_at };
  return json({ created_at: found.created_at }, 202);
}
