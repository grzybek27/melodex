import { initAccounts } from './accounts-api.js';

// Jedyny klient API (docs/API.md v1). Ten sam origin -> ścieżki względne.
// Tryb mock (?mock=1) podmienia fetch na js/mock.js; bez tego parametru mock nigdy się nie ładuje.

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const MOCK = new URLSearchParams(location.search).get('mock') === '1';
let mock = null;
export async function initApi() {
  if (MOCK) mock = await import('./mock.js');
}

export const ZIP_MAX = 200;

/** Rodzaje treści do wyciszenia jako dalszy ciąg adresu; pusty bez wyboru. */
const kindsQs = (kinds) => (kinds || []).map((k) => `&kinds=${k}`).join('');
/** Atrapa gra syntetyczny dźwięk, a prawdziwy adres zostawia po „#”, żeby testy widziały, co poszło do odtwarzacza. */
const played = (t, address) => (mock ? `${mock.mockStreamUrl(t)}#${address}` : address);

const doFetch = (url, opts) => (mock ? mock.mockFetch(url, opts) : fetch(url, opts));

/** Dla widoków z własnymi endpointami (np. lyrics-asr.js); reszta korzysta z `api`. */
export async function req(url, opts = {}) {
  let r;
  try {
    r = await doFetch(url, { credentials: 'same-origin', ...opts, headers: { Accept: 'application/json', ...(opts.headers || {}) } });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError(0, 'Brak połączenia z serwerem');
  }
  if (r.status === 403) window.dispatchEvent(new Event('melodex:forbidden')); // dostęp mógł się zmienić, patrz main.js
  if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
  if (r.status === 204) return null;
  const ct = r.headers.get('content-type') || '';
  return ct.includes('json') ? r.json() : null;
}

initAccounts(req, async (path, name) => {
  const r = await doFetch(path, { credentials: 'same-origin' });
  if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
  saveBlob(await r.blob(), name);
});

async function errorDetail(r) {
  try {
    const j = await r.json();
    if (typeof j.detail === 'string') return j.detail;
    if (Array.isArray(j.detail)) return j.detail.map((d) => d.msg || JSON.stringify(d)).join('; ');
  } catch { /* odpowiedź bez JSON */ }
  if (r.status >= 500) return `Błąd serwera (${r.status})`;
  return r.statusText || `Błąd ${r.status}`;
}

const qs = (p) => new URLSearchParams(Object.entries(p).filter(([, v]) => v != null && v !== '')).toString();
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

// Krótki cache dla rzadko zmieniających się list (unieważniany po skanie/zmianie ustawień).
const cache = new Map();
function cached(key, fn, ttl = 60_000) {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.t < ttl) return hit.p;
  const p = fn().catch((e) => { cache.delete(key); throw e; });
  cache.set(key, { t: Date.now(), p });
  return p;
}
const waveCache = new Map();

// Ostatnie wyszukiwania: powrót do tego, co przed chwilą było na ekranie (skasowana litera, „Wstecz”), nie pyta serwera.
const SEARCHES = 40, SEARCH_TTL = 60_000;
const searches = new Map(); // adres zapytania -> {t, data}
const recent = (url) => { const hit = searches.get(url); return hit && Date.now() - hit.t < SEARCH_TTL ? hit.data : null; };
async function search(url, signal) {
  const hit = recent(url);
  if (hit) return hit;
  const data = await req(url, { signal });
  searches.delete(url);
  searches.set(url, { t: Date.now(), data });
  if (searches.size > SEARCHES) searches.delete(searches.keys().next().value);
  return data;
}

