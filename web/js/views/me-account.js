// Zakładka „Konto”: profil, e-mail, hasło, zalogowane urządzenia i usunięcie konta.
import { accounts } from '../accounts-api.js';
import { h, fmtDate, fmtAgo } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { avatar } from '../components/avatar.js';
import { openModal } from '../components/modal.js';
import { spinner } from '../components/ui.js';
import { field, nameField, currentPassword, newPassword, bindForm, required, validEmail, validNew, same } from '../components/form.js';
import { actionFailed } from '../components/track-actions.js';
import { navigate, render } from '../router.js';
import { session } from '../session.js';
import { consentsCard } from '../components/consents.js';
import { themeCard } from '../theme.js';
import { cleanCard } from '../components/clean-panel.js';
import { dayName, quotaText } from '../components/access-fields.js';
import { canAsk } from '../components/access.js';
import { prefsCard } from './me-prefs.js';
import { notifyCard } from './me-notify.js';
import { supportCard } from './me-messages.js';

const AVATAR_PX = 256;
const wrongPassword = (f) => (e) => {
  if (e.status === 401) { session.expire(); render(); }
  return e.status === 403 ? [f, 'Nieprawidłowe obecne hasło.'] : null;
};
/** Ukryte pole mówi menedżerowi haseł, którego konta dotyczy formularz. */
const username = () => h('input', { type: 'text', name: 'username', autocomplete: 'username', value: session.user.email, hidden: true });

export function account(body, signal) {
  const rich = session.features.has('profile');
  const out = h('button.btn', { type: 'button', testid: 'logout' }, icon('logout'), 'Wyloguj');
  out.addEventListener('click', async () => {
    try { await session.logout(); toast('Wylogowano'); navigate('#/'); } catch (e) { toastError(e); }
  });
  const u = session.user;
  body.append(
    h('section.card-panel.row', h('div', h('h2', { text: u.name }), h('p.muted', { text: `${u.email} · ${u.role === 'admin' ? 'administrator' : u.helper ? 'pomocnik' : 'użytkownik'} · konto od ${fmtDate(u.created_at)}` }),
      accessInfo(u)), out),
    themeCard(signal), ...(session.features.has('clean') ? [cleanCard()] : []), ...(session.features.has('prefs') ? [prefsCard()] : []), ...(['inbox', 'digest'].some((f) => session.features.has(f)) ? [notifyCard()] : []), ...(session.features.has('support') ? [supportCard()] : []), ...(rich ? [profile(), email()] : []), password(), consentsCard(signal), ...(rich ? [devices(signal), ...(session.features.has('my-data') ? [myData()] : []), removal()] : []));
}

/** Do kiedy jest pełny dostęp i ile pobrań zostało; stan z chwili otwarcia zakładki. */
function accessInfo(u) {
  const box = h('div', { testid: 'access-info' });
  const draw = (user, full, quota, group) => {
    const until = user.access_until && dayName(user.access_until);
    box.replaceChildren(h('p.muted', { text: full ? `Masz dostęp do pełnych utworów i pobierania${until ? ` do ${until} włącznie` : ''}.`
      : `${until ? `Pełny dostęp skończył się po ${until}. ` : ''}Słuchasz fragmentów demo.${canAsk() ? '' : ' O pełne utwory i pobieranie poproś administratora.'}` }),
    canAsk() && (!full || session.features.has('access-codes')) ? h('p', h('a.btn.sm', { href: '#/dostep', testid: 'access-open', text: full ? 'Mam kod dostępu' : 'Uzyskaj pełny dostęp' })) : '',
    full && quota ? h('p.muted', { testid: 'quota-info', text: quotaText(quota) }) : '', group ? h('p.muted', { testid: 'group-info', text: `Grupa: ${group}` }) : '');
  };
  draw(u, session.canDownload, session.quota);
  accounts.me().then((me) => { if (me.user) draw(me.user, me.access === 'full', me.quota, me.group); }).catch(() => {});
  return box;
}

