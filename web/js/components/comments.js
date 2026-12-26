// Komentarze pod utworem i pod publiczną listą. Tekst trafia na stronę wyłącznie jako tekst.
import { accounts } from '../accounts-api.js';
import { h, fmtAgo, fmtDate, fmtNum, plural } from '../util.js';
import { avatar } from './avatar.js';
import { emptyState, spinner } from './ui.js';
import { field, bindForm, required } from './form.js';
import { confirmDialog } from './lists.js';
import { toast } from './toast.js';
import { loginHref, actionFailed } from './track-actions.js';
import { session } from '../session.js';

export const COMMENT_MAX = 1000;
const PAGE = 20;

/** Autor, data i treść. `actions` to przyciski pod tekstem. */
export const commentRow = (c, actions, extra = null) => h('li.comment', { testid: 'comment' }, avatar(c.author),
  h('div.comment-body', h('div.comment-head', h('b', { text: c.author.name }), h('time.muted', { datetime: c.created_at, title: fmtDate(c.created_at, true), text: fmtAgo(c.created_at) })),
    extra, h('p', { text: c.text }), h('div.comment-actions', actions)));

/** commentsSection({track: id} | {list: share_token}, signal) */
export function commentsSection(target, signal) {
  const list = h('ul.comments', { testid: 'comments' }), empty = h('div', spinner('Wczytywanie…'));
  const count = h('span.muted', { testid: 'comments-count' });
  const more = h('button.btn', { type: 'button', testid: 'comments-more', text: 'Pokaż starsze', hidden: true });
  let items = [], total = 0;

  const draw = () => {
    count.textContent = total ? fmtNum(total) : '';
    count.setAttribute('aria-label', plural(total, 'komentarz', 'komentarze', 'komentarzy'));
    list.replaceChildren(...items.map(row));
    more.hidden = items.length >= total;
    empty.replaceChildren(items.length ? '' : h('p.muted', { testid: 'comments-empty', text: 'Nie ma jeszcze komentarzy.' }));
  };

  function row(c) {
    const link = (label, testid, click) => h('button.link-btn', { type: 'button', testid, text: label, on: { click } });
    return commentRow(c, [
      c.can_delete ? link('Usuń', 'comment-delete', () => confirmDialog({
        title: 'Usunąć komentarz?', text: 'Nie da się tego cofnąć.', label: 'Usuń',
        run: async () => { await accounts.deleteComment(c.id); items = items.filter((x) => x.id !== c.id); total--; draw(); },
      })) : null,
      !session.user || c.author.id === session.user.id ? null : c.reported ? h('span.muted', { text: 'Zgłoszony administratorowi' })
        : link('Zgłoś', 'comment-report', async (e) => {
          e.target.disabled = true;
          try { await accounts.reportComment(c.id); c.reported = true; draw(); toast('Zgłoszono. Administrator to sprawdzi.', { type: 'ok' }); } catch (x) { e.target.disabled = false; actionFailed(x, 'Nie udało się zgłosić'); }
        }),
    ]);
  }

  async function load(append) {
    const r = await accounts.comments(target, { limit: PAGE, offset: append ? items.length : 0 }, signal);
    // Ktoś mógł w międzyczasie dodać komentarz, więc strony się przesuwają; ten sam nie może pokazać się dwa razy.
    items = append ? [...items, ...r.items.filter((c) => !items.some((x) => x.id === c.id))] : r.items;
    total = r.total;
    draw();
  }
  more.addEventListener('click', async () => {
    more.disabled = true;
    try { await load(true); } catch (e) { actionFailed(e, 'Nie udało się wczytać komentarzy'); } finally { more.disabled = false; }
  });

  function form() {
    if (!session.user) return h('p.muted', h('a', { href: loginHref(), testid: 'comments-login', text: 'Zaloguj się' }), ', żeby skomentować.');
    const text = field('comment-text', 'Twój komentarz', { multiline: true, maxlength: COMMENT_MAX });
    const btn = h('button.btn.primary', { type: 'submit', testid: 'comment-send', text: 'Dodaj komentarz' });
    const el = h('form.comment-form', { testid: 'comment-form', novalidate: true }, text.el, btn);
    bindForm(el, btn, {
      check: () => [required(text, 'Wpisz treść komentarza.')],
      send: async () => {
        items = [await accounts.addComment(target, text.value.trim()), ...items];
        total++;
        text.input.value = '';
        draw();
      },
      onError: (e) => { if (e.status === 401) actionFailed(e); return null; },
    });
    return el;
  }

  load(false).catch((e) => { if (e.name !== 'AbortError') empty.replaceChildren(emptyState('error', 'Nie udało się wczytać komentarzy', e.message)); });
  return h('section.section.comments-section', { testid: 'comments-section' }, h('div.section-head', h('h2', 'Komentarze ', count)), form(), empty, list, more);
}