export const api = {
  health: () => req('/api/health'),
  tracks: (params = {}, signal) => (params.q ? search(`/api/tracks?${qs(params)}`, signal) : req(`/api/tracks?${qs(params)}`, { signal })),
  /** Czy wynik wyszukiwania jest w pamięci (można pokazać od razu). */
  hasTracks: (params) => !!recent(`/api/tracks?${qs(params)}`),
  track: (id, signal) => req(`/api/tracks/${id}`, { signal }),
  categories: () => cached('categories', () => req('/api/categories')),
  /** Podsumowanie kategorii z najwyżej 500 utworów (`summarize(odpowiedź)`); w pamięci zostaje sam wynik. */
  categoryFacts: (category, summarize) => cached(`facts:${category}`, async () => summarize(await req(`/api/tracks?${qs({ category, limit: 500 })}`))),
  versions: (id, signal) => req(`/api/tracks/${id}/versions`, { signal }),
  similar: (id, limit, signal) => req(`/api/tracks/${id}/similar?limit=${limit}`, { signal }),
  matches: (id, limit, signal) => req(`/api/tracks/${id}/matches?limit=${limit}`, { signal }),
  path: (id, to, count, signal) => req(`/api/tracks/${id}/path?${qs({ to, count })}`, { signal }),
  /** Zmiana tonacji: POST zleca (200 gotowe z cache / 202 w toku / 429 kolejka pełna), GET odpytuje stan. */
  pitchStart: (id, semitones) => req(`/api/tracks/${id}/pitch`, json('POST', { semitones })),
  pitchStatus: (id, semitones, signal) => req(`/api/tracks/${id}/pitch/${semitones}`, { signal }),
  pitchList: (id, signal) => req(`/api/tracks/${id}/pitch`, { signal }),
  /** Rozpoznana tonacja: processing = odpytuj dalej. Zapis (administrator) poprawia ją dla wszystkich, null przywraca automat. */
  trackKey: (id, signal) => req(`/api/tracks/${id}/key`, { signal }),
  /** {status: ready | processing | splitting | no_stems | error, scale: {low, high} | null} */
  trackVoice: (id, signal) => req(`/api/tracks/${id}/voice`, { signal }),
  unsureKeys: (p, signal) => req(`/api/settings/keys?${qs(p)}`, { signal }),
  /** Duplikaty i jakość plików (administrator). `list`: duplicates | damaged | low. Sprawdzanie uszkodzeń trwa w tle. */
  qualitySummary: (below, signal) => req(`/api/settings/quality?${qs({ below })}`, { signal }),
  quality: (list, p, signal) => req(`/api/settings/quality/${list}?${qs(p)}`, { signal }),
  merges: (p, signal) => req(`/api/settings/merges?${qs(p)}`, { signal }),
  mergeTracks: (keep, copies) => req('/api/settings/merges', json('POST', { keep, copies })),
  mergeIdentical: () => req('/api/settings/merges/identical', json('POST', {})),
  splitTrack: (id) => req(`/api/settings/merges/${id}`, { method: 'DELETE' }),
  /** Etykiety (administrator). `changes`: [{label_id, add: [utwory], remove: [utwory]}]; odpowiedź podaje tylko to, co się zmieniło. */
  labels: (signal) => req('/api/settings/labels', { signal }),
  addLabel: (name) => req('/api/settings/labels', json('POST', { name })),
  renameLabel: (id, name) => req(`/api/settings/labels/${id}`, json('PATCH', { name })),
  removeLabel: (id) => req(`/api/settings/labels/${id}`, { method: 'DELETE' }),
  orderLabels: (ids) => req('/api/settings/labels/order', json('PUT', { ids })),
  labelsOf: (ids) => req('/api/labels/of', json('POST', { ids })),
  setLabels: (changes) => req('/api/labels/tracks', json('POST', { changes })),
  artistMerges: (signal) => req('/api/settings/artist-merges', { signal }),
  mergeArtists: (name, into) => req('/api/settings/artist-merges', json('POST', { name, into })),
  splitArtist: (key) => req(`/api/settings/artist-merges?${qs({ key })}`, { method: 'DELETE' }),
  qualityCheck: (signal) => req('/api/settings/quality/check', { signal }),
  qualityStart: (full) => req('/api/settings/quality/check', json('POST', { full })),
  qualityStop: () => req('/api/settings/quality/check', { method: 'DELETE' }),
  async qualityCsv(kind, below) {
    const r = await doFetch(`/api/settings/quality/csv?${qs({ kind, below })}`, { credentials: 'same-origin' });
    if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
    saveBlob(await r.blob(), { duplicates: 'melodex-duplikaty.csv', damaged: 'melodex-uszkodzone.csv', low: 'melodex-niski-bitrate.csv' }[kind]);
  },
  /** Podobne nagrania i fałszywa jakość (administrator). `kind`: similar | fake. Porównywanie dźwięku trwa w tle. */
  sound: (signal) => req('/api/settings/sound', { signal }),
  saveSound: (d) => req('/api/settings/sound', json('PUT', d)),
  soundList: (kind, p, signal) => req(`/api/settings/sound/${kind}?${qs(p)}`, { signal }),
  soundCheck: (kind, signal) => req(`/api/settings/sound/check?kind=${kind}`, { signal }),
  soundStart: (kind, full) => req('/api/settings/sound/check', json('POST', { kind, full })),
  soundStop: (kind) => req(`/api/settings/sound/check?kind=${kind}`, { method: 'DELETE' }),
  skipSound: (kind, ids) => req('/api/settings/sound/skips', json('POST', { kind, ids })),
  /** Bez `ids` wracają wszystkie odrzucone. */
  restoreSound: (kind, ids = []) => req(`/api/settings/sound/skips?${[`kind=${kind}`, ...ids.map((i) => `ids=${i}`)].join('&')}`, { method: 'DELETE' }),
  async soundCsv(kind) {
    const r = await doFetch(`/api/settings/sound/csv?${qs({ kind })}`, { credentials: 'same-origin' });
    if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
    saveBlob(await r.blob(), { similar: 'melodex-podobne-nagrania.csv', fake: 'melodex-falszywa-jakosc.csv' }[kind]);
  },
  saveTrackKey: (id, key) => req(`/api/tracks/${id}/key`, json('PUT', { key })),
  /** Poprawki opisu (administrator): wartość obowiązująca i z pliku. `d`: zmienione pola i `reset: [pole]`. Pliku z muzyką nie zmieniają. */
  trackEdits: (id, signal) => req(`/api/tracks/${id}/edits`, { signal }),
  saveTrackEdits: (id, d) => req(`/api/tracks/${id}/edits`, json('PATCH', d)),
  resetTrackEdits: (id) => req(`/api/tracks/${id}/edits`, { method: 'DELETE' }),
  saveTrackCover: (id, blob) => req(`/api/tracks/${id}/cover`, { method: 'PUT', headers: { 'Content-Type': blob.type }, body: blob }),
  /** To samo dla wielu utworów. Podgląd liczy, ilu utworom coś się zmieni; okładkę wysyła się raz, a zapis podaje jej nazwę. */
  previewEdits: (d) => req('/api/edits/preview', json('POST', d)),
  sharedCover: (blob) => req('/api/edits/cover', { method: 'PUT', headers: { 'Content-Type': blob.type }, body: blob }),
  saveManyEdits: (d) => req('/api/edits', json('POST', d)),
  undoManyEdits: (id) => req('/api/edits/undo', json('POST', { id })),
  editedTracks: (p, signal) => req(`/api/settings/edits?${qs(p)}`, { signal }),
  /** Zapisywanie poprawek w plikach i kosz na powtórki (administrator). `list`: pending | history | copies | trash. Zadania odpowiadają {job}. */
  files: (signal) => req('/api/settings/files', { signal }),
  saveFiles: (d) => req('/api/settings/files', json('PUT', d)),
  checkFiles: () => req('/api/settings/files/check', json('POST', {})),
  filesList: (list, p, signal) => req(`/api/settings/files/${list}?${qs(p)}`, { signal }),
  filesWrite: (d) => req('/api/settings/files/write', json('POST', d)),
  filesJob: () => req('/api/settings/files/job'),
  filesTrashTracks: (tracks) => req('/api/settings/files/trash/tracks', json('POST', { tracks })),
  replaceCheck: (id) => req(`/api/settings/files/replace/${id}/check`, json('POST', {})),
  replaceApprove: (id, track_id) => req(`/api/settings/files/replace/${id}`, json('POST', { track_id })),
  replaceCancel: (id) => req(`/api/settings/files/replace/${id}`, { method: 'DELETE' }),
  decideCopies: (keep, drop) => req('/api/settings/merges/decide', json('POST', { keep, drop })),
  showKept: () => req('/api/settings/quality/kept', { method: 'DELETE' }),
  filesStop: () => req('/api/settings/files/job', { method: 'DELETE' }),
  filesUndo: (ids) => req('/api/settings/files/history/undo', json('POST', { ids })),
  filesForget: () => req('/api/settings/files/history', { method: 'DELETE' }),
  filesTrash: (d) => req('/api/settings/files/trash', json('POST', d)),
  filesTrashFolder: (folder) => req('/api/settings/files/trash', json('PUT', { folder })),
  filesRestore: (ids) => req('/api/settings/files/trash/restore', json('POST', { ids })),
  filesDelete: (ids) => req('/api/settings/files/trash/delete', json('POST', { ids, confirm: 'na zawsze' })),
  /** Nazwy plików z opisu (administrator). `list`: pending | history. Zatrzymuje je filesStop. */
  filenames: (signal) => req('/api/settings/filenames', { signal }),
  saveFilenames: (on) => req('/api/settings/filenames', json('PUT', { on })),
  filenamesList: (list, p, signal) => req(`/api/settings/filenames/${list}?${qs(p)}`, { signal }),
  filenamesRename: (d) => req('/api/settings/filenames/rename', json('POST', d)),
  filenamesUndo: (ids) => req('/api/settings/filenames/history/undo', json('POST', { ids })),
  filenamesForget: () => req('/api/settings/filenames/history', { method: 'DELETE' }),
  tidy: (p, signal) => req(`/api/settings/tidy?${qs(p)}`, { signal }),
  approveTidy: (d) => req('/api/settings/tidy', json('POST', d)),
  undoTidy: (id) => req('/api/settings/tidy/undo', json('POST', { id })),
  skipTidy: (d) => req('/api/settings/tidy/skips', json('POST', d)),
  unskipTidy: () => req('/api/settings/tidy/skips', { method: 'DELETE' }),
  /** Lista braków (administrator). `kind`: cover | album | year | genre | lyrics. Wartości zapisują zwykłe poprawki, a `copyCover` bierze okładkę z innego utworu. */
  gapCounts: (signal) => req('/api/settings/gaps', { signal }),
  switchGaps: (enabled) => req('/api/settings/gaps', json('PUT', { enabled })),
  gaps: (kind) => req(`/api/settings/gaps/${kind}`),
  gap: (kind, id) => req(`/api/settings/gaps/${kind}/${id}`),
  copyCover: (id, source) => req('/api/settings/gaps/cover', json('POST', { id, source })),
  skipGap: (kind, id) => req('/api/settings/gaps/skips', json('POST', { kind, id })),
  unskipGaps: (kind) => req(`/api/settings/gaps/skips/${kind}`, { method: 'DELETE' }),
  lyrics: (id) => req(`/api/tracks/${id}/lyrics`),
  saveLyrics: (id, text) => req(`/api/tracks/${id}/lyrics`, json('PUT', { text })),
  removeLyrics: (id) => req(`/api/tracks/${id}/lyrics`, { method: 'DELETE' }),
  /** Porządek w albumach (administrator). `items`: [{id, name | track_id | numbers}]; `albumCompare` to sam postęp porównywania okładek. */
  albumIssues: (p, signal) => req(`/api/settings/albums?${qs(p)}`, { signal }),
  switchAlbums: (enabled) => req('/api/settings/albums', json('PUT', { enabled })),
  fixAlbums: (items) => req('/api/settings/albums', json('POST', { items })),
  undoAlbums: (id) => req('/api/settings/albums/undo', json('POST', { id })),
  skipAlbum: (id) => req('/api/settings/albums/skips', json('POST', { ids: [id] })),
  unskipAlbums: () => req('/api/settings/albums/skips', { method: 'DELETE' }),
  albumCompare: (signal) => req('/api/settings/albums/compare', { signal }),
  startAlbumCompare: () => req('/api/settings/albums/compare', { method: 'POST' }),
  stopAlbumCompare: () => req('/api/settings/albums/compare', { method: 'DELETE' }),
  /** Podpowiedzi gatunku (administrator); `genreState` to sam postęp, do częstego odpytywania. */
  genreProposals: (p, signal) => req(`/api/settings/genres?${qs(p)}`, { signal }),
  genreState: (signal) => req('/api/settings/genres/state', { signal }),
  switchGenres: (enabled) => req('/api/settings/genres', json('PUT', { enabled })),
  runGenres: () => req('/api/settings/genres/run', { method: 'POST' }),
  waitGenres: () => req('/api/settings/genres/run', { method: 'DELETE' }),
  approveGenres: (d) => req('/api/settings/genres', json('POST', d)),
  undoGenres: (id) => req('/api/settings/genres/undo', json('POST', { id })),
  skipGenres: (ids) => req('/api/settings/genres/skips', json('POST', { ids })),
  unskipGenres: () => req('/api/settings/genres/skips', { method: 'DELETE' }),
  /** Kto widzi utwory (administrator). `d`: {ids, state: visible | hidden | premiere, at}; `hide_new`: nowe pliki czekają ukryte. */
  setVisibility: (d) => req('/api/visibility', json('POST', d)),
  hiddenTracks: (p, signal) => req(`/api/settings/visibility?${qs(p)}`, { signal }),
  saveVisibility: (d) => req('/api/settings/visibility', json('PUT', d)),
  /** Tempo utworu: {status, bpm}; processing = odpytuj dalej. Zapis (administrator) obowiązuje wszystkich, null przywraca automat. */
  trackBpm: (id, signal) => req(`/api/tracks/${id}/bpm`, { signal }),
  /** {status: ready|processing|error, beats: [[sekunda, miejsce w takcie]]|null}. Pierwsze pytanie zleca liczenie. */
  arrange: (id, d) => req(`/api/tracks/${id}/arranged`, json('POST', d)),
  arranged: (id, name, signal) => req(`/api/tracks/${id}/arranged/${name}`, { signal }),
  /** Plik w innym tempie: {speed (procent), semitones} -> {name, status, …}; potem odpytuj `retimed`. */
  retime: (id, d) => req(`/api/tracks/${id}/retimed`, json('POST', d)),
  retimed: (id, name, signal) => req(`/api/tracks/${id}/retimed/${name}`, { signal }),
  trackBeats: (id, signal) => req(`/api/tracks/${id}/beats`, { signal }),
  saveTrackBpm: (id, value) => req(`/api/tracks/${id}/bpm`, json('PUT', { value })),
  bpmSummary: (signal) => req('/api/settings/bpm', { signal }),
  /** Oznaczenie treści (administrator), z linijkami tekstu; `kinds` null przywraca wynik automatyczny. */
  trackContent: (id, signal) => req(`/api/tracks/${id}/content`, { signal }),
  saveTrackContent: (id, kinds) => req(`/api/tracks/${id}/content`, json('PUT', { kinds })),
  contentSummary: (signal) => req('/api/settings/content', { signal }),
  contentWords: (signal) => req('/api/settings/content/words', { signal }),
  saveContentWords: (d) => req('/api/settings/content/words', json('PUT', d)),
  whereWord: (text, signal) => req(`/api/settings/content/words/where?${new URLSearchParams({ text })}`, { signal }),
  checkContent: () => req('/api/settings/content/check', { method: 'POST' }),
  /** Kafle, wykonawcy i listy znają tylko id utworu, więc ich okładka nie ma wersji w adresie: podmieniamy ją w pamięci przeglądarki. */
  refreshCover: (id) => (mock ? null : Promise.allSettled([64, 150, 300, 400].map((size) => fetch(`/api/tracks/${id}/cover?size=${size}`, { cache: 'reload' })))),
  /** Demo z refrenem. Info niczego nie zleca; zlecenie to GET pliku (202, gdy dopiero powstaje, inaczej pierwszy bajt). */
  demoInfo: (id, semitones = 0, variant = '', clean = null) => req(`/api/tracks/${id}/demo/info?${qs({ semitones, variant, clean: clean ? true : null })}${kindsQs(clean)}`),
  orderDemo: (id, semitones = 0, clean = null) => req(`/api/tracks/${id}/demo?${qs({ semitones, clean: clean ? true : null })}${kindsQs(clean)}`, { headers: { Range: 'bytes=0-0' } }),
  /** Fragment i wersja wyciszeń w adresie: po zmianie przeglądarka nie odtworzy starego dema z pamięci podręcznej. */
  demoSrc: (t, semitones, info, variant = '', clean = null) => played(t, `/api/tracks/${t.id}/demo?${qs({ semitones, variant, clean: clean ? true : null, v: [info.start, info.duration, info.version].filter((x) => x != null).join('-') })}${kindsQs(clean)}`),
  /** Inne wersje dema dla kont: {keys, variants, available, left, items: [{semitones, variant, status, error}]}. Zlecenie: 200 gotowe, 202 w toku. */
  demoVersions: (id, signal) => req(`/api/tracks/${id}/demo/variants`, { signal }),
  orderDemoVersion: (id, semitones, variant) => req(`/api/tracks/${id}/demo`, json('POST', { semitones, variant })),
  demoVersionSettings: (signal) => req('/api/settings/demo/variants', { signal }),
  saveDemoVersionSettings: (d) => req('/api/settings/demo/variants', json('PUT', d)),
  saveDemo: (id, range) => req(`/api/tracks/${id}/demo`, json('PUT', range)),
  /** Hasła serwer nigdy nie zwraca, tylko `has_password`. */
  navidrome: (signal) => req('/api/settings/navidrome', { signal }),
  saveNavidrome: (d) => req('/api/settings/navidrome', json('PUT', d)),
  disconnectNavidrome: () => req('/api/settings/navidrome', { method: 'DELETE' }),
  syncNavidrome: () => req('/api/settings/navidrome/sync', { method: 'POST' }),
  processing: (signal) => req('/api/settings/processing', { signal }),
  saveProcessing: (d) => req('/api/settings/processing', json('PUT', d)),
  startProcessing: (tasks) => req('/api/settings/processing/run', json('POST', { tasks })),
  stopProcessing: () => req('/api/settings/processing/run', { method: 'DELETE' }),
  demoSettings: (signal) => req('/api/settings/demo', { signal }),
  saveDemoSettings: (d) => req('/api/settings/demo', json('PUT', d)),
  resetDemo: (id) => req(`/api/tracks/${id}/demo`, { method: 'DELETE' }),
  /** Separacja wokal/podkład (osobny kontener melodex-stems). Trwa minuty: odpytywać co kilka sekund. */
  stems: (signal) => req('/api/stems', { signal }),
  stemsOrder: (id, d) => req(`/api/tracks/${id}/stems`, d ? json('POST', d) : { method: 'POST' }),
  karaoke: (id, signal) => req(`/api/tracks/${id}/karaoke`, { signal }),
  /** Mikser w innej tonacji ({semitones}) albo gotowy miks do pobrania (z `vocals` i `instrumental` 0–100, co 5): {name, label, status, progress, error, url}. */
  mixOrder: (id, d) => req(`/api/tracks/${id}/mixes`, json('POST', d)),
  /** Utwór z wyciszonymi słowami: {status, step, progress, muted, unplaced, missing, can_order, message, url, download_url}. Jedno zlecenie robi wszystkie brakujące kroki. */
  clean: (id, { kinds = ['vulgar'], semitones = 0, mixer = false, levelled = false } = {}, signal) => req(`/api/tracks/${id}/clean?${qs({ semitones, mixer, levelled: levelled || null })}${kindsQs(kinds)}`, { signal }),
  orderClean: (id, d = {}) => req(`/api/tracks/${id}/clean`, json('POST', d)),
  cleanReview: (p, signal) => req(`/api/settings/clean/review?${new URLSearchParams(p)}`, { signal }),
  decideClean: (d) => req('/api/settings/clean/review', json('POST', d)),
  cleanPlaces: (id, signal) => req(`/api/tracks/${id}/clean/places`, { signal }),
  saveCleanPlaces: (id, d) => req(`/api/tracks/${id}/clean/places`, json('PUT', d)),
  mixStatus: (id, name, signal) => req(`/api/tracks/${id}/mixes/${name}`, { signal }),
  /** Wersje bez perkusji i bez basu: {status, progress, versions, can_order, max_minutes, worker: {state}}. */
  instruments: (id, signal) => req(`/api/tracks/${id}/instruments`, { signal }),
  instrumentsOrder: (id) => req(`/api/tracks/${id}/instruments`, { method: 'POST' }),
  stemsStatus: (id, signal) => req(`/api/tracks/${id}/stems`, { signal }),
  /** Przy literówce: {suggestion: {q, total} | null}. */
  suggest: (q, signal) => req(`/api/suggest?${qs({ q })}`, { signal }),
  artists: () => cached('artists', () => req('/api/artists')),
  genres: () => cached('genres', () => req('/api/genres')),
  stats: () => cached('stats', () => req('/api/stats'), 10_000),
  play: (id, demo = false) => req(`/api/tracks/${id}/play${demo ? '?demo=true' : ''}`, { method: 'POST' }).catch(() => {}), // licznik nie może przerwać odtwarzania

  waveform(id) {
    if (!waveCache.has(id)) {
      waveCache.set(id, req(`/api/tracks/${id}/waveform`).catch((e) => { waveCache.delete(id); throw e; }));
      if (waveCache.size > 300) waveCache.delete(waveCache.keys().next().value);
    }
    return waveCache.get(id);
  },

  /** Wszystkie utwory dla filtra (strony po 500) — do „Odtwórz wszystko” / ZIP całego wykonawcy. */
  async allTracks(params = {}, max = 5000) {
    const out = [];
    let total = Infinity;
    while (out.length < total && out.length < max) {
      const r = await req(`/api/tracks?${qs({ ...params, limit: 500, offset: out.length })}`);
      total = r.total;
      if (!r.items.length) break;
      out.push(...r.items);
    }
    return out;
  },

  // --- skan i administracja ---
  scanStatus: () => req('/api/scan'),
  startScan: () => req('/api/scan', { method: 'POST' }),
  settings: () => req('/api/settings'),
  saveSettings: (s) => req('/api/settings', json('PUT', s)),
  pitchSettings: () => req('/api/settings/pitch'),
  savePitchSettings: (s) => req('/api/settings/pitch', json('PUT', s)),
  /** Liczniki odsłuchów i pobrań. Czyszczenie wymaga hasła (403 = złe), cofnięcie dodaje stare wartości do bieżących. */
  /** Statystyki w czasie (administrator). `period`: 7 | 30 | 90 | 12m, `kind`: days | tracks. */
  reportMistake: (id, d) => req(`/api/tracks/${id}/reports`, json('POST', d)),
  reports: (p, signal) => req(`/api/settings/reports?${qs(p)}`, { signal }),
  saveReports: (on) => req('/api/settings/reports', json('PUT', { on })),
  finishReports: (ids, done) => req('/api/settings/reports/done', json('POST', { ids, done })),
  reportMissing: (q) => req('/api/search/missing', json('POST', { q })),
  missing: (p, signal) => req(`/api/settings/missing?${qs(p)}`, { signal }),
  saveMissing: (enabled) => req('/api/settings/missing', json('PUT', { enabled })),
  deleteMissing: (phrase) => req('/api/settings/missing/delete', json('POST', { phrase })),
  deleteAllMissing: () => req('/api/settings/missing', { method: 'DELETE' }),
  trends: (period, signal) => req(`/api/settings/trends?${qs({ period })}`, { signal }),
  trendsSettings: (signal) => req('/api/settings/trends/settings', { signal }),
  saveTrendsSettings: (s) => req('/api/settings/trends/settings', json('PUT', s)),
  async trendsCsv(kind, period) {
    const r = await doFetch(`/api/settings/trends/csv?${qs({ kind, period })}`, { credentials: 'same-origin' });
    if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
    saveBlob(await r.blob(), `melodex-statystyki-${kind === 'days' ? 'dni' : 'utwory'}-${period}.csv`);
  },
  statsSettings: () => req('/api/settings/stats'),
  resetStats: (password, plays, downloads) => req('/api/settings/stats/reset', json('POST', { password, plays, downloads })),
  undoStatsReset: () => req('/api/settings/stats/undo', { method: 'POST' }),
  stemsSettings: () => req('/api/settings/stems'),
  saveStemsSettings: (s) => req('/api/settings/stems', json('PUT', s)),
  stemsModelDownload: (id) => req(`/api/settings/stems/models/${id}`, { method: 'POST' }),
  stemsModelRemove: (id) => req(`/api/settings/stems/models/${id}`, { method: 'DELETE' }),
  stemsLog: (signal) => req('/api/settings/stems/service/log', { signal }),
  stemsRestart: () => req('/api/settings/stems/service/restart', { method: 'POST' }),
  stemsResults: (p, signal) => req(`/api/settings/stems/results?${qs(p)}`, { signal }),
  stemsResultsBatch: (d) => req('/api/settings/stems/results/batch', json('POST', d)),
  stemsClearCache: () => req('/api/settings/stems/cache', { method: 'DELETE' }),
  /** Kolejka kontenera separacji; każda zmiana zwraca jej nowy stan. */
  stemsQueue: (signal) => req('/api/settings/stems/queue', { signal }),
  stemsQueuePause: (paused) => req('/api/settings/stems/queue', json('PUT', { paused })),
  stemsQueueFirst: (kind, key) => req(`/api/settings/stems/queue/${kind}/${key}/first`, { method: 'POST' }),
  stemsQueueRemove: (kind, key) => req(`/api/settings/stems/queue/${kind}/${key}`, { method: 'DELETE' }),
  stemsQueueView: (p, signal) => req(`/api/settings/stems/queue/view?${qs(p)}`, { signal }),
  /** {action: 'first'|'remove'|'retry', items: [{kind, key}]} albo {action, failed: true} → {done, skipped, message}. */
  stemsQueueBatch: (d) => req('/api/settings/stems/queue/batch', json('POST', d)),
  stemsQueueClear: () => req('/api/settings/stems/queue', { method: 'DELETE' }),
  inboxSwitches: (signal) => req('/api/settings/inbox', { signal }),
  saveInboxSwitches: (d) => req('/api/settings/inbox', json('PUT', d)),
  digestSettings: (signal) => req('/api/settings/digest', { signal }),
  saveDigestSettings: (d) => req('/api/settings/digest', json('PUT', d)),
  digestPreview: () => req('/api/settings/digest/preview'),
  testDigest: () => req('/api/settings/digest/test', { method: 'POST' }),
  personal: (signal) => req('/api/settings/personal', { signal }),
  savePersonal: (d) => req('/api/settings/personal', json('PUT', d)),
  home: () => req('/api/home'),
  homeSettings: (signal) => req('/api/settings/home', { signal }),
  saveHome: (layout) => req('/api/settings/home', json('PUT', layout)),
  trackPage: (signal) => req('/api/settings/track-page', { signal }),
  saveTrackPage: (sections) => req('/api/settings/track-page', json('PUT', { sections })),
  saveNotice: (notice) => req('/api/settings/notice', json('PUT', notice)),
  dropNotice: () => req('/api/settings/notice', { method: 'DELETE' }),
  /** Paczki utworów i własne podstrony (docs/API.md). Zmiany są tylko dla administratora i zwracają nowy stan. */
  packs: (signal) => req('/api/packs', { signal }),
  pack: (id, signal) => req(`/api/packs/${encodeURIComponent(id)}`, { signal }),
  createPack: (d) => req('/api/packs', json('POST', d)),
  updatePack: (id, d) => req(`/api/packs/${id}`, json('PATCH', d)),
  deletePack: (id) => req(`/api/packs/${id}`, { method: 'DELETE' }),
  addToPack: (id, track_ids) => req(`/api/packs/${id}/items`, json('POST', { track_ids })),
  removeFromPack: (id, item_ids) => req(`/api/packs/${id}/items`, json('DELETE', { item_ids })),
  orderPack: (id, item_ids) => req(`/api/packs/${id}/order`, json('PUT', { item_ids })),
  savePackCover: (id, blob) => req(`/api/packs/${id}/cover`, { method: 'PUT', headers: { 'Content-Type': blob.type }, body: blob }),
  dropPackCover: (id) => req(`/api/packs/${id}/cover`, { method: 'DELETE' }),
  packSettings: (signal) => req('/api/settings/packs', { signal }),
  savePacks: (on) => req('/api/settings/packs', json('PUT', { on })),
  orderPacks: (ids) => req('/api/settings/packs/order', json('PUT', { ids })),
  pages: (signal) => req('/api/pages', { signal }),
  page: (slug, signal) => req(`/api/pages/${encodeURIComponent(slug)}`, { signal }),
  pageSettings: (signal) => req('/api/settings/pages', { signal }),
  savePages: (on) => req('/api/settings/pages', json('PUT', { on })),
  orderPages: (ids) => req('/api/settings/pages/order', json('PUT', { ids })),
  savePage: (id, d) => req(`/api/settings/pages${id ? `/${id}` : ''}`, json(id ? 'PUT' : 'POST', d)),
  pageVersions: (id) => req(`/api/settings/pages/${id}/versions`),
  deletePage: (id) => req(`/api/settings/pages/${id}`, { method: 'DELETE' }),
  dashboard: (signal) => req('/api/settings/dashboard', { signal }),
  saveFirstSteps: (d) => req('/api/settings/first-steps', json('PUT', d)),
  linkPreview: (signal) => req('/api/settings/link-preview', { signal }),
  saveLinkPreview: (enabled) => req('/api/settings/link-preview', json('PUT', { enabled })),
  // Pełny utwór z linku: administrator i osoba z linkiem
  trackLinks: (trackId, signal) => req(`/api/settings/track-links${trackId ? `?track_id=${trackId}` : ''}`, { signal }),
  saveTrackLinks: (on) => req('/api/settings/track-links', json('PUT', { on })),
  createTrackLink: (d) => req('/api/settings/track-links', json('POST', d)), // {track_id, days, plays|null, note}
  deleteTrackLink: (id) => req(`/api/settings/track-links/${id}`, { method: 'DELETE' }),
  clearTrackLinks: () => req('/api/settings/track-links', { method: 'DELETE' }), // tylko te, które nie działają
  fullTrack: (token, signal) => req(`/api/full/${encodeURIComponent(token)}`, { signal }),
  listenFull: (token) => req(`/api/full/${encodeURIComponent(token)}/listen`, { method: 'POST' }),
  journal: (f, signal) => req(`/api/settings/journal?${qs(f)}`, { signal }),
  saveJournal: (on) => req('/api/settings/journal', json('PUT', { on })),
  serverStatus: (signal) => req('/api/settings/status', { signal }),
  updates: (signal) => req('/api/settings/update', { signal }),
  updateLog: (part, signal) => req(`/api/settings/update/log?part=${part}`, { signal }),
  saveUpdates: (changes) => req('/api/settings/update', json('PUT', changes)), // {enabled} albo {time}
  runUpdate: () => req('/api/settings/update/run', { method: 'POST' }),
  fs: (path) => req(`/api/fs${path ? `?${qs({ path })}` : ''}`),
  invalidate() { cache.clear(); searches.clear(); },

  // --- media ---
  coverSrc(url, size) {
    if (!url) return null;
    if (/^(data|blob):/.test(url)) return url;
    return `${url}${url.includes('?') ? '&' : '?'}size=${size}`;
  },
  trackCoverUrl: (id) => (mock ? mock.mockCoverUrl(id) : `/api/tracks/${id}/cover`),
  /** `exact`: MP3 z dokładnym spisem ramek, bo sam plik o zmiennym bitrate przeglądarka przewija z błędem do sekundy. */
  streamSrc: (t, exact = false) => played(t, exact && t.stream_url === `/api/tracks/${t.id}/stream` ? `${t.stream_url}?seek=1` : t.stream_url),

  /** Rzuca błąd, gdy serwer nie wyda pliku, np. po wyczerpaniu limitu. Nic nie pobiera i nie zużywa limitu. */
  mayDownload: (t) => req(t.download_url, { method: 'HEAD' }),

  /** Pobranie pojedynczego utworu: natywny <a download> (działa na telefonie, bez buforowania). */
  async downloadTrack(t) {
    if (mock) {
      const { blob, filename } = await mock.mockTrackFile(t);
      saveBlob(blob, filename);
      return;
    }
    clickLink(t.download_url);
  },

  /**
   * ZIP: natywny POST formularza do ukrytej ramki — przeglądarka zapisuje plik strumieniowo
   * (bez trzymania archiwum w pamięci). Gdy serwer zwróci błąd, odczytujemy go z ramki.
   */
  downloadZip(ids) {
    ids = [...new Set(ids)].filter(Number.isInteger);
    if (!ids.length) return Promise.reject(new ApiError(422, 'Nie zaznaczono żadnych utworów'));
    if (ids.length > ZIP_MAX) return Promise.reject(new ApiError(422, `Maksymalnie ${ZIP_MAX} utworów w jednym archiwum`));
    if (mock) return zipViaFetch(ids);
    return zipViaForm(ids);
  },
};

