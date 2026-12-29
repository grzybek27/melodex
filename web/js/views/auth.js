// Logowanie, rejestracja, nowe hasło z linku i konto pierwszego administratora.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { emptyState } from '../components/ui.js';
import { emailField, nameField, currentPassword, newPassword, bindForm, required, validEmail, validNew, same } from '../components/form.js';
import { signupConsents } from '../components/consents.js';
import { navigate } from '../router.js';
import { loadPages, pageHref } from '../pages.js';
import { startHref } from '../prefs.js';
import { session } from '../session.js';
import { logoMark, setTitle, shopName } from '../brand.js';

const MAIL_TAKEN = 'Ten adres ma już konto.';

function card({ testid, title, text, fields, btn, foot, heading = 'h1' }) {
  return h('form.card-panel.login', { testid, novalidate: true }, heading === 'h1' ? shopHead() : h('div.panel-icon', icon('user')),
    h(heading, { text: title }), text ? h('p.muted', { text }) : null, fields.map((f) => f.el), btn, foot || null);
}
/** Czyj to sklep; na telefonie to jedyne miejsce z logo przed zalogowaniem. */
const shopHead = () => h('div.shop-head', { testid: 'shop-head' }, logoMark(), h('b', { text: shopName() }));
const focusSoon = (f) => setTimeout(() => f.input.focus());

/** Powrót tam, skąd ktoś przyszedł; tylko adresy wewnątrz aplikacji. */
const nextOf = (query) => (/^#\/(?!login|register)/.test(query.get('next') || '') ? query.get('next') : startHref() || '#/me');
const withNext = (href, query) => (query.get('next') ? `${href}?next=${encodeURIComponent(query.get('next'))}` : href);
/** Zalogowany nie potrzebuje formularza. Nawigacja po zakończeniu renderowania tego widoku. */
const leave = (to) => { setTimeout(() => navigate(to, { replace: true })); };

export async function loginView(root, { query }) {
  if (session.user) { leave(nextOf(query)); return; }
  setTitle('Logowanie');
  if (session.setup === 'claim') {
    root.append(emptyState('user', 'Nie ma jeszcze żadnego konta', 'Pierwsze tworzy administrator: w Ustawieniach, dotychczasowym hasłem.', h('a.btn', { href: '#/settings', text: 'Otwórz Ustawienia' })));
    return;
  }
  const email = emailField('login-email');
  const pass = currentPassword('login-password');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'login-submit' }, icon('lock'), 'Zaloguj się');
  const form = card({
    testid: 'login-form', title: 'Zaloguj się', text: 'Konto daje dostęp do ulubionych i własnych list.', fields: [email, pass], btn,
    foot: h('div.form-foot',
      session.registration ? h('p', 'Nie masz konta? ', h('a', { href: withNext('#/register', query), text: 'Załóż konto', testid: 'go-register' })) : null,
      session.mail ? h('p', h('a', { href: '#/forgot', testid: 'go-forgot', text: 'Nie pamiętam hasła' }))
        : h('p.muted', { text: 'Nie pamiętasz hasła? Poproś administratora o link do ustawienia nowego.' })),
  });
  bindForm(form, btn, {
    check: () => [validEmail(email), required(pass, 'Wpisz hasło.')],
    send: async () => {
      await accounts.login({ email: email.value.trim(), password: pass.value });
      await session.load();
      toast(`Witaj, ${session.user.name}!`, { type: 'ok' });
      navigate(nextOf(query), { replace: true });
    },
    onError: (e) => (e.status === 401 ? [pass, 'Nieprawidłowy e-mail lub hasło.'] : null),
  });
  root.append(form);
  focusSoon(email);
}

/** Strony, które administrator chce pokazać przed założeniem konta, np. regulamin. W nowej karcie, żeby nie przepadły wpisane dane. */
const signupLinks = (pages) => pages.length > 0 && h('p.muted', { testid: 'register-pages' }, 'Zanim założysz konto, przeczytaj: ',
  pages.flatMap((p, i) => [i ? ', ' : '', h('a', { href: pageHref(p.slug), target: '_blank', rel: 'noopener', title: 'Otwiera się w nowej karcie', text: p.title })]), '.');

export async function registerView(root, { query }) {
  if (session.user) { leave(nextOf(query)); return; }
  setTitle('Nowe konto');
  if (!session.registration) {
    root.append(emptyState('lock', 'Zakładanie kont jest wyłączone', 'Poproś administratora tej strony o dostęp.', h('a.btn', { href: '#/login', text: 'Zaloguj się' })));
    return;
  }
  const pages = (await loadPages().catch(() => [])).filter((p) => p.signup && !p.consent);
  const consents = signupConsents();
  await consents.load().catch(() => {}); // gdy się nie uda, serwer i tak odmówi założenia konta
  const email = emailField('register-email'), name = nameField('register-name');
  const pass = newPassword('register-password');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'register-submit' }, icon('check'), 'Załóż konto');
  const form = card({
    testid: 'register-form', title: 'Załóż konto', text: 'Zbieraj ulubione utwory i układaj własne listy.', fields: [name, email, pass, consents], btn,
    foot: h('div.form-foot', signupLinks(pages), h('p', 'Masz już konto? ', h('a', { href: withNext('#/login', query), text: 'Zaloguj się' }))),
  });
  bindForm(form, btn, {
    check: () => [required(name, 'Wpisz nazwę.'), validEmail(email), validNew(pass), ...consents.check()],
    send: async () => {
      try { await accounts.register({ email: email.value.trim(), name: name.value.trim(), password: pass.value, accepted: consents.read() }); } catch (e) {
        if (e.status === 422) await consents.load().catch(() => {}); // treść mogła się zmienić w trakcie wypełniania
        throw e;
      }
      await session.load();
      toast(`Konto gotowe. Witaj, ${session.user.name}!`, { type: 'ok' });
      navigate(nextOf(query), { replace: true });
    },
    onError: (e) => (e.status === 409 ? [email, MAIL_TAKEN] : null),
  });
  root.append(form);
  focusSoon(name);
}

