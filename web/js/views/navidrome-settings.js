// Ustawienia → „Navidrome”: adres i konto serwera, stan pobierania gatunków i podobnych utworów (docs/KONTA.md).
import { api } from '../api.js';
import { h, fmtNum, fmtAgo } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';
import { createEta, withEta } from '../eta.js';

const POLL_MS = 2000;
const tile = (label, value, warn = false) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));

export function navidromeSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const status = h('div', { testid: 'navidrome-status', 'aria-live': 'polite' });
  const eta = createEta();
  let timer = 0, syncing = false;
  signal.addEventListener('abort', () => clearTimeout(timer));
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function drawStatus(s) {
    clearTimeout(timer);
    status.hidden = !s.url;
    if (!s.url) return;
    const st = s.state;
    const pct = st.total ? Math.min(100, Math.round((st.processed / st.total) * 100)) : null; // total 0 = jeszcze nieznany
    const left = eta(st.syncing && st.total ? st.processed / st.total : 0);
    if (syncing && !st.syncing) { api.invalidate(); if (!st.error) toast(`Pobrano gatunki dla ${fmtNum(st.matched)} utworów`, { type: 'ok' }); }
    syncing = st.syncing;
    const again = h('button.btn.sm', { type: 'button', testid: 'navidrome-sync', disabled: st.syncing }, icon('refresh'), 'Pobierz teraz');
    again.addEventListener('click', async () => { again.disabled = true; try { const n = await api.syncNavidrome(); if (!signal.aborted) drawStatus(n); } catch (e) { again.disabled = false; failed(e, 'Nie udało się pobrać gatunków'); } });
    status.replaceChildren(
      h('div.scan-summary', tile('Połączenie', st.error ? 'Błąd' : 'Działa', !!st.error), tile('Gatunki', fmtNum(st.genres)), tile('Dopasowane utwory', `${fmtNum(st.matched)} z ${fmtNum(st.tracks)}`),
        st.similar ? tile('Z podobnymi utworami', `${fmtNum(st.similar.linked)} z ${fmtNum(st.tracks)}`) : null),
      st.error ? h('p.field-error', { role: 'alert', testid: 'navidrome-error', text: st.error }) : '',
      st.syncing ? h('div', h('div.scan-text', { text: pct === null ? 'Pobieranie gatunków…' : withEta(`Pobieranie gatunków… ${pct}%`, left) }),
        h('div.progress', { class: pct === null ? 'indeterminate' : '', role: 'progressbar', 'aria-label': 'Postęp pobierania gatunków', ...(pct === null ? {} : { 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) }) },
          h('i', { style: { width: `${pct ?? 0}%` } })))
        : h('p.muted', { text: st.last_sync ? `Ostatnie pobranie ${fmtAgo(st.last_sync)}. Kolejne ruszy po każdym skanowaniu biblioteki.` : 'Gatunki nie były jeszcze pobierane.' }),
      st.similar === null && !st.syncing && !st.error ? h('p.hint', { testid: 'navidrome-similar-hint', text: 'Wtyczka AudioMuse-AI w Navidrome włącza w Melodexie sekcję „Podobnie brzmiące”, „Droga do…” w listach i trafniejsze polecane. Po jej zainstalowaniu wybierz „Pobierz teraz”.' }) : '',
      h('div.set-actions', again));
    if (st.syncing) timer = setTimeout(async () => { try { const n = await api.navidrome(signal); if (!signal.aborted) drawStatus(n); } catch (e) { failed(e, 'Nie udało się sprawdzić postępu'); } }, POLL_MS);
  }

  function draw(s) {
    const url = field('navidrome-url', 'Adres serwera', { type: 'url', inputmode: 'url', placeholder: 'http://192.168.1.10:4533', autocomplete: 'off', maxlength: 500, value: s.url || '', hint: 'Taki, pod jakim kontener Melodexa widzi Navidrome, a nie „localhost”.' });
    const user = field('navidrome-user', 'Użytkownik', { autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', maxlength: 100, value: s.username || '' });
    const pass = field('navidrome-password', 'Hasło', { type: 'password', autocomplete: 'new-password', maxlength: 200, placeholder: s.has_password ? 'Bez zmian, wpisz tylko nowe' : '', hint: 'Załóż w Navidrome osobne, zwykłe konto tylko dla Melodexa, bez uprawnień administratora. Samego hasła nie zapisujemy, tylko dane potrzebne do połączenia.' });
    // Zapisanego hasła nie wysyłamy pod nowy adres ani na inne konto bez ponownego wpisania.
    const same = () => s.has_password && url.value.trim() === s.url && user.value.trim() === s.username;
    const save = h('button.btn.primary', { type: 'submit', testid: 'navidrome-save' }, icon('check'), s.url ? 'Zapisz i sprawdź' : 'Połącz');
    const off = h('button.btn.ghost', { type: 'button', testid: 'navidrome-off', hidden: !s.url, text: 'Odłącz' });
    off.addEventListener('click', () => confirmDialog({
      title: 'Odłączyć Navidrome?', text: 'Adres i dane logowania zostaną usunięte, a gatunki znów będą pochodzić z plików.', label: 'Odłącz',
      run: async () => { const n = await api.disconnectNavidrome(); api.invalidate(); if (!signal.aborted) draw(n); },
    }));
    const form = h('form.stack-form', { testid: 'navidrome-form', novalidate: true }, url.el, user.el, pass.el, h('div.actions-inline', save, off));
    bindForm(form, save, {
      check: () => [[url, !/^https?:\/\/[^\s/]+/i.test(url.value.trim()) && 'Wpisz adres zaczynający się od http:// lub https://.'], required(user, 'Wpisz nazwę użytkownika.'), [pass, !pass.value && !same() && 'Wpisz hasło.']],
      send: async () => {
        const n = await api.saveNavidrome({ url: url.value.trim(), username: user.value.trim(), ...(pass.value ? { password: pass.value } : {}) });
        if (signal.aborted) return;
        toast('Połączono z Navidrome', { type: 'ok' });
        draw(n);
      },
      onError: (e) => { if (e.status === 401) onUnauthorized(); return null; },
    });
    drawStatus(s);
    body.replaceChildren(status, form);
  }

  api.navidrome(signal).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-navidrome' }, h('h2', { text: 'Navidrome' }),
    h('p.muted', { text: 'Melodex pobierze gatunki z Twojego serwera Navidrome i przypisze je do tych samych utworów. Utwory bez dopasowania zachowają gatunek z pliku. Jeśli Navidrome analizuje brzmienie, przy utworach pojawią się też podobne.' }), body);
}
