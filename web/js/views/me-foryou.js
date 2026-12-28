// Zakładka „Dla Ciebie”: nowe utwory obserwowanych wykonawców, wszystko, co ta osoba obserwuje, i polecane.
import { accounts } from '../accounts-api.js';
import { h, nTracks, artistHref, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { artistCover, applyGradient } from '../components/cover.js';
import { emptyState, section } from '../components/ui.js';
import { productCard, productGrid, productShelf } from '../components/product.js';
import { followButton } from '../components/follow.js';
import { goneText, watchAllHref, watchButton, watchHref, watchIcon, watchName, watchType } from '../components/watch.js';
import { toastError } from '../components/toast.js';
import { session } from '../session.js';

export const WHY = { artist: (n) => `Bo słuchasz: ${n}`, genre: (n) => `Bo lubisz: ${n}`, chosen: (n) => `Twój gatunek: ${n}`, similar: (n) => `Brzmi podobnie do: ${n}`, popular: () => 'Popularne w bibliotece' };
const NEW = 12, ROWS = 5;

export async function forYou(body, signal) {
  const can = (f) => session.features.has(f);
  const none = { items: [], total: 0 };
  const off = (e) => { if (e.status !== 409) throw e; session.load().catch(() => {}); return null; }; // administrator wyłączył je przed chwilą: reszta zakładki działa dalej
  const [rec, fresh, following, watches] = await Promise.all([
    can('recommend') ? accounts.recommended(24, signal) : none,
    can('follow') ? accounts.newFromFollowed({ limit: NEW }, signal) : none,
    can('follow') ? accounts.following(signal) : none,
    can('watches') ? accounts.watches(signal).catch(off) : null,
  ]);
  if (watches) session.setWatches(watches.items); // przyciski mają się zgadzać z tą listą, także po zmianach na innym urządzeniu

  if (fresh.items.length) body.append(newTracks(fresh, signal));
  const mine = can('follow') || watches ? section('Obserwujesz', h('div.follow-groups', watches ? watchGroup(watches) : null, can('follow') ? artistGroup(following.items) : null), { testid: 'following' }) : null;
  const any = following.items.length || watches?.items.length; // puste nie zasłania polecanych
  if (mine && any) body.append(mine);
  if (rec.items.length) {
    const onlyPopular = rec.items.every((r) => r.reason.kind === 'popular');
    body.append(section(onlyPopular ? 'Na dobry początek' : 'Polecane dla Ciebie', h('div.pgrid', rec.items.map((r) => productCard(r.track, { note: WHY[r.reason.kind]?.(r.reason.name) }))), { testid: 'recommended' }));
    if (onlyPopular) body.querySelector('[data-testid="recommended"] .section-head').after(h('p.muted.section-note', { text: 'Dodaj kilka ulubionych i posłuchaj paru utworów, a pokażemy coś bliżej Twojego gustu.' }, can('prefs') ? [' Możesz też od razu ', h('a', { href: '#/me/personalizacja', testid: 'foryou-genres', text: 'wybrać ulubione gatunki' }), '.'] : null));
  } else if (can('recommend')) body.append(emptyState('heart', 'Nie mamy jeszcze czego polecić', 'Dodaj kilka utworów do ulubionych, a coś dobierzemy.'));
  if (mine && !any) body.append(mine);

  if (following.items.some((a) => a.new_count)) accounts.followingSeen().then(() => session.seenNews('followed')).catch(() => {}); // liczniki „nowe” zerują się po obejrzeniu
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
  return section('Nowe od obserwowanych wykonawców', [host, all], { testid: 'new-followed' });
}

/** Wykonawcy albo gatunki i wyszukiwania. Z długiej listy na początek widać kilka, żeby polecane nie uciekły na sam dół. */
function group(title, testid, rows, empty, extra = null) {
  const rest = rows.length > ROWS + 1 ? rows.splice(ROWS) : [];
  const list = h('ul.follow-list', { testid }, rows);
  const more = h('button.btn.sm', { type: 'button', testid: `${testid}-more`, hidden: !rest.length, text: `Pokaż wszystkie (${rows.length + rest.length})` });
  more.addEventListener('click', () => { list.append(...rest); more.hidden = true; rest[0].querySelector('a').focus(); });
  return h('div.follow-group', h('div.follow-head', h('h3', { text: title }), extra), rows.length ? list : h('p.muted', { testid: `${testid}-empty` }, empty), more);
}
const newBadge = (testid) => h('span.badge.new', { testid });
const setNew = (badge, n) => { badge.hidden = !n; badge.textContent = plural(n, 'nowy', 'nowe', 'nowych'); };

function artistGroup(items) {
  const rows = [...items].sort((a, b) => (b.new_count > 0) - (a.new_count > 0)).map((a) => {
    const badge = newBadge('new-count');
    setNew(badge, a.new_count);
    return h('li.follow-row', { testid: 'follow-row' }, h('a.follow-who', { href: artistHref(a.artist) }, artistCover({ name: a.artist, cover_track_id: a.cover_track_ids[0] }, 64),
      h('span.t-text', h('span.t-title', { text: a.artist }), h('span.t-sub', { text: nTracks(a.track_count) })), badge), followButton(a.artist, '.sm'));
  });
  return group('Wykonawcy', 'following-artists', rows, ['Nikogo jeszcze nie obserwujesz. Przycisk „Obserwuj” znajdziesz na stronie ', h('a', { href: '#/artists', text: 'wykonawcy' }), '.']);
}

function watchGroup({ items, until }) {
  const rows = items.map(watchRow);
  const seen = h('button.btn.sm.ghost', { type: 'button', testid: 'watch-seen', hidden: !items.some((w) => w.new), text: 'Oznacz jako obejrzane' });
  const list = [...rows];
  seen.addEventListener('click', async () => {
    seen.disabled = true;
    try {
      await accounts.watchesSeen({ until }); // do chwili, z której są te liczby: utwór dodany przed sekundą dalej będzie nowy
      list.forEach((r) => r.seen());
      seen.hidden = true;
      list[0].querySelector('a').focus();
      session.seenNews('watched');
    } catch (e) { seen.disabled = false; toastError(e, 'Nie udało się zapisać'); }
  });
  return group('Gatunki i wyszukiwania', 'watches', rows, ['Obserwuj gatunek, kolekcję albo wyszukiwanie, a damy znać, gdy pojawi się coś nowego. Przycisk jest na stronie ', h('a', { href: '#/genres', text: 'gatunku' }), ' i przy wynikach wyszukiwania.'], seen);
}

/** Wiersz prowadzi do nowych utworów, a gdy ich nie ma, do wszystkich pasujących. Po rezygnacji zostaje na miejscu, żeby dało się rozmyślić. */
function watchRow(first) {
  let w = first;
  const cover = h('div.cover.ph', icon(watchIcon(w))), title = h('span.t-title.wrap', { text: watchName(w) }), sub = h('span.t-sub'), badge = newBadge('watch-new');
  applyGradient(cover, w.category || w.q);
  const link = h('a.follow-who', { testid: 'watch-open' }, cover, h('span.t-text', title, sub), badge);
  const draw = (on = true) => {
    sub.textContent = w.gone ? goneText(w) : w.total ? `${watchType(w)}, ${nTracks(w.total)}` : 'Jeszcze nic nie pasuje. Damy znać, gdy się pojawi.';
    sub.classList.toggle('wrap', !w.total);
    setNew(badge, on ? w.new : 0);
    link.href = on && (w.new || w.gone) ? watchHref(w.id, w.seen) : watchAllHref(w);
  };
  const button = watchButton(() => w, { cls: '.sm', onChange: (saved) => { w = saved || w; draw(!!saved); } });
  draw();
  return Object.assign(h('li.follow-row', { testid: 'watch-row' }, link, button), { seen: () => { w = { ...w, new: 0 }; draw(); } });
}
