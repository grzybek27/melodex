// Endpointy kont, ulubionych i list (docs/KONTA.md). Zapytania idą przez wspólny klient z api.js.
let req = null;
/** Woła raz api.js, przekazując swoją funkcję zapytań (ta sama obsługa błędów i trybu mock). */
export function initAccounts(send) { req = send; }

const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export const accounts = {
  me: () => req('/api/auth/me'),
  setup: (d) => req('/api/auth/setup', json('POST', d)),
  register: (d) => req('/api/auth/register', json('POST', d)),
  login: (d) => req('/api/auth/login', json('POST', d)),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  /** 403 = złe obecne hasło, 401 = sesja wygasła. */
  changePassword: (current, next) => req('/api/auth/password', json('PUT', { current_password: current, new_password: next })),
  resetPassword: (token, next) => req('/api/auth/reset', json('POST', { token, new_password: next })),

  library: () => req('/api/me/library'),
  favorites: (signal) => req('/api/me/favorites', { signal }),
  setFavorite: (id, on) => req(`/api/me/favorites/${id}`, { method: on ? 'PUT' : 'DELETE' }),

  createList: (d) => req('/api/lists', json('POST', d)),
  list: (id, signal) => req(`/api/lists/${encodeURIComponent(id)}`, { signal }),
  updateList: (id, d) => req(`/api/lists/${id}`, json('PATCH', d)),
  deleteList: (id) => req(`/api/lists/${id}`, { method: 'DELETE' }),
  addToList: (id, trackIds) => req(`/api/lists/${id}/items`, json('POST', { track_ids: trackIds })),
  removeFromList: (id, itemIds) => req(`/api/lists/${id}/items`, json('DELETE', { item_ids: itemIds })),
  /** 409 = lista zmieniła się w międzyczasie. */
  orderList: (id, itemIds) => req(`/api/lists/${id}/order`, json('PUT', { item_ids: itemIds })),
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

  users: ({ q = '', limit = 50, offset = 0 } = {}, signal) => req(`/api/users?${new URLSearchParams({ q, limit, offset })}`, { signal }),
  updateUser: (id, d) => req(`/api/users/${id}`, json('PATCH', d)),
  deleteUser: (id) => req(`/api/users/${id}`, { method: 'DELETE' }),
  resetLink: (id) => req(`/api/users/${id}/reset-link`, { method: 'POST' }),
  settings: () => req('/api/settings/accounts'),
  saveSettings: (d) => req('/api/settings/accounts', json('PUT', d)),
};
