// „Moja muzyka” → Dla Ciebie → jedno obserwowanie: właśnie te utwory, które doszły. ?od= (data z powiadomienia albo z listy) pokazuje je także po obejrzeniu.
import { accounts } from '../accounts-api.js';
import { h, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { productGrid } from '../components/product.js';
import { goneText, remember, watchAllHref, watchButton, watchHref, watchName, watchType } from '../components/watch.js';
import { firstLimit } from '../scroll.js';
import { PAGE, paged } from './browse.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';

const MAX = 200; // tyle oddaje serwer naraz
const back = () => h('a.btn.ghost.sm.back-konto', { href: '#/me/dla-ciebie', testid: 'watch-back' }, icon('chevronLeft'), 'Dla Ciebie');

export async function watched(body, signal, { id: opened, query }) {
  let id = opened;
  const from = query.get('od') || '', after = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(from) ? from : undefined;
  const load = (offset, limit = PAGE) => accounts.newInWatch(id, { after, limit, offset }, signal);
  let first;
  try { first = await load(0, Math.min(MAX, firstLimit(PAGE))); } catch (e) {
    if (e.status !== 404 && e.status !== 422) throw e;
    body.append(back(), emptyState('search', 'Nie obserwujesz już tego', 'To, co obserwujesz, znajdziesz w zakładce „Dla Ciebie”.'));
    return undefined;
  }
  const { watch: w, items, total } = first, name = watchName(w);
  setTitle(name);
  remember(w);
  const again = (saved) => { // zapisane od nowa („Cofnij”) ma inny numer, a dalsze strony i odświeżenie mają działać
    if (saved && !signal.aborted) { id = saved.id; history.replaceState(history.state, '', watchHref(id, after || w.seen)); }
  };
  const all = (cls = '') => h(`a${cls}`, { href: watchAllHref(w), testid: 'watch-all', text: `Zobacz wszystkie (${fmtNum(w.total)})` });
  body.append(back(), h('header.watch-head',
    h('div', h('div.watch-kind', { text: watchType(w) }), h('h2', { text: name })), watchButton(() => w, { onChange: again }),
    total ? h('p.muted', h('span', { testid: 'watch-count', text: plural(total, 'nowy utwór', 'nowe utwory', 'nowych utworów') }), w.total > total ? all() : null) : null));
  if (!total) {
    body.append(emptyState(w.gone ? 'clock' : 'check', w.gone ? 'Chwilowo nic tu nie ma' : 'Nie ma teraz nic nowego', w.gone ? goneText(w) : 'Damy znać, gdy pojawi się coś nowego.', w.total ? all('.btn') : null));
    return undefined;
  }
  if (w.new) accounts.watchesSeen({ id: w.id, until: items[0].added_at }).then(() => session.syncNews()).catch(() => {});
  const grid = productGrid(items), host = h('div', grid);
  body.append(host);
  return paged(host, grid, first, load);
}
