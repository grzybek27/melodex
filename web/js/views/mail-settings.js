// Ustawienia → Konto: serwer poczty (SMTP) do odzyskiwania haseł. Domyślnie wyłączony.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { field, bindForm, required, validEmail } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { session } from '../session.js';

const SECURITY = { starttls: ['STARTTLS (zwykle port 587)', 587], tls: ['TLS (zwykle port 465)', 465], none: ['Bez szyfrowania (port 25)', 25] };

export function mailSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const stop = (e) => { if (e.status === 401) onUnauthorized(); };

  function draw(s) {
    session.mail = s.enabled;
    window.dispatchEvent(new Event('melodex:mail'));
    const host = field('mail-host', 'Serwer SMTP', { value: s.host || '', placeholder: 'smtp.example.com', autocapitalize: 'none', spellcheck: 'false', autocomplete: 'off', maxlength: 255 });
    const security = h('select.field', { id: 'mail-security', testid: 'mail-security' }, Object.entries(SECURITY).map(([v, [text]]) => h('option', { value: v, text })));
    security.value = s.security || 'starttls';
    const port = field('mail-port', 'Port', { type: 'number', inputmode: 'numeric', min: '1', max: '65535', value: String(s.port || 587) });
    security.addEventListener('change', () => { port.input.value = String(SECURITY[security.value][1]); });
    const user = field('mail-user', 'Użytkownik (opcjonalnie)', { value: s.username || '', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', maxlength: 255 });
    const pass = field('mail-password', 'Hasło (opcjonalnie)', { type: 'password', autocomplete: 'new-password', maxlength: 500, placeholder: s.has_password ? 'Bez zmian, wpisz tylko nowe' : '', hint: 'Wielu dostawców wymaga osobnego „hasła do aplikacji”.' });
    const from = field('mail-from', 'Adres nadawcy', { type: 'email', inputmode: 'email', autocomplete: 'off', maxlength: 254, value: s.from_address || '' });
    const site = field('mail-site', 'Adres tej strony', { type: 'url', inputmode: 'url', autocomplete: 'off', maxlength: 300, value: s.site_url || location.origin, hint: 'Trafi do linków w wiadomościach, więc musi działać u odbiorców.' });
    const same = () => s.has_password && host.value.trim() === s.host && Number(port.value) === s.port && user.value.trim() === (s.username || '');
    const save = h('button.btn.primary', { type: 'submit', testid: 'mail-save' }, icon('check'), s.enabled ? 'Zapisz' : 'Zapisz i włącz');
    const test = h('button.btn', { type: 'button', testid: 'mail-test', hidden: !s.enabled, text: 'Wyślij próbną wiadomość' });
    const off = h('button.btn.ghost', { type: 'button', testid: 'mail-off', hidden: !s.enabled, text: 'Wyłącz pocztę' });
    const result = h('p', { role: 'status', testid: 'mail-result' });
    const say = (text, bad = false) => { result.className = bad ? 'field-error' : 'muted'; result.textContent = text; };

    test.addEventListener('click', async () => {
      test.disabled = true;
      say('Wysyłam…');
      try { say(`Wysłano na ${(await accounts.testMail()).to}. Sprawdź skrzynkę, także spam.`); } catch (e) { stop(e); say(`Nie udało się wysłać: ${e.message}`, true); } finally { test.disabled = false; }
    });
    off.addEventListener('click', () => confirmDialog({
      title: 'Wyłączyć pocztę?', text: 'Dane serwera poczty zostaną usunięte. Hasła znów będzie resetował tylko administrator.', label: 'Wyłącz',
      run: async () => { const n = await accounts.disableMail(); if (!signal.aborted) draw(n); },
    }));
    const form = h('form.stack-form', { testid: 'mail-form', novalidate: true }, host.el,
      h('div.form-field', h('label.label', { for: 'mail-security', text: 'Szyfrowanie' }), security), port.el, user.el, pass.el, from.el, site.el, result, h('div.actions-inline', save, test, off));
    bindForm(form, save, {
      check: () => [required(host, 'Wpisz adres serwera poczty.'), [port, !(Number.isInteger(Number(port.value)) && port.value >= 1 && port.value <= 65535) && 'Wpisz port od 1 do 65535.'],
        [pass, s.has_password && !pass.value && !same() && 'Wpisz hasło jeszcze raz, bo zmieniły się dane serwera.'], validEmail(from), [site, !/^https?:\/\/[^\s/]+/i.test(site.value.trim()) && 'Wpisz adres zaczynający się od http:// lub https://.']],
      send: async () => {
        const n = await accounts.saveMail({ enabled: true, host: host.value.trim(), port: Number(port.value), security: security.value, username: user.value.trim(), from_address: from.value.trim(), site_url: site.value.trim(), ...(pass.value ? { password: pass.value } : {}) });
        if (signal.aborted) return;
        toast('Zapisano. Wyślij próbną wiadomość, żeby sprawdzić ustawienia.', { type: 'ok', timeout: 6000 });
        draw(n);
      },
      onError: (e) => { stop(e); return null; },
    });
    body.replaceChildren(h('p.note', { testid: 'mail-status' }, icon(s.enabled ? 'check' : 'info'), h('span', { text: s.enabled ? 'Poczta jest włączona. Przy logowaniu działa „Nie pamiętam hasła”.' : 'Poczta jest wyłączona. Nowe hasło można ustawić tylko linkiem od administratora.' })), form);
  }

  accounts.mailSettings(signal).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => {
    if (signal.aborted) return;
    stop(e);
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-mail' }, h('h2', { text: 'Poczta' }), h('p.muted', { text: 'Pozwala użytkownikom samodzielnie odzyskać hasło, a administratorom dostawać powiadomienia o problemach z serwerem.' }), body);
}