export async function forgotView(root) {
  setTitle('Odzyskiwanie hasła');
  const email = emailField('forgot-email');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'forgot-submit', text: 'Wyślij link' });
  const back = h('div.form-foot', h('p', h('a', { href: '#/login', text: 'Wróć do logowania' })));
  const form = card({ testid: 'forgot-form', title: 'Nie pamiętasz hasła?', text: 'Podaj e-mail konta. Wyślemy link do ustawienia nowego hasła.', fields: [email], btn, foot: back });
  bindForm(form, btn, {
    check: () => [validEmail(email)],
    send: async () => {
      await accounts.forgot(email.value.trim());
      // Ta sama odpowiedź dla każdego adresu: nie zdradzamy, kto ma konto.
      form.replaceWith(emptyState('check', 'Sprawdź pocztę', `Jeśli ${email.value.trim()} ma u nas konto, za chwilę przyjdzie wiadomość z linkiem. Link działa przez godzinę. Zajrzyj też do spamu.`, h('a.btn', { href: '#/login', testid: 'forgot-done', text: 'Wróć do logowania' })));
    },
  });
  root.append(form);
  focusSoon(email);
}

export async function resetView(root, { params }) {
  setTitle('Nowe hasło');
  const pass = newPassword('reset-password', 'Nowe hasło'), repeat = newPassword('reset-repeat', 'Powtórz nowe hasło');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'reset-submit' }, icon('check'), 'Ustaw hasło');
  const form = card({ testid: 'reset-form', title: 'Ustaw nowe hasło', text: 'Po zapisaniu zaloguj się nowym hasłem na wszystkich urządzeniach.', fields: [pass, repeat], btn });
  bindForm(form, btn, {
    check: () => [validNew(pass), same(repeat, pass)],
    send: async () => {
      await accounts.resetPassword(params.token, pass.value);
      await session.load(); // link wylogowuje wszystkie sesje tego konta, może też tę
      toast('Hasło ustawione. Zaloguj się.', { type: 'ok' });
      navigate('#/login', { replace: true });
    },
  });
  root.append(form);
  focusSoon(pass);
}

// ---------- pierwszy administrator ----------
/** Świeża instalacja: zasłania stronę do czasu założenia konta. Obietnica spełnia się, gdy można uruchomić aplikację. */
export function setupScreen() {
  const email = emailField('setup-email', { hint: 'Posłuży do logowania.' }), name = nameField('setup-name');
  const pass = newPassword('setup-password'), repeat = newPassword('setup-repeat', 'Powtórz hasło');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'setup-submit' }, icon('check'), 'Utwórz konto');
  const form = card({ testid: 'setup-form', title: 'Witaj w Melodex', text: 'Załóż konto administratora. Tylko ono ma dostęp do ustawień. Bez konta można słuchać fragmentów demo.', fields: [name, email, pass, repeat], btn });
  const screen = h('main.setup-screen', { testid: 'setup-screen' }, form);
  const shell = document.querySelectorAll('#app, .skip-link');
  shell.forEach((el) => { el.hidden = true; });
  document.body.prepend(screen);
  name.input.focus();
  return new Promise((resolve) => {
    const done = async (msg, type) => {
      await session.load();
      screen.remove();
      shell.forEach((el) => { el.hidden = false; });
      toast(msg, { type, timeout: 8000 });
      resolve();
    };
    bindForm(form, btn, {
      check: () => [required(name, 'Wpisz nazwę.'), validEmail(email), validNew(pass), same(repeat, pass)],
      send: async () => {
        try { await accounts.setup({ email: email.value.trim(), name: name.value.trim(), password: pass.value }); } catch (e) {
          if (e.status !== 409) throw e;
          await done('Administrator jest już ustawiony. Zaloguj się.', 'info'); // np. druga karta była szybsza
          return;
        }
        await done('Konto administratora gotowe. Zostało kilka rzeczy do ustawienia.', 'ok');
      },
    });
  });
}

/** Starsza instalacja: jest tylko hasło administratora. Karta w Ustawieniach zamienia je na konto. */
export function claimCard(onDone) {
  const pass = currentPassword('claim-password', 'Obecne hasło administratora');
  const email = emailField('claim-email', { hint: 'Od teraz logujesz się tym adresem.' }), name = nameField('claim-name');
  const btn = h('button.btn.primary', { type: 'submit', testid: 'claim-submit' }, icon('check'), 'Utwórz konto administratora');
  const form = card({ testid: 'claim-form', heading: 'h2', title: 'Melodex ma teraz konta', text: 'Potwierdź obecne hasło i podaj e-mail oraz nazwę. Hasło się nie zmieni. Potem goście i nowe konta będą słyszeć tylko demo, a pełny dostęp nadasz w Ustawieniach.', fields: [pass, name, email], btn });
  bindForm(form, btn, {
    check: () => [required(pass, 'Wpisz obecne hasło.'), required(name, 'Wpisz nazwę.'), validEmail(email)],
    send: async () => {
      await accounts.setup({ email: email.value.trim(), name: name.value.trim(), password: pass.value });
      await session.load();
      toast('Konto administratora gotowe.', { type: 'ok' });
      onDone();
    },
    onError: (e) => (e.status === 403 ? [pass, 'Nieprawidłowe obecne hasło.'] : null),
  });
  return form;
}
