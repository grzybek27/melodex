// Zakładka „Dla Ciebie”: polecane, nowe utwory obserwowanych i lista obserwowanych wykonawców.
import { accounts } from '../accounts-api.js';
import { h, nTracks, artistHref, plural } from '../util.js';
import { artistCover } from '../components/cover.js';
import { emptyState, section } from '../components/ui.js';
import { productCard, productGrid, productShelf } from '../components/product.js';
import { followButton } from '../components/follow.js';
import { toastError } from '../components/toast.js';
import { session } from '../session.js';

export const WHY = { artist: (n) => `Bo słuchasz: ${n}`, genre: (n) => `Bo lubisz: ${n}`, chosen: (n) => `Twój gatunek: ${n}`, similar: (n) => `Brzmi podobnie do: ${n}`, popular: () => 'Popularne w bibliotece' };
const NEW = 12;

export async function forYou(body, signal) {
  const can = (f) => session.features.has(f);
  const none = { items: [], total: 0 };
  const [rec, fresh, following] = await Promise.all([
    can('recommend') ? accounts.recommended(24, signal) : none,
    can('follow') ? accounts.newFromFollowed({ limit: NEW }, signal) : none,
    can('follow') ? accounts.following(signal) : none,
  ]);

  if (fresh.items.length) body.append(newTracks(fresh, signal));
  if (rec.items.length) {
    const onlyPopular = rec.items.every((r) => r.reason.kind === 'popular');
    body.append(section(onlyPopular ? 'Na dobry początek' : 'Polecane dla Ciebie', h('div.pgrid', rec.items.map((r) => productCard(r.track, { note: WHY[r.reason.kind]?.(r.reason.name) }))), { testid: 'recommended' }));
    if (onlyPopular) body.querySelector('[data-testid="recommended"] .section-head').after(h('p.muted.section-note', { text: 'Dodaj kilka ulubionych i posłuchaj paru utworów, a pokażemy coś bliżej Twojego gustu.' }, can('prefs') ? [' Możesz też od razu ', h('a', { href: '#/me/personalizacja', testid: 'foryou-genres', text: 'wybrać ulubione gatunki' }), '.'] : null));
  } else if (can('recommend')) body.append(emptyState('heart', 'Nie mamy jeszcze czego polecić', 'Dodaj kilka utworów do ulubionych, a coś dobierzemy.'));

  if (can('follow')) {
    body.append(section('Obserwowani wykonawcy', following.items.length ? h('ul.follow-list', following.items.map(row))
      : h('p.muted', { testid: 'following-empty' }, 'Nikogo jeszcze nie obserwujesz. Przycisk „Obserwuj” znajdziesz na stronie ', h('a', { href: '#/artists', text: 'wykonawcy' }), '.'), { testid: 'following' }));
    if (following.items.some((a) => a.new_count)) accounts.followingSeen().then(() => session.seenNews('followed')).catch(() => {}); // liczniki „nowe” zerują się po obejrzeniu
  }
}

function newTracks(first, signal) {
  const all = h('button.btn', { type: 'button', testid: 'new-all', text: `Pokaż wszystkie (${first.total})`, hidden: first.total <= first.items.length });
  const host = h('div', productShelf(first.items));
  all.addEventListener('click', async () => {
    all.disabled = true;
    try {
      host.replaceChildren(productGrid((await accounts.newFromFollowed({ limit: 200 }, signal)).items));
      all.hidden = true;
    } catch (e) { all.disabled = false; toastError(e, 'Nie udało się wczytać'); }
  });
  return section('Nowe od obserwowanych', [host, all], { testid: 'new-followed' });
}

const row = (a) => h('li.follow-row', { testid: 'follow-row' },
  h('a.follow-who', { href: artistHref(a.artist) }, artistCover({ name: a.artist, cover_track_id: a.cover_track_ids[0] }, 64),
    h('span.t-text', h('span.t-title', { text: a.artist }), h('span.t-sub', { text: nTracks(a.track_count) }))),
  a.new_count ? h('span.badge.new', { testid: 'new-count', text: plural(a.new_count, 'nowy', 'nowe', 'nowych') }) : null,
  followButton(a.artist, '.sm'));
