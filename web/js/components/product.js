// Sklep: kafel produktu, przycisk zakupu/pobrania (CTA), odsłuch pojedynczego utworu, kafel kategorii.
// Odsłuch: jeden wspólny <audio> (player.js) — start innego utworu zatrzymuje poprzedni. Bez kolejki.
import { api } from '../api.js';
import { h, fmtTime, fmtSize, nTracks, artistHref } from '../util.js';
import { icon, setIcon } from './icons.js';
import { trackCover, cover, applyGradient } from './cover.js';
import { onDownloadClick } from './actions.js';
import { ratingBadge } from './rating.js';
import { trackActions } from './track-actions.js';
import { selectable } from './select.js';
import { hiddenBadge } from './visibility.js';
import { contentTile } from './content-mark.js';
import { downloadLock, demoBadge } from './access.js';
import { session } from '../session.js';
import { playsDemo } from '../demo.js';
import { holds, isArranged, player } from '../player.js';
import { previewOf, isPreview } from '../demo.js';

// ---------- odsłuch ----------
/** Klucz odtwarzania: oryginał = id, wersja w innej tonacji = „id@n”. */
export const keyOf = (t) => (t && (t._key || String(t.id))) || '';
export const isCurrent = (t) => !!player.current && keyOf(player.current) === keyOf(t);

export function togglePreview(t) {
  if (isCurrent(t)) { player.toggle(); return; }
  // Inna wersja tego samego utworu (tonacja, wokal, mikser) gra dalej od tej samej chwili.
  const same = holds(t) && !isArranged(t) && !player.demo && !playsDemo(t);
  player.playTrack(t, same ? player.position : 0);
}

/** Przycisk ▶/⏸ dla utworu; stan aktualizuje się sam (syncPlayState). */
export function playButton(t, { cls = 'play-btn', testid = 'card-play', label } = {}) {
  const name = label || `${t.artist} – ${t.title}`;
  const b = h(`button.${cls}`, { type: 'button', testid, dataset: { playKey: keyOf(t), playName: `${isPreview(t) ? ' demo' : ''}: ${name}` } }, icon('play'));
  b.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); togglePreview(t); });
  paintButton(b);
  return b;
}

function paintButton(b) {
  const on = !!player.current && keyOf(player.current) === b.dataset.playKey;
  const playing = on && player.active;
  setIcon(b, playing ? 'pause' : 'play');
  b.setAttribute('aria-label', `${playing ? 'Wstrzymaj' : 'Odsłuchaj'}${b.dataset.playName}`);
  b.setAttribute('aria-pressed', playing ? 'true' : 'false');
  b.classList.toggle('buffering', on && (player.preparing || (!player.audio.paused && player.audio.readyState < 3)));
}

/** Jedno miejsce synchronizacji: przyciski, kafle i paski postępu w całym dokumencie. */
export function syncPlayState() {
  const cur = player.current ? keyOf(player.current) : null;
  for (const b of document.querySelectorAll('button[data-play-key]')) paintButton(b);
  for (const el of document.querySelectorAll('[data-card-key]')) {
    const on = el.dataset.cardKey === cur;
    el.classList.toggle('is-current', on);
    el.classList.toggle('is-playing', on && player.playing);
  }
  document.body.classList.toggle('is-playing', player.playing);
  syncProgress();
}

function syncProgress() {
  const cur = player.current ? keyOf(player.current) : null;
  const d = player.duration;
  const pct = cur && d ? Math.min(100, (player.time / d) * 100) : 0;
  for (const el of document.querySelectorAll('[data-prog-key]')) {
    el.style.setProperty('--prog', `${el.dataset.progKey === cur ? pct : 0}%`);
  }
}

player.addEventListener('track', syncPlayState);
player.addEventListener('state', syncPlayState);
player.addEventListener('time', syncProgress);

// ---------- CTA (dziś „Pobierz”, w przyszłości „Kup · cena”) ----------
/**
 * Osobny komponent, żeby zamiana na zakup nie wymagała zmian w kaflach i na stronie produktu.
 * t: utwór (albo wersja w innej tonacji z własnym download_url).
 */
export function ctaButton(t, { size = 'sm', label = 'Pobierz', detail = null, testid = 'card-cta' } = {}) {
  if (!session.canDownload) return downloadLock();
  const a = h(`a.btn.primary.cta.${size}`, {
    href: t.download_url, download: '', rel: 'nofollow', testid,
    'aria-label': `${label}: ${t.artist} – ${t.title}${detail ? ` (${detail})` : ''}`,
  }, icon('download'), h('span', { text: label }), detail ? h('small.cta-detail', { text: detail }) : null);
  a.addEventListener('click', (e) => onDownloadClick(e, t));
  return a;
}

// ---------- jakość ----------
const LOSSLESS = new Set(['flac', 'wav', 'alac', 'aiff']);
export function quality(t) {
  const fmt = (t.format || '').toLowerCase();
  if (LOSSLESS.has(fmt)) return { text: fmt.toUpperCase(), hifi: true };
  if (t.bitrate) return { text: `${t.bitrate} kb/s`, hifi: t.bitrate >= 256 };
  return { text: fmt ? fmt.toUpperCase() : '—', hifi: false };
}
export const qualityBadge = (t) => {
  const q = quality(t);
  return h('span.qbadge', { class: q.hifi ? 'hifi' : '', title: q.hifi ? 'Wysoka jakość' : 'Jakość pliku', text: q.hifi && !LOSSLESS.has((t.format || '').toLowerCase()) ? `Hi-Fi · ${q.text}` : q.text });
};

