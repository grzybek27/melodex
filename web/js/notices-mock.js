// Atrapa powiadomień o problemach z serwerem (tylko ?mock=1). Woła ją accounts-mock.js.
export function noticesFetch({ path, method, body, db, done, json, err }) {
  if (!path.startsWith('/api/settings/notices')) return null;
  const s = (db.notices ||= { enabled: false, recipients: [] }), mail = !!db.panel.mail?.enabled;
  const admins = db.users.filter((u) => u.role === 'admin' && !u.blocked).map((u) => u.email);
  const noMail = () => err(409, 'Najpierw włącz pocztę w Ustawieniach, w kategorii Konto');
  if (method === 'POST') return mail ? json({ to: s.recipients.length ? s.recipients : admins }) : noMail();
  if (method === 'PUT') {
    const bad = (body.recipients || []).find((a) => !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(a));
    if (bad) return err(422, `Nieprawidłowy adres e-mail: ${bad}`);
    if (body.enabled && !mail) return noMail();
    Object.assign(s, body);
  }
  return done(json({ ...s, admins, mail }));
}
