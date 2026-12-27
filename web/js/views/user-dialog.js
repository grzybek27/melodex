// Okna panelu użytkowników: jedno konto (dostęp, bezpieczeństwo, usunięcie) i zakładanie konta przez administratora.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, fmtNum } from '../util.js';
import { avatar } from '../components/avatar.js';
import { spinner } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { confirmDialog } from '../components/lists.js';
import { copyField } from '../components/copy-field.js';
import { emailField, nameField, bindForm, required, validEmail } from '../components/form.js';
import { accessName, accessNotes, dayName, limitField, quotaText, untilField, valid } from '../components/access-fields.js';
import { toast } from '../components/toast.js';
import { session } from '../session.js';

export const roleName = (u) => (u.role === 'admin' ? 'Administrator' : 'Użytkownik');
const COUNTS = [['favorites', 'Ulubione'], ['lists', 'Listy'], ['comments', 'Komentarze'], ['requests', 'Zgłoszenia']];
const passwordLink = (link) => copyField(link.path, { label: 'Link do ustawienia hasła', testid: 'reset', hint: `Przekaż go tylko tej osobie. Działa raz, do ${fmtDate(link.expires_at, true)}.` });

/** `onChange` odświeża listę pod oknem, `onClose` oddaje fokus. */
export function manageDialog(u, { onChange, onClose, onExpired }) {
  const self = u.id === session.user.id;
  const err = h('p.field-error', { role: 'alert', testid: 'user-error' });
  const linkBox = h('div.link-box', { hidden: true });
  const box = h('div.user-account', spinner('Wczytywanie konta…'));
  const m = openModal({ title: u.name, testid: 'user-dialog', wide: true, body: [err, box], onClose });
  const failed = (e) => { if (e.status === 401) { m.close(); onExpired(); } else err.textContent = e.message; };
  let pressed = null; // wyłączony przycisk gubi fokus, więc po odświeżeniu okna trzeba go oddać
  const load = async () => { draw(await accounts.user(u.id)); };

  const act = (label, testid, run, cls = '') => {
    const b = h(`button.btn${cls}`, { type: 'button', testid, text: label });
    b.addEventListener('click', async () => {
      b.disabled = true;
      pressed = testid;
      err.textContent = '';
      try { await run(); } catch (e) { failed(e); } finally {
        b.disabled = false;
        if (b.isConnected && document.activeElement === document.body) b.focus();
      }
    });
    return b;
  };
  const save = (send, msg) => async () => { await send(); toast(`${u.name}: ${msg}`, { type: 'ok' }); await Promise.all([load(), onChange()]); };
  const change = (d, msg) => save(() => accounts.updateUser(u.id, d), msg);
  const line = (title, text, button) => h('div.user-line', h('div', h('b', { text: title }), h('span.muted', { text })), button);
  const group = (title, ...kids) => h('section', h('h3', { text: title }), kids);

  /** Termin i limit zapisują się razem z dostępem, więc nie ma chwili, w której działa bez nich. */
  function accessForm(d) {
    const until = untilField('user-until', d.access_until), limit = limitField('user-limit', d.download_limit), full = d.can_download;
    const store = async () => { if (valid(until, limit)) await change({ can_download: true, access_until: until.read(), download_limit: limit.read() }, full ? 'zapisano dostęp' : 'pełny dostęp')(); };
    const text = full ? 'Słucha całych utworów i może je pobierać.' : `Słucha tylko fragmentów demo.${d.access_until ? ` Pełny dostęp skończył się po ${dayName(d.access_until)}.` : ''}`;
    return [line('Utwory', text, full ? act('Zabierz pełny dostęp', 'user-download', change({ can_download: false }, 'tylko demo')) : null),
      h('div.access-form', until.el, limit.el, full && d.quota ? h('p.muted', { testid: 'user-quota', text: quotaText(d.quota) }) : null,
        h('div.actions-inline', full ? act('Zapisz termin i limit', 'user-access-save', store) : act('Daj pełny dostęp', 'user-download', store)))];
  }

  function draw(d) {
    const admin = d.role === 'admin';
    box.replaceChildren(
      h('div.user-head', avatar(d, 'big'), h('div', h('div.user-mail', { text: d.email }),
        h('div.user-badges', h('span.badge', { text: roleName(d) }), h('span.badge', { text: [accessName(d), ...accessNotes(d)].join(', ') }), d.blocked ? h('span.badge.warn', { text: 'Zablokowane' }) : null),
        h('p.muted', { testid: 'user-dates', text: `Utworzone ${fmtDate(d.created_at, true)}. ${d.last_active ? `Ostatnio aktywne ${fmtAgo(d.last_active)}.` : 'Nikt się jeszcze nie zalogował.'}` }))),
      h('dl.user-counts', { testid: 'user-counts' }, COUNTS.map(([key, label]) => h('div', h('dt', { text: label }), h('dd', { text: fmtNum(d.counts[key]) })))),
      h('p.muted', { text: 'To tylko liczby. Treści prywatnych list i historii słuchania administrator nie widzi.' }),
      group('Dostęp', self ? h('p.muted', { testid: 'user-self', text: 'To Twoje konto. Rolę, blokadę i usunięcie może zmienić tylko inny administrator.' }) : [
        line('Rola', 'Administrator zarządza biblioteką, ustawieniami i kontami.', admin ? act('Odbierz rolę administratora', 'user-role', change({ role: 'user' }, 'odebrano rolę administratora'))
          : act('Nadaj rolę administratora', 'user-role', change({ role: 'admin' }, 'nadano rolę administratora'))),
        admin ? null : accessForm(d)]),
      group('Bezpieczeństwo',
        self ? null : line('Blokada', d.blocked ? 'Ta osoba nie może się zalogować.' : 'Wylogowuje od razu i nie pozwala się zalogować. Dane konta zostają.', d.blocked
          ? act('Odblokuj konto', 'user-block', change({ blocked: false }, 'konto odblokowane')) : act('Zablokuj konto', 'user-block', change({ blocked: true }, 'konto zablokowane'))),
        line('Hasło', 'Nowe hasło ustawia właściciel konta, otwierając jednorazowy link.', act('Utwórz link do nowego hasła', 'user-reset', async () => {
          linkBox.replaceChildren(passwordLink(await accounts.resetLink(u.id)));
          linkBox.hidden = false;
          await onChange();
        })), linkBox,
        h('h4', { text: 'Zalogowane urządzenia' }),
        d.sessions.length ? h('ul.user-list', { testid: 'user-sessions' }, d.sessions.map((s) => h('li.user-row', { testid: 'user-session' }, h('div.t-text', h('span.t-title', { text: s.device }),
          h('div.t-sub', { text: [s.current ? 'używane teraz' : `ostatnio ${fmtAgo(s.last_seen)}`, `zalogowane ${fmtDate(s.created_at)}`, s.ip].filter(Boolean).join(' · ') })), s.current ? h('span.badge', { text: 'To urządzenie' }) : null)))
          : h('p.muted', { testid: 'user-no-sessions', text: 'Żadne.' }),
        d.sessions.some((s) => !s.current) ? act(self ? 'Wyloguj z pozostałych urządzeń' : 'Wyloguj ze wszystkich urządzeń', 'user-sessions-end', save(() => accounts.endUserSessions(u.id), 'wylogowano z urządzeń')) : null),
      self ? '' : group('Usunięcie', line('Usuń konto', 'Razem z ulubionymi, listami, komentarzami i historią. Nie da się tego cofnąć.', act('Usuń konto', 'user-delete', async () => {
        m.close();
        confirmDialog({
          title: 'Usunąć konto?', text: `Konto „${u.name}” zniknie na stałe razem z ulubionymi, listami i komentarzami.`, label: 'Usuń konto',
          run: async () => { await accounts.deleteUser(u.id); toast(`Usunięto konto „${u.name}”`, { type: 'ok' }); await onChange(); },
        });
      }, '.danger'))));
    if (pressed) (box.querySelector(`[data-testid="${pressed}"]`) || box.querySelector('button'))?.focus();
  }
  load().catch((e) => { box.replaceChildren(); failed(e); });
}