// ---------- profil ----------
function profile() {
  const pic = h('div.avatar-pic');
  const file = h('input', { type: 'file', accept: 'image/*', hidden: true, testid: 'avatar-file' });
  const err = h('p.field-error', { role: 'alert', testid: 'avatar-error' });
  const pick = h('button.btn', { type: 'button', testid: 'avatar-pick', text: 'Wybierz zdjęcie', on: { click: () => file.click() } });
  const drop = h('button.btn.ghost', { type: 'button', testid: 'avatar-delete', text: 'Usuń zdjęcie' });
  const draw = () => { pic.replaceChildren(avatar(session.user, 'huge')); drop.hidden = !session.user.avatar_url; };
  const change = async (send, msg) => {
    pick.disabled = drop.disabled = true;
    err.textContent = '';
    try { session.setUser(await send()); draw(); toast(msg, { type: 'ok' }); } catch (e) { if (e.status === 401) actionFailed(e); else err.textContent = e.message; } finally { pick.disabled = drop.disabled = false; }
  };
  file.addEventListener('change', () => {
    const f = file.files[0];
    file.value = ''; // ten sam plik można wybrać jeszcze raz
    if (f) change(async () => accounts.saveAvatar(await squareImage(f)), 'Zdjęcie zapisane');
  });
  drop.addEventListener('click', () => change(() => accounts.deleteAvatar(), 'Zdjęcie usunięte'));
  draw();

  const name = nameField('profile-name', { value: session.user.name });
  const save = h('button.btn', { type: 'submit', testid: 'profile-save' }, icon('check'), 'Zapisz nazwę');
  const form = h('form.stack-form', { testid: 'profile-form', novalidate: true }, name.el, save);
  bindForm(form, save, {
    check: () => [required(name, 'Wpisz nazwę.')],
    send: async () => { session.setUser(await accounts.rename(name.value.trim())); toast('Nazwa zapisana', { type: 'ok' }); render(); },
    onError: (e) => { if (e.status === 401) actionFailed(e); return null; },
  });
  return h('section.card-panel', { testid: 'profile' }, h('h2', { text: 'Profil' }), h('p.muted', { text: 'Nazwę i zdjęcie widzą inni przy Twoich publicznych listach i komentarzach.' }),
    h('div.avatar-edit', pic, h('div', h('div.actions-inline', pick, drop, file), err)), form);
}

/** Środkowy kwadrat zdjęcia jako mały plik. Dzięki temu z telefonu nie wychodzą też dane o miejscu zrobienia zdjęcia. */
async function squareImage(file) {
  let img;
  try { img = await createImageBitmap(file); } catch { throw new Error('Nie można odczytać tego pliku. Wybierz zdjęcie JPG, PNG albo WebP.'); }
  const side = Math.min(img.width, img.height);
  const canvas = Object.assign(document.createElement('canvas'), { width: AVATAR_PX, height: AVATAR_PX });
  const g = canvas.getContext('2d');
  g.fillStyle = '#fff'; // JPEG nie ma przezroczystości
  g.fillRect(0, 0, AVATAR_PX, AVATAR_PX);
  g.imageSmoothingQuality = 'high';
  g.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, AVATAR_PX, AVATAR_PX);
  img.close();
  const blob = await new Promise((r) => { canvas.toBlob(r, 'image/jpeg', 0.88); });
  if (!blob) throw new Error('Nie udało się przygotować zdjęcia.');
  return blob;
}

// ---------- e-mail i hasło ----------
function email() {
  const mail = field('email-new', 'Nowy e-mail', { type: 'email', inputmode: 'email', autocomplete: 'email', autocapitalize: 'none', spellcheck: 'false', maxlength: 254 }), pass = currentPassword('email-password', 'Obecne hasło');
  const btn = h('button.btn', { type: 'submit', testid: 'email-save', text: 'Zmień e-mail' });
  const form = h('form.stack-form', { testid: 'email-form', novalidate: true }, mail.el, pass.el, btn);
  const wrong = wrongPassword(pass);
  bindForm(form, btn, {
    check: () => [validEmail(mail), required(pass, 'Wpisz obecne hasło.')],
    send: async () => { session.setUser(await accounts.changeEmail(mail.value.trim(), pass.value)); toast('E-mail zmieniony. Od teraz logujesz się nowym adresem.', { type: 'ok', timeout: 6000 }); render(); },
    onError: (e) => (e.status === 409 ? [mail, 'Ten adres ma już konto.'] : wrong(e)),
  });
  return h('section.card-panel', h('h2', { text: 'Zmiana adresu e-mail' }), h('p.muted', { text: 'Adres służy do logowania. Widzisz go tylko Ty i obsługa sklepu.' }), form);
}

function password() {
  const current = currentPassword('password-current', 'Obecne hasło');
  const pass = newPassword('password-new', 'Nowe hasło'), repeat = newPassword('password-repeat', 'Powtórz nowe hasło');
  const btn = h('button.btn', { type: 'submit', testid: 'password-save' }, icon('lock'), 'Zmień hasło');
  const form = h('form.stack-form', { testid: 'password-form', novalidate: true }, username(), current.el, pass.el, repeat.el, btn);
  bindForm(form, btn, {
    check: () => [required(current, 'Wpisz obecne hasło.'), validNew(pass), same(repeat, pass)],
    send: async () => {
      await accounts.changePassword(current.value, pass.value);
      form.reset();
      toast('Hasło zmienione. Inne urządzenia zostały wylogowane.', { type: 'ok', timeout: 6000 });
      document.dispatchEvent(new Event('melodex:sessions'));
    },
    onError: wrongPassword(current),
  });
  return h('section.card-panel', h('h2', { text: 'Zmiana hasła' }), h('p.muted', { text: 'Po zmianie trzeba zalogować się ponownie na pozostałych urządzeniach.' }), form);
}