export const productHref = (t) => `#/t/${t.id}`;

// ---------- kafel produktu ----------
/** Kafel: okładka z ▶ (odsłuch), tytuł (link do strony produktu — rozciągnięty na cały kafel), wykonawca, jakość, CTA. */
export function productCard(t, { note = null } = {}) {
  const heard = previewOf(t), key = keyOf(heard);
  const card = h('article.product', { testid: 'product-card', dataset: { cardKey: key, trackId: String(t.id) } },
    h('div.pc-cover', trackCover(t, 300),
      playButton(heard, { cls: 'play-btn.pc-play' }),
      trackActions(t),
      h('div.pc-prog', { dataset: { progKey: key }, 'aria-hidden': 'true' }),
      h('span.eq.pc-eq', { 'aria-hidden': 'true' }, h('i'), h('i'), h('i'))),
    h('div.pc-body',
      h('a.pc-title', { href: productHref(t), text: t.title, title: t.title, testid: 'product-link' }),
      h('a.pc-artist', { href: artistHref(t), text: t.artist, title: t.artist }),
      hiddenBadge(t),
      contentTile(t),
      note ? h('div.pc-note', note) : null,
      t.match ? matchNote(t.match) : null,
      h('div.pc-foot',
        h('div.pc-meta', h('span', { text: fmtTime(t.duration) }), session.canDownload ? qualityBadge(t) : demoBadge(), ratingBadge(t)),
        ctaButton(t))));
  card.classList.toggle('is-hidden', !!t.hidden);
  if (isCurrent(heard)) { card.classList.add('is-current'); if (player.playing) card.classList.add('is-playing'); }
  return selectable(card, t);
}

/** „W tekście: …fragment…”: trafienie jest w tekście piosenki, tytuł sam by go nie wyjaśnił. */
const matchNote = (m) => h('p.pc-match', { testid: 'card-match' }, h('b', { text: 'W tekście: ' }), m.snippet.map((p) => (p.hit ? h('mark', { text: p.t }) : p.t)));

export const productGrid = (tracks, opts) => h('div.pgrid', tracks.map((t) => productCard(t, opts)));
export const productShelf = (tracks, opts) => h('div.pshelf', tracks.map((t) => productCard(t, opts)));

/** Siatka doładowująca się przy przewijaniu. */
export function appendProducts(grid, tracks, opts) {
  const frag = document.createDocumentFragment();
  for (const t of tracks) frag.append(productCard(t, opts));
  grid.append(frag);
}

// ---------- kafel kategorii ----------
const KIND_LABEL = { featured: 'Polecane', collection: 'Kolekcja', genre: 'Gatunek', decade: 'Dekada', label: 'Etykieta' };
const FEATURED_ICON = { new: 'clock', popular: 'download', remix: 'refresh', extended: 'expand', sets: 'wave', hifi: 'bars' };
export const kindLabel = (k) => KIND_LABEL[k] || 'Kategoria';
export const categoryHref = (c) => `#/c/${encodeURIComponent(typeof c === 'string' ? c : c.id)}`;
export const categoryIcon = (c) => FEATURED_ICON[c.id] || (c.kind === 'collection' ? 'folder' : c.kind === 'label' ? 'tag' : c.kind === 'decade' ? 'clock' : 'note');

export function categoryTile(c) {
  const ids = (c.cover_ids || []).slice(0, 3);
  const art = ids.length
    ? h('div.ct-art', ids.map((id) => h('div.ct-cover', cover({ url: api.trackCoverUrl(id), size: 300, seed: c.id }))))
    : h('div.ct-art.ct-icon', icon(categoryIcon(c)));
  const tile = h('a.cat-tile', { href: categoryHref(c), testid: 'category-tile', dataset: { categoryId: c.id }, 'aria-label': `${c.name}: ${nTracks(c.track_count)}` },
    h('div.ct-text', h('span.ct-name', { text: c.name }), h('span.ct-count', { text: nTracks(c.track_count) })),
    art);
  applyGradient(tile, c.id);
  return tile;
}

// ---------- szczegóły techniczne ----------
/** Dopełnia qualityBadge(): bez powtarzania tego, co już jest na odznace. */
export function techLine(t) {
  const lossless = LOSSLESS.has((t.format || '').toLowerCase());
  return [
    lossless ? null : (t.format || '').toUpperCase(),
    lossless && t.bitrate ? `${t.bitrate} kb/s` : null,
    t.sample_rate ? `${(t.sample_rate / 1000).toLocaleString('pl-PL')} kHz` : null,
    t.size ? fmtSize(t.size) : null,
  ].filter(Boolean).join(' · ');
}

// ---------- tonacja ----------
export function semitoneLabel(n) {
  if (!n) return 'Oryginał';
  const a = Math.abs(n);
  const w = a === 1 ? 'półton' : a >= 2 && a <= 4 ? 'półtony' : 'półtonów';
  return `${n > 0 ? '+' : '−'}${a} ${w}`;
}
