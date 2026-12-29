// Atrapa najlepszej kolejności listy i pliku w innym tempie (tylko ?mock=1). Prawdziwe reguły: backend/melodex/smart_order.py i retempo.py; tu wystarcza kolejność według tempa.
const jobs = new Map(), STEPS = 3;

/** rows: [{item_id, key, bpm, sure}] w obecnej kolejności */
export function smartOrder(rows, { pace = 'even', keep_first: keep }) {
  const fits = (a, b) => !!(a.bpm && b.bpm && Math.abs(a.bpm / b.bpm - 1) <= 0.06), count = (x) => x.slice(1).filter((b, i) => fits(x[i], b)).length;
  const known = rows.filter((x, i) => x.bpm || (keep && !i)), rest = rows.filter((x) => !known.includes(x)), head = keep ? known.slice(0, 1) : [];
  const order = [...head, ...known.slice(head.length).sort((a, b) => (pace === 'falling' ? b.bpm - a.bpm : a.bpm - b.bpm)), ...rest];
  return { items: order, unknown: rest.length, waiting: rows.filter((x) => x.waiting).length, before: count(rows), after: count(order), of: Math.max(0, rows.length - 1), changed: order.some((x, i) => x !== rows[i]) };
}

/** /api/tracks/{id}/retimed[/{name}] */
export function retimedFetch({ id, name, method, body, label, json, err }) {
  if (method === 'POST') {
    const speed = Math.round(body.speed * 10);
    if (speed === 1000) return err(422, 'To jest zwykłe tempo tego utworu. Wybierz inne');
    name = `${body.semitones || 0}-${speed}`;
    if (!jobs.has(`${id}/${name}`)) jobs.set(`${id}/${name}`, 0);
  }
  const key = `${id}/${name}`, step = jobs.get(key), [, n, speed] = /^(-?\d+)-(\d+)$/.exec(name || '').map(Number);
  if (step == null) return err(404, 'Tej wersji już nie ma. Przygotuj ją ponownie');
  if (method === 'GET') jobs.set(key, step + 1);
  const ready = step >= STEPS, url = `/api/tracks/${id}/retimed/${name}`;
  return json({ name, label: `tempo ${String(speed / 10).replace('.', ',')}%${n ? `, ${label(n)}` : ''}`, speed: speed / 10, semitones: n, status: ready ? 'ready' : step ? 'processing' : 'queued', progress: ready ? 1 : step / STEPS, error: null, stream_url: ready ? `${url}/stream` : null, download_url: ready ? `${url}/file` : null }, ready ? 200 : 202);
}