// ---------- urządzenia ----------
function devices(signal) {
  const list = h('ul.user-list', { testid: 'sessions' }, h('li', spinner('Wczytywanie…')));
  const others = h('button.btn', { type: 'button', testid: 'sessions-end-others', text: 'Wyloguj wszystkie inne', hidden: true });
  async function load() {
    try {
      const { items } = await accounts.sessions(signal);
      others.hidden = items.length < 2;
      list.replaceChildren(...items.map(row));
    } catch (e) { if (e.name !== 'AbortError') list.replaceChildren(h('li.field-error', { text: `Nie udało się wczytać urządzeń: ${e.message}` })); }
  }
  const run = async (b, send, msg) => {
    b.disabled = true;
    try { await send(); toast(msg, { type: 'ok' }); await load(); } catch (e) { actionFailed(e, 'Nie udało się wylogować'); } finally { b.disabled = false; }
  };
  function row(s) {
    const end = s.current ? h('span.badge', { text: 'To urządzenie' })
      : h('button.btn.sm', { type: 'button', testid: 'session-end', text: 'Wyloguj', 'aria-label': `Wyloguj urządzenie: ${s.device}`, on: { click: (e) => run(e.currentTarget, () => accounts.endSession(s.id), 'Urządzenie wylogowane') } });
    return h('li.user-row', { testid: 'session-row' }, h('div.t-text', h('span.t-title', { text: s.device || 'Nieznane urządzenie' }),
      h('div.t-sub', { text: [s.current ? 'używane teraz' : `ostatnio ${fmtAgo(s.last_seen)}`, `zalogowane ${fmtDate(s.created_at)}`, s.ip].filter(Boolean).join(' · ') })), end);
  }
  others.addEventListener('click', () => run(others, () => accounts.endOtherSessions(), 'Pozostałe urządzenia wylogowane'));
  document.addEventListener('melodex:sessions', load, { signal });
  load();
  return h('section.card-panel', h('h2', { text: 'Zalogowane urządzenia' }), h('p.muted', { text: 'Nie poznajesz któregoś? Wyloguj je i zmień hasło. Tę listę widzisz Ty i administrator.' }), list, others);
}

// ---------- moje dane ----------
function myData() {
  const btn = h('button.btn', { type: 'button', testid: 'data-export' }, icon('download'), 'Pobierz moje dane');
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try { await accounts.exportMe(); toast('Plik z Twoimi danymi jest gotowy', { type: 'ok' }); } catch (e) { actionFailed(e, 'Nie udało się przygotować pliku'); } finally { btn.disabled = false; if (btn.isConnected) btn.focus({ preventScroll: true }); }
  });
  return h('section.card-panel', { testid: 'my-data' }, h('h2', { text: 'Twoje dane' }), h('p.muted', { text: 'Jeden plik ZIP ze wszystkim, co sklep ma o Twoim koncie: profil, listy, ulubione, historia, oceny, komentarze, zgłoszenia i rozmowy z obsługą. Bez muzyki.' }), h('div.set-actions', btn));
}

// ---------- usunięcie konta ----------
function removal() {
  const open = h('button.btn.danger', { type: 'button', testid: 'account-delete', text: 'Usuń konto' });
  open.addEventListener('click', () => {
    const pass = field('delete-password', 'Obecne hasło', { type: 'password', autocomplete: 'current-password', autofocus: true });
    const btn = h('button.btn.danger', { type: 'submit', testid: 'account-delete-yes', text: 'Usuń konto na zawsze' });
    const form = h('form.dialog-form', { testid: 'delete-form', novalidate: true }, username(),
      h('p', { text: 'Znikną Twoje ulubione, listy, historia, oceny i komentarze. Utwory, które dodajesz do cudzych list, na nich zostaną. Nie da się tego cofnąć.' }), pass.el, btn);
    const m = openModal({ title: 'Usunąć konto?', body: form, testid: 'delete-dialog' });
    bindForm(form, btn, {
      check: () => [required(pass, 'Wpisz obecne hasło.')],
      send: async () => { await accounts.deleteAccount(pass.value); m.close(); session.expire(); toast('Konto usunięte'); navigate('#/'); },
      onError: (e) => { if (e.status === 401) m.close(); return wrongPassword(pass)(e); },
    });
  });
  return h('section.card-panel', h('h2', { text: 'Usunięcie konta' }), h('p.muted', { text: 'Usuwa konto i wszystko, co na nim masz.' }), h('div.set-actions', open));
}
