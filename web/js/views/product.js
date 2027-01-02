// Strona produktu: odsłuch z waveformem, pobranie, zmiana tonacji, inne wersje, więcej od wykonawcy, kolekcja.
import { fileButton } from '../components/file-tools.js';
import { api } from '../api.js';
import { h, fmtTime, artistHref, plural } from '../util.js';
import { icon, setIcon } from '../components/icons.js';
import { emptyState, section } from '../components/ui.js';
import {
  playButton, ctaButton, productGrid, productShelf, qualityBadge, techLine, categoryHref,
} from '../components/product.js';
import { trackActions } from '../components/track-actions.js';
import { trackCover, applyGradient } from '../components/cover.js';
import { soundsLike } from '../components/mix.js';
import { shareTrackButton } from '../components/share-track.js';
import { trackLinkButton } from '../components/track-link.js';
import { editTrackButton } from '../components/edit-track.js';
import { hiddenNote, visibilityButton } from '../components/visibility.js';
import { remember } from '../components/recent.js';
import { ratingPanel } from '../components/rating.js';
import { commentsSection } from '../components/comments.js';
import { demoPanel } from '../components/demo-panel.js';
import { practicePanel } from '../components/practice.js';
import { metronomePanel } from '../components/metronome-panel.js';
import { demoVersions } from '../components/demo-versions.js';
import { playsDemo, isPreview } from '../demo.js';
import { reportLink } from './me-messages.js';
import { mistakeButton } from '../components/report-mistake.js';
import { session } from '../session.js';
import { Waveform } from '../components/waveform.js';
import { createVisualizer } from '../visualizer.js';
import { holds, player } from '../player.js';
import { setTitle } from '../brand.js';
import { pitchPanel } from './pitch.js';
import { loadStemsPanel } from './stems.js';
import { loadInstrumentsPanel } from './instruments.js';
import { loadLyricsPanel } from './lyrics-asr.js';
import { bpmLine } from '../components/bpm.js';
import { contentLine } from '../components/content-mark.js';
import { loadContentPanel } from '../components/content-panel.js';
import { arrangePanel } from '../components/arrange-panel.js';
import { cleanPanel } from '../components/clean-panel.js';
import { matchingSection } from '../components/matching.js';
import { labelLinks, labelsButton } from '../components/labels.js';
import { shownSections } from '../track-page.js';

export async function productView(root, { params, signal }) {
  let t;
  try { t = await api.track(params.id, signal); } catch (e) {
    if (e.status !== 404 && e.status !== 422) throw e;
    root.append(emptyState('note', 'Nie ma takiego utworu', 'Mógł zostać usunięty z biblioteki.', h('a.btn', { href: '#/', text: 'Przeglądaj' })));
    return;
  }
  if (String(t.id) !== String(params.id)) history.replaceState(history.state, '', productHref(t)); // link prowadził do scalonej kopii
  remember(t.id);
  setTitle(`${t.title} · ${t.artist}`);

  const cleanups = [];
  const page = h('div.product-page', { testid: 'product-page', dataset: { trackId: String(t.id) } });
  root.append(page);

  // Miejsce na stronie mają tylko sekcje, których administrator nie ukrył, w jego kolejności; pozostałe nic nie wczytują.
  // Doładowują się obok siebie, a błąd jednej nie psuje reszty.
  const at = Object.fromEntries(shownSections(t.sections).map((id) => [id, h('div.product-part', { dataset: { part: id } })]));
  const fill = (id, allowed, draw) => { if (at[id] && allowed) draw(at[id]); };
  page.append(hero(t, bpmLine(t, signal, cleanups)), ...Object.values(at));

  const hears = session.canDownload || session.offers('demo');
  const versions = at.demo_versions ? demoVersions(t, signal, cleanups) : null;
  fill('listen', true, (el) => el.append(listen(t, signal, cleanups, () => versions?.show(playsDemo(t)))));
  fill('demo_versions', versions, (el) => el.append(versions.el));
  fill('clean', hears && ['clean', 'cleanmix'].some((f) => session.features.has(f)), (el) => el.append(cleanPanel(t, signal, cleanups)));
  fill('pitch', session.canDownload && session.offers('pitch'), (el) => el.append(pitchPanel(t, signal, cleanups)));
  fill('arrange', session.canDownload && session.features.has('arrange'), (el) => el.append(arrangePanel(t, signal, cleanups)));
  fill('stems', session.canDownload, async (el) => {
    await loadStemsPanel(el, t, signal, cleanups);
    if (session.features.has('instruments') && !signal.aborted) loadInstrumentsPanel(el, t, signal, cleanups);
  });
  fill('lyrics', session.isAdmin, (el) => loadLyricsPanel(el, t, signal, cleanups));
  fill('content', session.isAdmin && session.features.has('content'), (el) => loadContentPanel(el, t, signal));
  fill('comments', session.features.has('comments'), (el) => el.append(commentsSection({ track: t.id }, signal)));
  fill('versions', true, (el) => loadVersions(el, t, signal));
  fill('artist', true, (el) => loadArtist(el, t, signal));
  fill('matching', session.features.has('matching'), (el) => matchingSection(el, t, signal));
  fill('similar', true, (el) => loadSimilar(el, t, signal, cleanups));
  fill('collection', true, (el) => loadCollection(el, t, signal));

  return () => cleanups.forEach((fn) => fn());
}

