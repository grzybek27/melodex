// Atrapa łączenia wykonawców (docs/API.md, /api/settings/artist-merges). Woła ją mock.js.
const joined = []; // { key, name, into, ids: [utwory, które miały tę nazwę] }

export function artistMergesFetch({ method, body, params, tracks, mainArtist, json, err }) {
  const named = (name) => tracks.filter((t) => mainArtist(t.artist).toLowerCase() === name.trim().toLowerCase());
  const rename = (t, to) => { t.artist = t.artist.replace(mainArtist(t.artist), to); };
  if (method === 'POST') {
    const from = named(body.name), into = named(body.into);
    for (const [found, name] of [[from, body.name], [into, body.into]]) if (!found.length) return err(409, `Nie ma wykonawcy „${name.trim()}”. Wybierz nazwę z listy`);
    const old = mainArtist(from[0].artist), name = mainArtist(into[0].artist);
    if (old === name) return err(409, 'To już ten sam wykonawca');
    joined.filter((j) => j.into === old).forEach((j) => { j.into = name; });
    joined.unshift({ key: old.toLowerCase(), name: old, into: name, ids: from.map((t) => t.id) });
    from.forEach((t) => rename(t, name));
  }
  if (method === 'DELETE') {
    const i = joined.findIndex((j) => j.key === params.get('key'));
    if (i < 0) return err(404, 'Ci wykonawcy nie są już połączeni');
    const [j] = joined.splice(i, 1);
    tracks.filter((t) => j.ids.includes(t.id)).forEach((t) => rename(t, j.name));
  }
  return json({ items: joined.map(({ ids, ...j }) => ({ ...j, tracks: ids.length })) });
}
