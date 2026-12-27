// Okno „Udostępnij”: kto widzi listę, link do niej i współtwórcy (tylko właściciel).
import { accounts } from '../accounts-api.js';
import { h } from '../util.js';
import { avatar } from './avatar.js';
import { openModal } from './modal.js';
import { spinner } from './ui.js';
import { copyField } from './copy-field.js';

export const VISIBILITY = {
  private: ['Prywatna', 'Widzisz ją tylko Ty i współtwórcy.'],
  link: ['Każdy, kto ma link', 'Nie trzeba mieć konta. Lista nie pojawia się nigdzie indziej.'],
  public: ['Publiczna', 'Jest na stronie „Publiczne listy” razem z Twoją nazwą.'],
};

export function shareDialog(list, { onClose }) {
  const err = h('p.field-error', { role: 'alert', testid: 'share-error' });
  const body = h('div.share', spinner('Wczytywanie…'));
  const m = openModal({ title: `Udostępnij: ${list.name}`, body: [body, err], testid: 'share-dialog', onClose: () => { closed = true; onClose(changed); } });
  let closed = false, changed = false;

  /** Zapis w toku blokuje całe okno, żeby odpowiedzi nie przyszły w innej kolejności niż kliknięcia. */
  async function run(send, focus) {
    err.textContent = '';
    body.inert = true;
    try {
      const s = await send();
      changed = true;
      if (!closed) { draw(s); body.inert = false; body.querySelector(`[data-testid="${focus}"]`)?.focus(); }
    } catch (e) { if (!closed) { err.textContent = e.message; if (last) draw(last); } } finally { body.inert = false; }
  }
  const button = (label, testid, send, focus = testid, cls = 'btn.sm') => h(`button.${cls}`, { type: 'button', testid, text: label, on: { click: () => run(send, focus) } });

  let last = null;
  function draw(s) {
    last = s;
    const radios = Object.entries(VISIBILITY).map(([v, [title, text]]) => {
      const r = h('input', { type: 'radio', name: 'visibility', value: v, testid: `visibility-${v}`, checked: s.visibility === v });
      r.addEventListener('change', () => run(() => accounts.setVisibility(list.id, v), `visibility-${v}`));
      return h('label.check-row', r, h('span', h('b', { text: title }), h('span.muted', { text: list.live && v === 'private' ? 'Widzisz ją tylko Ty.' : text })));
    });
    const members = s.members.map((u) => h('li.user-row', { testid: 'member-row' }, avatar(u), h('div.t-text', h('span.t-title', { text: u.name })),
      h('button.btn.sm', { type: 'button', testid: 'member-remove', text: 'Usuń', 'aria-label': `Usuń współtwórcę: ${u.name}`, on: { click: () => run(() => accounts.removeMember(list.id, u.id), s.invite_token ? 'invite-close' : 'invite-new') } })));
    body.replaceChildren(
      h('fieldset.plain', h('legend', { text: 'Kto może zobaczyć i odtworzyć listę' }), radios),
      s.visibility !== 'private' && s.share_token ? h('div.link-box', copyField(`#/shared/${s.share_token}`, { label: 'Link do listy', testid: 'share' }),
        button('Utwórz nowy link', 'share-renew', () => accounts.newShareLink(list.id)), h('p.hint', { text: 'Po utworzeniu nowego dotychczasowy link przestanie działać.' }))
        : s.share_token ? h('p.hint', { testid: 'share-paused', text: 'Link jest teraz wyłączony. Po ponownym udostępnieniu zadziała ten sam, także u osób, które już go mają. Żeby je odciąć, utwórz wtedy nowy link.' }) : '',
      ...(list.live ? [h('p.hint', { testid: 'share-live', text: 'Utwory dobierają się same, więc ta lista nie ma współtwórców. Warunków nikt poza Tobą nie widzi.' })] : [h('h3', { text: 'Współtwórcy' }),
      h('p.muted', { text: 'Mogą dodawać i usuwać utwory oraz zmieniać ich kolejność. Potrzebują konta.' }),
      members.length ? h('ul.user-list', members) : '',
      h('div.link-box', s.invite_token
        ? [copyField(`#/invite/${s.invite_token}`, { label: 'Link z zaproszeniem', testid: 'invite', hint: 'Dołączy każdy, kto go otworzy i ma konto. Wyłącz link, gdy wszyscy już dołączą.' }),
          button('Wyłącz link', 'invite-close', () => accounts.closeInvite(list.id), 'invite-new')]
        : button('Utwórz link z zaproszeniem', 'invite-new', () => accounts.newInvite(list.id), 'invite-url'))]));
  }

  accounts.listShare(list.id).then((s) => { if (!closed) { draw(s); body.querySelector('input:checked')?.focus(); } })
    .catch((e) => { if (!closed) { body.replaceChildren(); err.textContent = e.message; } });
  return m;
}
