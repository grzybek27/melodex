// Atrapa ukrywania, premier i utworów dla grup (tylko ?mock=1). Stan trwa w obrębie karty, a premiera otwiera się, gdy ktoś zapyta po jej chwili.
import { isAdmin, mockState, myGroup } from './accounts-mock.js';

const KEY = 'melodex-mock-visibility', YEARS = 5;
const saved = JSON.parse(sessionStorage.getItem(KEY) || 'null') || { hidden: [], hideNew: false };
const hidden = new Map(saved.hidden); // id utworu -> {until, at, fresh: nowy plik, który czeka na decyzję}
const limited = new Map(saved.limited || []); // id utworu -> {groups, at}
let { hideNew } = saved;
const save = () => sessionStorage.setItem(KEY, JSON.stringify({ hidden: [...hidden], limited: [...limited], hideNew }));
const stamp = (d) => d.toISOString().replace(/\.\d+Z$/, 'Z');

/** Czy utwór jest teraz ukryty przed słuchaczami. */
export function isHidden(id) {
  const x = hidden.get(id);
  if (x?.until && x.until <= stamp(new Date())) { hidden.delete(id); save(); }
  return hidden.has(id);
}
/** Czy nie widzi go ta osoba. Administrator widzi wszystko. */
export const isUnseen = (id) => !isAdmin() && (isHidden(id) || (limited.has(id) && !limited.get(id).groups.includes(myGroup())));
const namesOf = (ids) => ids.map((id) => ({ id, name: mockState().db.groups.find((g) => g.id === id)?.name }));
/** Dopisek do utworu, tylko dla administratora. */
export const hiddenOf = (id) => ({ ...(isHidden(id) ? { hidden: { premiere: hidden.get(id).until, waiting: !!hidden.get(id).fresh } } : {}), ...(limited.has(id) ? { groups: namesOf(limited.get(id).groups) } : {}) });
export const groupTracks = (group) => [...limited.values()].filter((x) => x.groups.includes(group)).length;
/** Usunięta grupa: to, co widziała tylko ona, zostaje ukryte. */
export function groupGone(group) {
  for (const [id, x] of [...limited]) {
    if (!x.groups.includes(group)) continue;
    const groups = x.groups.filter((g) => g !== group);
    if (groups.length) limited.set(id, { ...x, groups }); else { limited.delete(id); hidden.set(id, { until: null, at: new Date().toISOString() }); }
  }
  save();
}

/** Nowy plik: czeka ukryty, jeśli tak chce administrator. */
export function arrived(id) {
  if (hideNew) hidden.set(id, { until: null, at: new Date().toISOString(), fresh: true }); else hidden.delete(id); // numer mógł należeć do usuniętego
  save();
}

/** /api/visibility i /api/settings/visibility; `tracks`: cała biblioteka. */
export function visibilityFetch({ path, method, body, params, json, err, tracks, pub }) {
  if (path === '/api/visibility') {
    const { ids, state, at, groups = [] } = body, now = new Date(), far = new Date(now);
    far.setFullYear(now.getFullYear() + YEARS);
    if (state === 'groups' && !groups.length) return err(422, 'Wybierz przynajmniej jedną grupę');
    if (groups.some((g) => !(mockState().db.groups || []).some((x) => x.id === g))) return err(409, 'Tej grupy już nie ma. Odśwież stronę.');
    if (state === 'premiere' && !at) return err(422, 'Podaj dzień i godzinę premiery');
    if (state === 'premiere' && new Date(at) <= now) return err(422, 'Ta chwila już minęła. Wybierz późniejszą albo pokaż utwór od razu');
    if (state === 'premiere' && new Date(at) > far) return err(422, `Premiera może być najdalej za ${YEARS} lat`);
    if (ids.some((id) => !tracks.some((t) => t.id === id))) return err(409, 'Części z tych utworów nie ma już w bibliotece. Odśwież stronę i spróbuj ponownie.');
    const until = state === 'premiere' ? stamp(new Date(at)) : null;
    const wanted = [...groups].sort((a, b) => a - b), open = state === 'visible' || state === 'groups';
    const due = ids.filter((id) => (limited.get(id)?.groups || []).join() !== wanted.join() || (open ? isHidden(id) : !isHidden(id) || hidden.get(id).until !== until || hidden.get(id).fresh));
    for (const id of due) {
      if (open) hidden.delete(id); else hidden.set(id, { until, at: now.toISOString() });
      if (wanted.length) limited.set(id, { groups: wanted, at: now.toISOString() }); else limited.delete(id);
    }
    save();
    return json({ changed: due.length, premiere: until });
  }
  if (method === 'PUT') { hideNew = body.hide_new; save(); return json({ hide_new: hideNew }); }
  const group = Number(params.get('group'));
  const all = tracks.filter((t) => (group ? limited.get(t.id)?.groups.includes(group) : isHidden(t.id) || limited.has(t.id))).map((t) => ({ t, at: limited.get(t.id)?.at, ...hidden.get(t.id) }))
    .sort((a, b) => !a.fresh - !b.fresh || !a.until - !b.until || (a.until ? a.until.localeCompare(b.until) : b.at.localeCompare(a.at)) || b.t.id - a.t.id);
  const from = Number(params.get('offset')) || 0;
  return json({ hide_new: hideNew, total: all.length, planned: all.filter((x) => x.until).length, limited: all.filter((x) => !isHidden(x.t.id)).length, items: all.slice(from, from + (Number(params.get('limit')) || 20)).map((x) => pub(x.t)) });
}
