// Atrapa listy na występ (tylko ?mock=1); woła ją accounts-mock.js. Tonacje „rozpoznają się” od drugiego zapytania.
export const stageFields = (i) => ({ note: i?.note ?? null, semitones: i?.semitones ?? null });

export function stageFetch({ path, method, body, url, u, db, mine, done, json, err, outItem, offered, keyOf, textOf }) {
  const m = /^\/api\/lists\/(\w+)\/(?:stage|items\/(\d+))$/.exec(path);
  if (!m) return null;
  const l = mine().find((x) => String(x.id) === m[1]);
  if (!l) return err(404, 'Nie znaleziono listy');
  if (!offered('stage')) return err(403, 'Lista na występ jest wyłączona');
  if (m[2]) {
    const i = l.items.find((x) => x.item_id === +m[2]);
    if (method !== 'PATCH' || !i) return err(404, 'Tego utworu nie ma już na liście');
    if ((body.note || '').length > 200) return err(422, 'Notatka może mieć najwyżej 200 znaków');
    if ('note' in body) i.note = body.note?.trim() || null;
    if ('semitones' in body) i.semitones = body.semitones;
    l.updated_at = new Date().toISOString();
    return done(json({ item_id: i.item_id, ...stageFields(i) }));
  }
  const text = offered('stage_text'), sent = text && url.searchParams.get('text') !== 'false';
  return json({ id: l.id, name: l.name, text, items: l.items.map((i) => {
    const { track, title, artist } = outItem(i), k = track ? keyOf(track.id) : { status: 'error' };
    return { item_id: i.item_id, track_id: i.track_id, title, artist, duration: track?.duration ?? null, bpm: track?.bpm ?? null, ...stageFields(i), my_semitones: db.panel.keys[u.id]?.[i.track_id] || 0,
      key: k.key || null, key_sure: k.confidence >= 0.6, key_status: k.status, ...(sent ? { text: track ? textOf(track.id) : null } : {}) };
  }) });
}