/** Nowe konto bez hasła: po utworzeniu okno pokazuje link, którym właściciel ustawi je sobie sam. */
export function createDialog({ onChange, onExpired }) {
  const mail = emailField('new-email', { autocomplete: 'off', autofocus: true });
  const name = nameField('new-name', { autocomplete: 'off', hint: 'Podpis przy listach i komentarzach. Właściciel konta może go zmienić.' });
  const role = h('select.field', { id: 'new-role', testid: 'new-role' }, h('option', { value: 'user', text: 'Użytkownik' }), h('option', { value: 'admin', text: 'Administrator' }));
  const full = h('input', { type: 'checkbox', testid: 'new-access' });
  const fullRow = h('label.check-row', full, h('span', h('b', { text: 'Pełny dostęp do utworów' }), h('span.muted', { text: 'Całe utwory i pobieranie zamiast fragmentów demo.' })));
  const until = untilField('new-until'), limit = limitField('new-limit');
  const more = h('div.access-form', { hidden: true }, until.el, limit.el);
  const sync = () => { fullRow.hidden = role.value === 'admin'; more.hidden = fullRow.hidden || !full.checked; }; // administrator ma go zawsze
  for (const el of [role, full]) el.addEventListener('change', sync);
  accounts.settings().then(({ new_access: a }) => { // to samo, co dostałoby konto założone samodzielnie
    if (!a || full.checked) return;
    full.checked = a.can_download;
    until.set(a.days && new Date(Date.now() + a.days * 86400e3).toLocaleDateString('sv-SE'));
    limit.set(a.download_limit);
    sync();
  }).catch(() => {});
  const btn = h('button.btn.primary', { type: 'submit', testid: 'new-submit', text: 'Utwórz konto' });
  const form = h('form.dialog-form', { testid: 'new-form', novalidate: true }, h('p.muted', { text: 'Hasła nie podajesz. Dostaniesz link, którym ta osoba ustawi je sobie sama.' }), mail.el, name.el,
    h('div.form-field', h('label.label', { for: 'new-role', text: 'Rola' }), role), fullRow, more, btn);
  const box = h('div', form);
  const m = openModal({ title: 'Dodaj konto', testid: 'new-dialog', body: box });
  bindForm(form, btn, {
    check: () => [validEmail(mail), required(name, 'Wpisz nazwę.'), ...(more.hidden ? [] : [...until.check(), ...limit.check()])],
    send: async () => {
      const access = role.value === 'admin' ? {} : full.checked ? { can_download: true, access_until: until.read(), download_limit: limit.read() } : { can_download: false, download_limit: null };
      const r = await accounts.createUser({ email: mail.value.trim(), name: name.value.trim(), role: role.value, ...access });
      const link = passwordLink(r.link);
      box.replaceChildren(h('div.new-done', { testid: 'new-done' }, h('p', { role: 'status' }, 'Konto ', h('b', { text: r.user.name }), ' jest gotowe. Przekaż tej osobie link do ustawienia hasła. Gdy wygaśnie, nowy utworzysz w „Zarządzaj”.'),
        link, h('button.btn', { type: 'button', testid: 'new-close', text: 'Gotowe', on: { click: () => m.close() } })));
      link.querySelector('button').focus();
      onChange();
    },
    onError: (e) => {
      if (e.status === 401) { m.close(); onExpired(); }
      return e.status === 409 ? [mail, e.message] : e.status === 422 && /dzień/.test(e.message) ? [until.field, e.message] : null;
    },
  });
}
