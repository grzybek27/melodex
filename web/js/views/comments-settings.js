// Ustawienia → Konto: włączanie komentarzy i zgłoszone komentarze. Zgłoszone ma też pomocnik.
import { accounts } from '../accounts-api.js';
import { h, plural } from '../util.js';
import { toast, toastError } from '../components/toast.js';
import { commentRow } from '../components/comments.js';
import { confirmDialog } from '../components/lists.js';
import { session } from '../session.js';

const PAGE = 20;

export function commentsSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const on = h('input', { type: 'checkbox', id: 'comments-enabled', testid: 'comments-enabled', disabled: true });
  on.addEventListener('change', async () => {
    on.disabled = true;
    try {
      on.checked = (await accounts.saveSettings({ comments: on.checked })).comments;
      if (on.checked) session.features.add('comments'); else session.features.delete('comments');
      toast(on.checked ? 'Komentarze włączone' : 'Komentarze wyłączone', { type: 'ok' });
    } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; }
  });

  accounts.settings().then((s) => { on.checked = s.comments; on.disabled = false; }).catch((e) => failed(e, 'Nie udało się wczytać ustawień komentarzy'));
  return h('section.card-panel', { testid: 'settings-comments' }, h('h2', { text: 'Komentarze' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól komentować utwory i publiczne listy' }), h('span.muted', { text: 'Po wyłączeniu komentarze znikają ze strony, ale nie są kasowane.' }))), reported(signal, failed));
}

/** Karta pomocnika. */
export const reportedDesk = (signal, failed, onChange) => h('section.card-panel', { testid: 'settings-comments' }, h('h2', { text: 'Zgłoszone komentarze' }),
  h('p.muted', { text: 'Klienci zgłosili je jako niewłaściwe. Każdy inny komentarz usuniesz w miejscu, w którym go widać.' }), reported(signal, failed, onChange));

function reported(signal, failed, onChange = () => {}) {
  const list = h('ul.comments', { testid: 'reported' }), count = h('p.muted', { testid: 'reported-count', role: 'status' });
  const more = h('button.btn', { type: 'button', testid: 'reported-more', text: 'Pokaż więcej', hidden: true });
  let items = [], total = 0;
  const draw = () => {
    count.textContent = total ? `Zgłoszone: ${total}` : 'Nie ma zgłoszonych komentarzy.';
    more.hidden = items.length >= total;
    list.replaceChildren(...items.map((c) => {
      const gone = () => { items = items.filter((x) => x.id !== c.id); total--; draw(); onChange(); };
      const t = c.target;
      return commentRow(c, [
        h('button.btn.sm', { type: 'button', testid: 'reported-delete', text: 'Usuń komentarz', on: { click: () => confirmDialog({
          title: 'Usunąć komentarz?', text: `Autor: ${c.author.name}. Nie da się tego cofnąć.`, label: 'Usuń', run: async () => { await accounts.deleteComment(c.id); gone(); } }) } }),
        h('button.btn.sm.ghost', { type: 'button', testid: 'reported-dismiss', text: 'Zostaw, jest w porządku', on: { click: async (e) => { e.target.disabled = true; try { await accounts.dismissReports(c.id); gone(); } catch (x) { e.target.disabled = false; failed(x, 'Nie udało się zapisać'); } } } }),
      ], h('p.muted', `${plural(c.reports, 'zgłoszenie', 'zgłoszenia', 'zgłoszeń')} · `, t.kind === 'track' ? 'utwór ' : 'lista ', !t.name ? 'niedostępny teraz w katalogu' : h('a', { href: t.kind === 'track' ? `#/t/${t.id}` : `#/shared/${t.share_token}`, text: t.name })));
    }));
  };
  const load = async () => {
    const r = await accounts.reportedComments({ limit: PAGE, offset: items.length }, signal);
    items = [...items, ...r.items.filter((c) => !items.some((x) => x.id === c.id))];
    total = r.total;
    draw();
  };
  more.addEventListener('click', () => load().catch((e) => failed(e, 'Nie udało się wczytać zgłoszeń')));
  load().catch((e) => failed(e, 'Nie udało się wczytać zgłoszeń'));
  return [count, list, more];
}