function clickLink(href, name = '') {
  const a = document.createElement('a');
  a.href = href;
  a.download = name;
  a.rel = 'noopener';
  document.body.append(a);
  a.click();
  a.remove();
}

export function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  clickLink(url, name);
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

let zipFrame = null;
function zipViaForm(ids) {
  if (!zipFrame) {
    zipFrame = Object.assign(document.createElement('iframe'), { name: 'melodex-dl', hidden: true, title: 'pobieranie' });
    document.body.append(zipFrame);
  }
  const form = document.createElement('form');
  form.method = 'post';
  form.action = '/api/download/zip';
  form.target = zipFrame.name;
  form.enctype = 'application/x-www-form-urlencoded';
  form.hidden = true;
  form.append(Object.assign(document.createElement('input'), { type: 'hidden', name: 'ids', value: ids.join(',') }));
  document.body.append(form);

  return new Promise((resolve, reject) => {
    // Odpowiedź-załącznik nie wywołuje „load” w ramce; „load” = serwer zwrócił stronę błędu.
    const onLoad = () => {
      let detail = 'Nie udało się przygotować archiwum';
      try {
        const txt = zipFrame.contentDocument?.body?.textContent || '';
        const j = JSON.parse(txt);
        if (typeof j.detail === 'string') detail = j.detail;
      } catch { /* nie JSON */ }
      reject(new ApiError(400, detail));
    };
    zipFrame.addEventListener('load', onLoad, { once: true });
    // Serwer sprawdza utwory przed wysłaniem nagłówków; brak strony błędu po 2,5 s = pobieranie wystartowało.
    setTimeout(() => { zipFrame.removeEventListener('load', onLoad); resolve({ started: true }); }, 2500);
    form.submit();
    form.remove();
  });
}

async function zipViaFetch(ids) {
  const r = await doFetch('/api/download/zip', json('POST', { ids }));
  if (!r.ok) throw new ApiError(r.status, await errorDetail(r));
  const cd = r.headers.get('content-disposition') || '';
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd);
  saveBlob(await r.blob(), m ? decodeURIComponent(m[1]) : `melodex-${ids.length}-utworow.zip`);
  return { started: true };
}