function hero(t, bpm) {
  const facts = [t.album, t.year, t.genre].filter(Boolean).join(' · ');
  const actions = trackActions(t);
  actions.append(shareTrackButton(t));
  if (session.isAdmin) actions.append(trackLinkButton(t));
  const el = h('header.product-hero',
    h('div.ph-cover', trackCover(t, 600, { eager: true })),
    h('div.ph-info',
      h('h1', { text: t.title, testid: 'product-title' }),
      h('a.ph-artist', { href: artistHref(t), text: t.artist, testid: 'product-artist' }),
      facts ? h('div.ph-facts', { text: facts }) : null,
      labelLinks(t),
      hiddenNote(t),
      h('div.ph-tech', qualityBadge(t), h('span', { text: techLine(t) })),
      bpm,
      contentLine(t),
      session.features.has('ratings') ? ratingPanel(t) : null,
      h('div.ph-actions',
        playButton(t, { cls: 'play-btn.big', testid: 'product-play' }),
        ctaButton(t, { size: 'lg', testid: 'product-cta', detail: (t.format || '').toUpperCase() }), actions, session.isAdmin ? editTrackButton(t) : null, session.isAdmin ? labelsButton(t) : null, session.features.has('file_tools') ? fileButton(t) : null, session.isAdmin ? visibilityButton([t]) : null),
      h('div.ph-count.muted', { text: t.downloads ? `Pobrano ${plural(t.downloads, 'raz', 'razy', 'razy')}` : session.canDownload ? 'Jeszcze nikt nie pobrał — bądź pierwszy' : '' }),
      session.features.has('track-reports') ? mistakeButton(t, session.features.has('support') ? reportLink(t, 'Napisz do sklepu') : null) : session.features.has('support') ? reportLink(t) : null));
  applyGradient(el, t.artist);
  return el;
}

// ---------- odsłuch ----------
function listen(t, signal, cleanups, onMode) {
  const cur = h('span.p-time', { text: '0:00' });
  const dur = h('span.p-time', { text: fmtTime(t.duration) });
  const waveEl = h('div.wave.product-wave', {
    role: 'slider', tabindex: '0', testid: 'waveform', 'aria-label': 'Pozycja w utworze',
    'aria-valuemin': '0', 'aria-valuemax': String(Math.round(t.duration || 0)), 'aria-valuenow': '0',
  }, h('canvas'));
  const viz = h('canvas.product-viz', { 'aria-hidden': 'true', testid: 'visualizer' });

  // Waveform obsługuje oryginał i wersję w innej tonacji (ta sama długość).
  const mine = () => holds(t) && !isPreview(player.current); // demo puszczone z kafelka nie należy do tej strony
  let info = null; // {start, duration} fragmentu demo
  /** Demo ma własny czas, od początku fragmentu. O pasku decyduje to, co gra, a w ciszy wybór „Cały utwór | Demo”. */
  const asDemo = () => (mine() ? player.demo : playsDemo(t));
  const wave = new Waveform(waveEl, {
    onSeek: (sec) => {
      const at = Math.max(0, asDemo() ? sec - (info?.start || 0) : sec);
      if (mine()) player.seek(at); else player.playTrack(t, at);
    },
  });
  api.waveform(t.id).then((w) => wave.setPeaks(w.peaks)).catch(() => { /* zostaje zwykły pasek postępu */ });

  const mute = h('button.icon-btn', { type: 'button', testid: 'product-mute' }, icon('volume'));
  mute.addEventListener('click', () => player.toggleMute());
  const vol = h('input.range', { type: 'range', min: '0', max: '1', step: '0.01', 'aria-label': 'Głośność', testid: 'product-volume' });
  vol.addEventListener('input', () => player.setVolume(Number(vol.value)));

  const drawTime = () => {
    const on = mine();
    if (asDemo()) {
      wave.setTime(on && info ? info.start + player.time : 0, t.duration || 0);
      cur.textContent = fmtTime(on ? player.time : 0);
      dur.textContent = info ? fmtTime(info.duration) : '–:––';
      return;
    }
    const d = (on && player.duration) || t.duration || 0;
    wave.setTime(on ? player.time : 0, d);
    cur.textContent = fmtTime(on ? player.time : 0);
    dur.textContent = fmtTime(d);
  };
  const drawVolume = () => {
    const v = player.audio.muted ? 0 : player.audio.volume;
    vol.value = String(v);
    vol.style.setProperty('--p', `${v * 100}%`);
    setIcon(mute, v === 0 ? 'mute' : v < 0.5 ? 'volumeLow' : 'volume');
    mute.setAttribute('aria-label', player.audio.muted ? 'Włącz dźwięk' : 'Wycisz');
  };
  const vis = createVisualizer(viz, { mode: 'bars', bars: 72, fill: true });
  const onState = () => { if (mine()) vis.start(); else vis.stop(); drawTime(); };

  const subs = [['time', drawTime], ['track', onState], ['state', onState], ['volume', drawVolume]];
  subs.forEach(([ev, fn]) => player.addEventListener(ev, fn));
  cleanups.push(() => { subs.forEach(([ev, fn]) => player.removeEventListener(ev, fn)); vis.destroy(); });
  const demo = demoPanel(t, {
    position: () => (mine() ? player.time + (player.demo && info ? info.start : 0) : 0),
    onRange: (r, draft) => { if (!draft) info = r; wave.setRange(r); drawTime(); }, // podgląd nie zmienia granego fragmentu
    onMode: () => { drawTime(); tools?.refresh(); rhythm?.refresh(); onMode(); },
  });
  const tools = session.features.has('tempo') ? practicePanel(t, signal, { onLoop: (r) => wave.setLoop(r), hidden: () => playsDemo(t), saving: session.features.has('loops'), file: session.features.has('retempo') && session.canDownload }) : null;
  if (tools) cleanups.push(() => tools.destroy());
  const rhythm = session.features.has('metronome') ? metronomePanel(t, signal, { hidden: () => playsDemo(t) }) : null;
  if (rhythm) cleanups.push(() => rhythm.destroy());
  cleanups.push(() => demo.destroy());
  onState();
  drawVolume();

  return h('section.listen', { 'aria-label': 'Odsłuch' }, viz,
    h('div.listen-row', cur, waveEl, dur, h('div.listen-vol', mute, vol)), demo.el, tools?.el, rhythm?.el);
}

