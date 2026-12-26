// Ustawienia → Konto: rejestracja i lista kont (tylko administrator).
import { accounts } from '../accounts-api.js';
import { h, debounce, plural, fmtDate } from '../util.js';
import { avatar } from '../components/avatar.js';
import { emptyState } from '../components/ui.js';
import { openModal } from '../components/modal.js';
import { confirmDialog } from '../components/lists.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';

const PAGE = 50;

/** Schowek przez navigator.clipboard działa tylko po HTTPS, a Melodex zwykle stoi w sieci domowej po HTTP. */
async function copy(input) {
  input.select();
  try { await navigator.clipboard.writeText(input.value); return true; } catch { return document.execCommand('copy'); }
}

export function usersSettings(signal, onExpired) {
  const list = h('ul.user-list', { testid: 'users-list' });
  const count = h('p.muted', { testid: 'users-count', role: 'status' });
  const more = h('button.btn', { type: 'button', testid: 'users-more', text: 'Pokaż więcej', hidden: true });
  const search = h('input.field', { type: 'search', id: 'users-search', testid: 'users-search', placeholder: 'Nazwa lub e-mail', autocomplete: 'off' });
  let items = [], seq = 0;

  const failed = (e, prefix) => { if (e.status === 401) onExpired(); else toastError(e, prefix); };

  async function load(append = false) {
    const my = ++seq;
    try {
      const r = await accounts.users({ q: search.value.trim(), limit: PAGE, offset: append ? items.length : 0 }, signal);
      if (my !== seq) return; // nowsze wyszukiwanie jest już w drodze
      items = append ? [...items, ...r.items] : r.items;
      count.textContent = plural(r.total, 'konto', 'konta', 'kont');
      more.hidden = items.length >= r.total;
      list.replaceChildren(...(items.length ? items.map(row) : [h('li', emptyState('user', 'Brak kont', 'Nic nie pasuje do wyszukiwania.'))]));
    } catch (e) { if (my === seq) failed(e, 'Nie udało się wczytać kont'); }
  }

  function row(u) {
    const manage = h('button.btn.sm', { type: 'button', testid: 'user-manage', text: 'Zarządzaj', 'aria-label': `Zarządzaj kontem: ${u.name}`, on: { click: () => manageDialog(u) } });
    return h('li.user-row', { testid: 'user-row', class: u.blocked ? 'blocked' : '' }, avatar(u),
      h('div.t-text', h('span.t-title', { text: u.name }), h('div.t-sub', { text: `${u.email} · od ${fmtDate(u.created_at)}` })),
      u.role === 'admin' ? h('span.badge', { text: 'Administrator' }) : null, u.role !== 'admin' && u.can_download ? h('span.badge', { text: 'Pełne utwory' }) : null, u.blocked ? h('span.badge.warn', { text: 'Zablokowane' }) : null, manage);
  }

  function manageDialog(u) {
    const self = u.id === session.user.id;
    const err = h('p.field-error', { role: 'alert', testid: 'user-error' });
    const linkBox = h('div.reset-link', { hidden: true });
    const act = (label, testid, run, cls = '') => {
      const b = h(`button.btn${cls}`, { type: 'button', testid, text: label });
      b.addEventListener('click', async () => {
        b.disabled = true;
        err.textContent = '';
        try { await run(); } catch (e) {
          if (e.status === 401) { m.close(); onExpired(); } else err.textContent = e.message;
        } finally { b.disabled = false; }
      });
      return b;
    };
    const change = (d, msg) => async () => {
      await accounts.updateUser(u.id, d);
      m.close();
      toast(msg, { type: 'ok' });
      await load();
    };
    const reset = act('Utwórz link do nowego hasła', 'user-reset', async () => {
      const r = await accounts.resetLink(u.id);
      const url = `${location.origin}${location.pathname}${location.search}${r.path}`;
      const input = h('input.field', { type: 'text', readOnly: true, value: url, 'aria-label': 'Link do ustawienia hasła', testid: 'reset-url' });
      const btn = h('button.btn', { type: 'button', testid: 'reset-copy', text: 'Kopiuj' });
      btn.addEventListener('click', async () => { btn.textContent = (await copy(input)) ? 'Skopiowano' : 'Zaznaczono, użyj Ctrl+C'; });
      linkBox.replaceChildren(input, btn, h('p.hint', { text: `Przekaż go tylko tej osobie. Działa raz, do ${fmtDate(r.expires_at, true)}.` }));
      linkBox.hidden = false;
    });
    const m = openModal({
      title: u.name, testid: 'user-dialog',
      body: [h('p.muted.dialog-what', { text: u.email }), err, h('div.user-actions', reset, linkBox,
        // Własnego konta administrator nie odetnie sobie przypadkiem jednym kliknięciem.
        self ? h('p.muted', { text: 'To Twoje konto. Rolę, blokadę i usunięcie może zmienić inny administrator.' }) : [
          u.role === 'admin' ? act('Odbierz rolę administratora', 'user-role', change({ role: 'user' }, `${u.name}: odebrano rolę administratora`))
            : act('Nadaj rolę administratora', 'user-role', change({ role: 'admin' }, `${u.name}: nadano rolę administratora`)),
          u.role === 'admin' ? null : u.can_download ? act('Zabierz dostęp do pełnych utworów', 'user-download', change({ can_download: false }, `${u.name}: tylko demo`))
            : act('Pozwól słuchać i pobierać pełne utwory', 'user-download', change({ can_download: true }, `${u.name}: pełny dostęp`)),
          u.blocked ? act('Odblokuj konto', 'user-block', change({ blocked: false }, `${u.name}: konto odblokowane`))
            : act('Zablokuj konto', 'user-block', change({ blocked: true }, `${u.name}: konto zablokowane`)),
          act('Usuń konto', 'user-delete', async () => {
            m.close();
            confirmDialog({
              title: 'Usunąć konto?', text: `Konto „${u.name}” zniknie na stałe razem z ulubionymi i listami.`, label: 'Usuń konto',
              run: async () => { await accounts.deleteUser(u.id); toast(`Usunięto konto „${u.name}”`, { type: 'ok' }); await load(); },
            });
          }, '.danger'),
        ])],
    });
  }

  const reg = h('input', { type: 'checkbox', id: 'accounts-registration', testid: 'accounts-registration', disabled: true });
  accounts.settings().then((s) => { reg.checked = s.registration; reg.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień kont'));
  reg.addEventListener('change', async () => {
    reg.disabled = true;
    try {
      session.registration = (await accounts.saveSettings({ registration: reg.checked })).registration;
      toast(session.registration ? 'Zakładanie kont włączone' : 'Zakładanie kont wyłączone', { type: 'ok' });
    } catch (e) { reg.checked = !reg.checked; failed(e, 'Nie udało się zapisać'); } finally { reg.disabled = false; }
  });

  search.addEventListener('input', debounce(() => load(), 250));
  more.addEventListener('click', () => load(true));
  load();
  return h('section.card-panel', { testid: 'settings-users' },
    h('h2', { text: 'Użytkownicy' }),
    h('label.check-row', reg, h('span', h('b', { text: 'Każdy może założyć konto' }), h('span.muted', { text: 'Po wyłączeniu istniejące konta działają dalej.' }))),
    h('label.label', { for: 'users-search', text: 'Szukaj konta' }), search, count, list, more);
}
