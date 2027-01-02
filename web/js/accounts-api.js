// Endpointy kont, ulubionych i list (docs/KONTA.md). Zapytania idą przez wspólny klient z api.js.
let req = null, download = null;
/** Woła raz api.js, przekazując swoją funkcję zapytań (ta sama obsługa błędów i trybu mock). */
export function initAccounts(send, save) { req = send; download = save; }

const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

const commentsPath = (t) => (t.track ? `/api/tracks/${t.track}/comments` : `/api/shared/${encodeURIComponent(t.list)}/comments`);

export const accounts = {
  me: () => req('/api/auth/me'),
  setup: (d) => req('/api/auth/setup', json('POST', d)),
  register: (d) => req('/api/auth/register', json('POST', d)),
  login: (d) => req('/api/auth/login', json('POST', d)),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  /** 403 = złe obecne hasło, 401 = sesja wygasła. */
  changePassword: (current, next) => req('/api/auth/password', json('PUT', { current_password: current, new_password: next })),
  resetPassword: (token, next) => req('/api/auth/reset', json('POST', { token, new_password: next })),

  /** Plik ZIP ze wszystkim, co sklep ma o tym koncie. */
  exportMe: () => download('/api/me/export', 'moje-dane.zip'),
  consents: (signal) => req('/api/me/consents', { signal }),
  /** 409 = treść zmieniła się w międzyczasie. */
  acceptConsents: (accepted) => req('/api/me/consents', json('POST', { accepted })),
  consentText: (id, version) => req(`/api/me/consents/${id}/${version}`),

  library: () => req('/api/me/library'),
  favorites: (signal) => req('/api/me/favorites', { signal }),
  setFavorite: (id, on) => req(`/api/me/favorites/${id}`, { method: on ? 'PUT' : 'DELETE' }),

  createList: (d) => req('/api/lists', json('POST', d)),
  list: (id, signal) => req(`/api/lists/${encodeURIComponent(id)}`, { signal }),
  updateList: (id, d) => req(`/api/lists/${id}`, json('PATCH', d)),
  /** Zwraca {trash_id}: null = zniknęła na stałe. `promised`: obiecano powrót z kosza; gdy administrator go wyłączył, 409 i lista zostaje. */
  deleteList: (id, promised = false) => req(`/api/lists/${id}${promised ? '?promised=true' : ''}`, { method: 'DELETE' }),
  /** stage: [{track_id, note, semitones}] dla nowych pozycji. */
  addToList: (id, trackIds, stage = []) => req(`/api/lists/${id}/items`, json('POST', { track_ids: trackIds, ...(stage.length ? { stage } : {}) })),
  /** Komplet danych na występ; text: false pomija teksty piosenek. */
  stage: (id, { text = true } = {}, signal) => req(`/api/lists/${id}/stage${text ? '' : '?text=false'}`, { signal }),
  saveStageItem: (id, itemId, d) => req(`/api/lists/${id}/items/${itemId}`, json('PATCH', d)),
  removeFromList: (id, itemIds) => req(`/api/lists/${id}/items`, json('DELETE', { item_ids: itemIds })),
  /** 409 = lista zmieniła się w międzyczasie. */
  orderList: (id, itemIds) => req(`/api/lists/${id}/order`, json('PUT', { item_ids: itemIds })),
  // Listy, które same się uzupełniają: {name, description, rule: {q, category, sort, limit}}.
  livePreview: (d, signal) => req('/api/live-lists/preview', { ...json('POST', d), signal }),
  createLive: (d) => req('/api/live-lists', json('POST', d)),
  updateLive: (id, d) => req(`/api/live-lists/${id}`, json('PUT', d)),
  freezeList: (id) => req(`/api/live-lists/${id}/freeze`, { method: 'POST' }),
  liveSettings: (signal) => req('/api/settings/live-lists', { signal }),
  saveLiveSettings: (d) => req('/api/settings/live-lists', json('PUT', d)),
  // Kosz na usunięte listy: {on, days, nearly_full, items}.
  deletedLists: (signal) => req('/api/me/deleted-lists', { signal }),
  /** 422 = na koncie nie ma miejsca, 409 = ktoś ze współtwórców ma już komplet list; `withoutFull` przywraca bez niego. */
  restoreList: (id, withoutFull = false) => req(`/api/me/deleted-lists/${id}/restore`, json('POST', { without_full: withoutFull })),
  purgeList: (id) => req(`/api/me/deleted-lists/${id}`, { method: 'DELETE' }),
  emptyTrash: () => req('/api/me/deleted-lists', { method: 'DELETE' }),
  listTrash: (signal) => req('/api/settings/list-trash', { signal }),
  saveListTrash: (on) => req('/api/settings/list-trash', json('PUT', { on })),
  arrangements: (id, signal) => req(`/api/me/arrangements/${id}`, { signal }),
  addArrangement: (id, d) => req(`/api/me/arrangements/${id}`, json('POST', d)),
  changeArrangement: (id, item, d) => req(`/api/me/arrangements/${id}/${item}`, json('PUT', d)),
  removeArrangement: (id, item) => req(`/api/me/arrangements/${id}/${item}`, { method: 'DELETE' }),
  /** Propozycja kolejności, bez zapisu: {items: [{item_id, key, bpm, sure}], before, after, of, unknown, waiting, changed} */
  smartOrder: (id, d) => req(`/api/lists/${id}/smart-order`, json('POST', d)),
  pasteList: (lines) => req('/api/lists/paste', json('POST', { lines })),
  matchTracks: (entries) => req('/api/lists/match', json('POST', { entries })),

  // Udostępnianie: wszystkie zmiany zwracają ListShare {visibility, share_token, invite_token, members}.
  listShare: (id) => req(`/api/lists/${id}/share`),
  setVisibility: (id, visibility) => req(`/api/lists/${id}/share`, json('PATCH', { visibility })),
  newShareLink: (id) => req(`/api/lists/${id}/share/link`, { method: 'POST' }),
  newInvite: (id) => req(`/api/lists/${id}/share/invite`, { method: 'POST' }),
  closeInvite: (id) => req(`/api/lists/${id}/share/invite`, { method: 'DELETE' }),
  removeMember: (id, userId) => req(`/api/lists/${id}/share/members/${userId}`, { method: 'DELETE' }),
  leaveList: (id) => req(`/api/lists/${id}/membership`, { method: 'DELETE' }),
  sharedList: (token, signal) => req(`/api/shared/${encodeURIComponent(token)}`, { signal }),
  publicLists: ({ q = '', limit = 24, offset = 0 } = {}, signal) => req(`/api/shared?${new URLSearchParams({ q, limit, offset })}`, { signal }),
  invite: (token, signal) => req(`/api/invites/${encodeURIComponent(token)}`, { signal }),
  acceptInvite: (token) => req(`/api/invites/${encodeURIComponent(token)}`, { method: 'POST' }),

  // ---------- etap 3: własny panel ----------
  history: ({ kind = 'play', limit = 50, offset = 0 } = {}, signal) => req(`/api/me/history?${new URLSearchParams({ kind, limit, offset })}`, { signal }),
  deleteHistoryItem: (id) => req(`/api/me/history/${id}`, { method: 'DELETE' }),
  clearHistory: () => req('/api/me/history', { method: 'DELETE' }),
  setHistoryEnabled: (enabled) => req('/api/me/history/settings', json('PUT', { enabled })),
  /** keepalive: czas słuchania dociera też wtedy, gdy ktoś zamyka kartę. */
  listened: (trackId, seconds) => req('/api/me/listened', { ...json('POST', { track_id: trackId, seconds }), keepalive: true }),
  myStats: (days, signal) => req(`/api/me/stats?days=${days}`, { signal }),
  rename: (name) => req('/api/me', json('PATCH', { name })),
  /** Odtwarzaj bez niepożądanych treści; `kinds`: których. */
  saveClean: (clean, kinds) => req('/api/me', json('PATCH', { clean, clean_kinds: kinds })),
  /** 403 = złe hasło, 409 = adres zajęty. */
  changeEmail: (email, password) => req('/api/me/email', json('PUT', { email, password })),
  saveAvatar: (blob) => req('/api/me/avatar', { method: 'PUT', headers: { 'Content-Type': blob.type }, body: blob }),
  deleteAvatar: () => req('/api/me/avatar', { method: 'DELETE' }),
  sessions: (signal) => req('/api/me/sessions', { signal }),
  endSession: (id) => req(`/api/me/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  endOtherSessions: () => req('/api/me/sessions', { method: 'DELETE' }),
  /** 403 = złe hasło, 409 = ostatni administrator. */
  deleteAccount: (password) => req('/api/me', json('DELETE', { password })),
  following: (signal) => req('/api/me/following', { signal }),
  setFollowing: (artist, on) => req(`/api/me/following?${new URLSearchParams({ artist })}`, { method: on ? 'PUT' : 'DELETE' }),
  newFromFollowed: ({ limit = 12, offset = 0 } = {}, signal) => req(`/api/me/following/new?${new URLSearchParams({ limit, offset })}`, { signal }),
  followingSeen: () => req('/api/me/following/seen', { method: 'POST' }),

  // ---------- obserwowane gatunki i wyszukiwania ----------
  watches: (signal) => req('/api/me/watches', { signal }),
  /** d: {q, category} albo to, co zwróciło removeWatch(), gdy ktoś cofa rezygnację. */
  addWatch: (d) => req('/api/me/watches', json('POST', d)),
  removeWatch: (id) => req(`/api/me/watches/${id}`, { method: 'DELETE' }),
  /** after: od kiedy; bez niego jeszcze nieobejrzane. */
  newInWatch: (id, { after, limit = 50, offset = 0 } = {}, signal) => req(`/api/me/watches/${encodeURIComponent(id)}/new?${new URLSearchParams({ limit, offset, ...(after && { after }) })}`, { signal }),
  /** d: {id, until}; bez id wszystkie. */
  watchesSeen: (d) => req('/api/me/watches/seen', json('POST', d)),
  watchSettings: (signal) => req('/api/settings/watches', { signal }),
  saveWatchSettings: (d) => req('/api/settings/watches', json('PUT', d)),
  recommended: (limit, signal) => req(`/api/me/recommended?limit=${limit}`, { signal }),
  // ---------- powiadomienia ----------
  inbox: (signal) => req('/api/me/inbox', { signal }),
  /** Bez id: wszystkie. */
  readInbox: (id) => req('/api/me/inbox/read', json('POST', id ? { id } : {})),
  deleteInbox: (id) => req(`/api/me/inbox${id ? `/${id}` : ''}`, { method: 'DELETE' }),
  inboxChoices: (signal) => req('/api/me/inbox/settings', { signal }),
  saveInboxChoices: (d) => req('/api/me/inbox/settings', json('PUT', d)),
  digest: (signal) => req('/api/me/digest', { signal }),
  /** every: 'week' | 'month' | null */
  saveDigest: (every) => req('/api/me/digest', json('PUT', { every })),
  unsubscribe: (token) => req(`/api/digest/unsubscribe/${encodeURIComponent(token)}`, { method: 'POST' }),

  // ---------- personalizacja ----------
  prefs: (signal) => req('/api/me/prefs', { signal }),
  /** Podzbiór {sections, genres, tiles, start}; 409 = administrator właśnie to wyłączył. */
  savePrefs: (d) => req('/api/me/prefs', json('PUT', d)),
  resetPrefs: () => req('/api/me/prefs', { method: 'DELETE' }),
  closePrefsHint: () => req('/api/me/prefs/hint', { method: 'POST' }),
  newFromGenres: (limit, signal) => req(`/api/me/genres/new?limit=${limit}`, { signal }),
  /** Skrajne dźwięki głosu jako numery MIDI. */
  saveVoice: ({ low, high }) => req('/api/me/voice', json('PUT', { low, high })),
  forgetVoice: () => req('/api/me/voice', { method: 'DELETE' }),
  /** Zapisane fragmenty utworu: {items: [{id, name, start, end, tempo}]}; tempo w procentach. */
  loops: (id, signal) => req(`/api/me/loops/${id}`, { signal }),
  addLoop: (id, d) => req(`/api/me/loops/${id}`, json('POST', d)),
  changeLoop: (id, loop, d) => req(`/api/me/loops/${id}/${loop}`, json('PUT', d)),
  removeLoop: (id, loop) => req(`/api/me/loops/${id}/${loop}`, { method: 'DELETE' }),
  rememberKey: (id, semitones) => req(`/api/me/keys/${id}`, semitones ? json('PUT', { semitones }) : { method: 'DELETE' }),

  // ---------- etap 4: oceny, komentarze, poczta ----------
  /** value = null usuwa ocenę. Zwraca {average, count}. */
  rate: (id, value) => req(`/api/tracks/${id}/rating`, value ? json('PUT', { value }) : { method: 'DELETE' }),
  /** target: {track: id} albo {list: share_token} */
  comments: (target, { limit = 20, offset = 0 } = {}, signal) => req(`${commentsPath(target)}?${new URLSearchParams({ limit, offset })}`, { signal }),
  addComment: (target, text) => req(commentsPath(target), json('POST', { text })),
  deleteComment: (id) => req(`/api/comments/${id}`, { method: 'DELETE' }),
  reportComment: (id) => req(`/api/comments/${id}/report`, { method: 'POST' }),
  reportedComments: ({ limit = 20, offset = 0 } = {}, signal) => req(`/api/comments/reported?${new URLSearchParams({ limit, offset })}`, { signal }),
  dismissReports: (id) => req(`/api/comments/${id}/dismiss`, { method: 'POST' }),
  // ---------- zgłoszenia brakujących utworów ----------
  /** 201 = nowe, 200 = głos na istniejące (created: false), 409 = utwór jest już w katalogu. */
  requestMany: (items) => req('/api/requests/batch', json('POST', { items })),
  requestTrack: (d) => req('/api/requests', json('POST', d)),
  /** {url, title, state: ok | unknown, same}; 422 z wyjaśnieniem, gdy link jest zły. */
  checkLink: (url, title) => req('/api/requests/link', json('POST', { url, title })),
  matchingRequests: (title, artist, signal) => req(`/api/requests/matches?${new URLSearchParams({ title, artist })}`, { signal }),
  voteRequest: (id, on) => req(`/api/requests/${id}/vote`, { method: on ? 'PUT' : 'DELETE' }),
  myRequests: (signal) => req('/api/me/requests', { signal }),
  requestsSeen: () => req('/api/me/requests/seen', { method: 'POST' }),
  requests: ({ q = '', status = '', sort = 'votes', limit = 20, offset = 0, playable = false } = {}, signal) => req(`/api/requests?${new URLSearchParams({ q, sort, limit, offset, ...(status ? { status } : {}), ...(playable ? { playable } : {}) })}`, { signal }),
  // Karaoke na telewizorze: ekran (tv…) i pilot (remote…)
  tvOpen: () => req('/api/tv', { method: 'POST' }),
  tvSync: (d, signal) => req('/api/tv/sync', { ...json('POST', d), signal }),
  /** {names: [a, b], parts: [0 nikt | 1 | 2 | 3 razem]} → {duet}; sam podział przychodzi z tekstem karaoke. */
  saveDuet: (id, d) => req(`/api/me/duets/${id}`, json('PUT', d)),
  deleteDuet: (id) => req(`/api/me/duets/${id}`, { method: 'DELETE' }),
  tvLines: (id, signal) => req(`/api/tv/lines?track_id=${id}`, { signal }),
  tvClose: () => req('/api/tv', { method: 'DELETE' }),
  remote: (signal) => req('/api/me/tv', { signal }),
  remotePair: (code) => req('/api/me/tv', json('POST', { code })),
  remoteDo: (d) => req('/api/me/tv', json('PUT', d)),
  remoteEnd: () => req('/api/me/tv', { method: 'DELETE' }),
  remoteTracks: (q, offset, signal) => req(`/api/me/tv/tracks?${new URLSearchParams({ q, offset, limit: 50 })}`, { signal }),
  speaker: (signal) => req('/api/requests/speaker', { signal }),
  /** {link: {state, name, output, song, seen} | null}; `fresh` sprawdza od razu. */
  speakerStatus: (fresh, signal) => req(`/api/requests/speaker/status${fresh ? '?fresh=true' : ''}`, { signal }),
  setSpeaker: (d) => req('/api/requests/speaker', json('PUT', d)),
  speakerDo: (action) => req(`/api/requests/speaker/${action}`, { method: 'POST' }),
  speakerSettings: (signal) => req('/api/settings/speaker', { signal }),
  saveSpeaker: (d) => req('/api/settings/speaker', json('PUT', d)),
  disconnectSpeaker: () => req('/api/settings/speaker', { method: 'DELETE' }),
  wantedArtists: (signal) => req('/api/requests/artists', { signal }),
  updateRequest: (id, d) => req(`/api/requests/${id}`, json('PATCH', d)),
  mergeRequest: (id, into) => req(`/api/requests/${id}/merge`, json('POST', { into })),
  deleteRequest: (id) => req(`/api/requests/${id}`, { method: 'DELETE' }),

  /** Zawsze 202, żeby nie zdradzać, które adresy mają konto. */
  forgot: (email) => req('/api/auth/forgot', json('POST', { email })),
  mailSettings: (signal) => req('/api/settings/mail', { signal }),
  saveMail: (d) => req('/api/settings/mail', json('PUT', d)),
  disableMail: () => req('/api/settings/mail', { method: 'DELETE' }),
  testMail: () => req('/api/settings/mail/test', { method: 'POST' }),

  // ---------- panel użytkowników (administrator) ----------
  /** Puste filtry {role, access, blocked, activity} znaczą „wszystkie”. */
  users: ({ q = '', sort = 'newest', limit = 25, offset = 0, ...filters } = {}, signal) => req(`/api/users?${new URLSearchParams({ q, sort, limit, offset, ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) })}`, { signal }),
  usersSummary: (signal) => req('/api/users/summary', { signal }),
  usersLog: ({ limit = 10, offset = 0 } = {}, signal) => req(`/api/users/log?${new URLSearchParams({ limit, offset })}`, { signal }),
  user: (id) => req(`/api/users/${id}`),
  /** Zwraca {user, link}; hasło ustawia sobie właściciel konta. */
  /** rows: [{name, email, group}] → {items: [{name, email, group, error}]}; niczego nie dodaje. */
  checkUsers: (rows) => req('/api/users/import/check', json('POST', { rows })),
  /** Wszystkie albo żadne → {items: [{id, name, email, group, path, expires_at}]}. */
  importUsers: (rows) => req('/api/users/import', json('POST', { rows })),
  createUser: (d) => req('/api/users', json('POST', d)),
  /** change: {can_download} albo {blocked}. Zwraca {changed, unchanged, failed: [{id, name, reason}]}. */
  updateUsers: (ids, change) => req('/api/users/bulk', json('POST', { ids, ...change })),
  endUserSessions: (id) => req(`/api/users/${id}/sessions`, { method: 'DELETE' }),
  updateUser: (id, d) => req(`/api/users/${id}`, json('PATCH', d)),
  deleteUser: (id) => req(`/api/users/${id}`, { method: 'DELETE' }),
  resetLink: (id) => req(`/api/users/${id}/reset-link`, { method: 'POST' }),
  // Prośby o dostęp i kody
  askAccess: (note) => req('/api/me/access-request', json('POST', { note })),
  withdrawAccess: () => req('/api/me/access-request', { method: 'DELETE' }),
  /** check = true tylko mówi, co daje kod: {access_until, download_limit, group}. */
  accessCode: (code, check) => req('/api/me/code', json('POST', { code, check })),
  ending: (days, signal) => req(`/api/settings/ending?${new URLSearchParams({ days })}`, { signal }),
  saveEnding: (reminder) => req('/api/settings/ending', json('PUT', { reminder })),
  extendAccess: (d, signal) => req('/api/settings/ending/extend', { ...json('POST', d), signal }),
  sharing: (signal) => req('/api/settings/sharing', { signal }),
  saveSharing: (changes) => req('/api/settings/sharing', json('PUT', changes)), // {on} albo {limit}
  sharingFine: (userId) => req(`/api/settings/sharing/${userId}/fine`, { method: 'POST' }),
  joining: (signal) => req('/api/settings/joining', { signal }),
  saveJoining: (d) => req('/api/settings/joining', json('PUT', d)),
  accessRequests: (signal) => req('/api/settings/joining/requests', { signal }),
  decideAccess: (userId, d) => req(`/api/settings/joining/requests/${userId}`, json('POST', d)),
  codes: ({ limit = 20, offset = 0 } = {}, signal) => req(`/api/settings/joining/codes?${new URLSearchParams({ limit, offset })}`, { signal }),
  createCodes: (d) => req('/api/settings/joining/codes', json('POST', d)),
  codeUses: (id) => req(`/api/settings/joining/codes/${id}/uses`),
  switchCode: (id, active) => req(`/api/settings/joining/codes/${id}`, json('PATCH', { active })),
  deleteCode: (id) => req(`/api/settings/joining/codes/${id}`, { method: 'DELETE' }),

  // Wiadomości: rozmowy z obsługą i wiadomości do klientów
  supportThreads: (signal) => req('/api/me/support', { signal }),
  /** {subject, text, track_id?} */
  startSupport: (d) => req('/api/me/support', json('POST', d)),
  supportThread: (id, signal) => req(`/api/me/support/${encodeURIComponent(id)}`, { signal }),
  writeSupport: (id, text) => req(`/api/me/support/${id}`, json('POST', { text })),
  supportSeen: (id) => req(`/api/me/support/${id}/seen`, { method: 'POST' }),
  support: (signal) => req('/api/settings/support', { signal }),
  saveSupport: (on) => req('/api/settings/support', json('PUT', { on })),
  /** state: 'open' | 'closed' */
  supportAll: (params, signal) => req(`/api/settings/support/threads?${new URLSearchParams(params)}`, { signal }),
  supportOne: (id) => req(`/api/settings/support/threads/${id}`),
  /** {text, close} */
  replySupport: (id, d) => req(`/api/settings/support/threads/${id}`, json('POST', d)),
  closeSupport: (id, closed) => req(`/api/settings/support/threads/${id}`, json('PATCH', { closed })),
  deleteSupport: (id) => req(`/api/settings/support/threads/${id}`, { method: 'DELETE' }),
  broadcastSettings: (signal) => req('/api/settings/broadcasts', { signal }),
  saveBroadcasts: (on) => req('/api/settings/broadcasts', json('PUT', { on })),
  broadcastAudience: (group, signal) => req(`/api/settings/broadcasts/audience${group ? `?group_id=${group}` : ''}`, { signal }),
  broadcasts: (params, signal) => req(`/api/settings/broadcasts/sent?${new URLSearchParams(params)}`, { signal }),
  /** {title, text, link, group_id} */
  sendBroadcast: (d) => req('/api/settings/broadcasts/sent', json('POST', d)),
  withdrawBroadcast: (id) => req(`/api/settings/broadcasts/sent/${id}`, { method: 'DELETE' }),

  helpers: (signal) => req('/api/settings/helpers', { signal }),
  saveHelpers: (d) => req('/api/settings/helpers', json('PUT', d)),
  groups: (signal) => req('/api/settings/groups', { signal }),
  /** Bez id tworzy nową. Zwraca wszystkie grupy. */
  saveGroup: (id, d) => req(`/api/settings/groups${id ? `/${id}` : ''}`, json(id ? 'PUT' : 'POST', d)),
  deleteGroup: (id) => req(`/api/settings/groups/${id}`, { method: 'DELETE' }),
  settings: () => req('/api/settings/accounts'),
  saveSettings: (d) => req('/api/settings/accounts', json('PUT', d)),
};