// ---------- sekcje dodatkowe ----------
const quiet = (fn) => async (...a) => { try { await fn(...a); } catch (e) { if (e.name !== 'AbortError') console.warn(e); } };

const loadVersions = quiet(async (host, t, signal) => {
  const { items } = await api.versions(t.id, signal);
  if (!items.length) return;
  const same = items.filter((x) => x.same_artist), other = items.filter((x) => !x.same_artist);
  const box = h('div', { testid: 'versions' });
  if (same.length) box.append(section('Inne wersje tego utworu', productGrid(same), { testid: 'versions-same' }));
  if (other.length) box.append(section('Inne wykonania i utwory o tym samym tytule', productGrid(other), { testid: 'versions-other' }));
  host.append(box);
});

const loadArtist = quiet(async (host, t, signal) => {
  const name = t.main_artist || t.artist;
  if (name === 'Nieznany wykonawca') return; // to nie jest jeden wykonawca
  const r = await api.tracks({ artist: name, limit: 13, sort: 'downloads', order: 'desc' }, signal);
  const list = r.items.filter((x) => x.id !== t.id).slice(0, 12);
  if (list.length) host.append(section(`Więcej od: ${name}`, productShelf(list), { href: artistHref(name), testid: 'more-artist' }));
});

/** Najpierw brzmienie; bez analizy w Navidrome albo gdy nie zna ona utworu: ten sam gatunek, inni wykonawcy, najwyżej dwa utwory od każdego; najbliższe rokiem wydania pierwsze. */
const loadSimilar = quiet(async (host, t, signal, cleanups) => {
  if (session.features.has('similar')) {
    const el = await soundsLike(t, signal, cleanups).catch((e) => { if (e.name === 'AbortError') throw e; return null; });
    if (el) { host.append(el); return; }
  }
  if (!t.genre) return;
  const r = await api.tracks({ genre: t.genre, limit: 200, sort: 'downloads', order: 'desc' }, signal);
  const who = (x) => x.main_artist || x.artist, seen = new Map([[who(t), 2]]);
  const far = (x) => (t.year && x.year ? Math.abs(t.year - x.year) : 100);
  const list = r.items.slice().sort((a, b) => far(a) - far(b)).filter((x) => {
    const n = seen.get(who(x)) || 0;
    seen.set(who(x), n + 1);
    return x.id !== t.id && n < 2;
  }).slice(0, 12);
  if (list.length > 1) host.append(section('Podobne utwory', productShelf(list), { href: categoryHref(`genre:${t.genre}`), testid: 'similar' }));
});

const loadCollection = quiet(async (host, t, signal) => {
  if (!t.collection) return;
  const r = await api.tracks({ category: t.collection.id, limit: 13 }, signal);
  const list = r.items.filter((x) => x.id !== t.id).slice(0, 12);
  if (list.length) host.append(section(`Z kolekcji: ${t.collection.name}`, productShelf(list), { href: categoryHref(t.collection), linkTestid: 'collection-link' }));
});
