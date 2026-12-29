// Ustawienia → Zgłoszenia → „Nagłośnienie”: połączenie z panelem odtwarzacza Spotify, który gra z głośników podłączonych do serwera.
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { SPEAKER_CHANGED } from '../components/speaker-queue.js';
import { speakerStatus } from '../components/speaker-status.js';

export function speakerSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  let link = null;
  const changed = (s) => { if (signal.aborted) return; draw(s); dispatchEvent(new Event(SPEAKER_CHANGED)); };

  function draw(s) {
    const url = field('speaker-url', 'Adres panelu odtwarzacza', { type: 'url', inputmode: 'url', placeholder: 'http://192.168.1.20:8080', autocomplete: 'off', maxlength: 500, value: s.url || '', hint: 'Ten sam, pod którym otwierasz panel „spotify-player” w przeglądarce.' });
    const user = field('speaker-user', 'Login do panelu', { autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', maxlength: 32, value: s.username || '' });
    const pass = field('speaker-password', 'Hasło do panelu', { type: 'password', autocomplete: 'new-password', maxlength: 200, placeholder: s.has_password ? 'Bez zmian, wpisz tylko nowe' : '', hint: 'Panel wymaga zwykłego hasła, więc Melodex zapisuje je w swojej bazie. Nie używaj tu hasła z innego miejsca.' });
    // Zapisanego hasła nie wysyłamy pod nowy adres ani na inne konto bez ponownego wpisania.
    const same = () => s.has_password && url.value.trim().replace(/\/+$/, '') === s.url && user.value.trim() === s.username;
    const save = h('button.btn.primary', { type: 'submit', testid: 'speaker-save' }, icon('check'), s.url ? 'Zapisz i sprawdź' : 'Połącz');
    const off = h('button.btn.ghost', { type: 'button', testid: 'speaker-off', hidden: !s.url, text: 'Odłącz' });
    off.addEventListener('click', () => confirmDialog({
      title: 'Odłączyć nagłośnienie?', text: 'Muzyka ze zgłoszeń ucichnie, a adres i dane logowania zostaną usunięte. Odsłuch będzie działał tylko w przeglądarce.', label: 'Odłącz',
      run: async () => changed(await accounts.disconnectSpeaker()),
    }));
    const form = h('form.stack-form', { testid: 'speaker-form', novalidate: true }, url.el, user.el, pass.el, h('div.actions-inline', save, off));
    bindForm(form, save, {
      check: () => [[url, !/^https?:\/\/[^\s/]+/i.test(url.value.trim()) && 'Wpisz adres zaczynający się od http:// lub https://.'], required(user, 'Wpisz login.'), [pass, !pass.value && !same() && 'Wpisz hasło.']],
      send: async () => {
        const n = await accounts.saveSpeaker({ url: url.value.trim(), username: user.value.trim(), ...(pass.value ? { password: pass.value } : {}) });
        toast('Nagłośnienie połączone', { type: 'ok' });
        changed(n);
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return null; },
    });
    link?.close();
    link = s.url ? speakerStatus(signal) : null;
    body.replaceChildren(link?.el || '', s.url ? h('p.muted', { testid: 'speaker-at', text: `Adres: ${s.url}. Odsłuch włączysz przy liście zgłoszeń.` }) : '', form);
  }

  accounts.speakerSettings(signal).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-speaker' }, h('h2', { text: 'Nagłośnienie' }),
    h('p.muted', { text: 'Połącz kontener „spotify-player”, a zgłoszenia ze Spotify zagrają z głośników podłączonych do serwera. Włączyć i wyłączyć je może każdy, kto zajmuje się zgłoszeniami.' }), body);
}
