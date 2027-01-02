// Wgrywanie utworów: kolejka plików, która żyje poza widokami, więc przejście na inną stronę niczego nie przerywa.
// Plik idzie w częściach, a po zerwanym połączeniu rusza dalej od miejsca, które potwierdził serwer.
// Kontrakt: docs/API.md, „Wgrywanie utworów”. Widok: views/upload-settings.js.
import { api, req, MOCK } from './api.js';
import { fmtNum, fmtSize, nTracks, plural } from './util.js';
import { createEta } from './eta.js';
import { session } from './session.js';
import { navigate } from './router.js';
import { toast } from './components/toast.js';
import { loginHref } from './components/track-actions.js';

const BASE = '/api/uploads', SETTINGS = '/api/settings/uploads';
const PART_MIN = 256 * 1024; // mniejszych żądań nie odrzuca żaden pośrednik
const SILENCE_MS = 120_000; // tyle bez żadnego ruchu i połączenie uznajemy za zerwane
const WAIT_MAX = 30_000;
const TRIES = 3; // tyle razy, gdy sam Melodex odpowiada błędem, który może minąć; na powrót połączenia czekamy bez końca

const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
/** Ustawienia i wgrane już utwory; przesyłanie prowadzi `uploads`. */
export const uploadsApi = {
  settings: (signal) => req(SETTINGS, { signal }),
  save: (d) => req(SETTINGS, json('PUT', d)),
  check: (folder) => req(`${SETTINGS}/check`, json('POST', { folder })),
  list: (limit, offset, signal) => req(`${BASE}?limit=${limit}&offset=${offset}`, { signal }),
  remove: (trackId) => req(`${BASE}/tracks/${trackId}`, { method: 'DELETE' }),
};

const aborted = () => new DOMException('Przerwano', 'AbortError');

/** {status, body}; status 0 = brak połączenia. Przez XMLHttpRequest, bo fetch nie mówi, ile już wysłał. */
export async function call(method, url, opts = {}) {
  const { json: data, blob, onProgress, signal } = opts;
  if (signal?.aborted) throw aborted();
  if (MOCK) return (await import('./uploads-mock.js')).send(method, url, opts);
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    let quiet = 0;
    const stop = () => x.abort();
    const alive = () => { clearTimeout(quiet); quiet = setTimeout(stop, SILENCE_MS); };
    x.open(method, url);
    x.setRequestHeader('Accept', 'application/json');
    if (blob || data) x.setRequestHeader('Content-Type', blob ? 'application/octet-stream' : 'application/json');
    x.upload.addEventListener('progress', (e) => { alive(); onProgress?.(e.loaded); });
    x.addEventListener('loadend', () => {
      clearTimeout(quiet);
      signal?.removeEventListener('abort', stop);
      if (signal?.aborted) { reject(aborted()); return; }
      let body = null;
      try { body = JSON.parse(x.responseText); } catch { /* strona błędu pośrednika albo pusta odpowiedź */ }
      resolve({ status: x.status, body });
    });
    signal?.addEventListener('abort', stop);
    alive();
    x.send(blob || (data ? JSON.stringify(data) : null));
  });
}

/** Przerwa przed kolejną próbą; powrót sieci ją skraca. */
const pause = (ms, signal) => new Promise((resolve, reject) => {
  const end = () => {
    clearTimeout(timer);
    removeEventListener('online', end);
    signal.removeEventListener('abort', end);
    if (signal.aborted) reject(aborted()); else resolve();
  };
  const timer = setTimeout(end, ms);
  addEventListener('online', end);
  signal.addEventListener('abort', end);
});

/** Plik skasowany albo zmieniony po wybraniu kończy żądanie tak samo jak brak sieci. */
const readable = (file) => file.slice(0, 1).arrayBuffer().then(() => true, () => false);

/** Dlaczego plik nie przeszedł. `final`: ponawianie nic nie da. `halt`: to kłopot wszystkich plików, więc staje cała kolejka. */
class Trouble extends Error {
  constructor(message, { final = false, halt = false, expired = false } = {}) { super(message); Object.assign(this, { final, halt, expired }); }
}

const isOpen = (i) => ['waiting', 'sending', 'checking'].includes(i.status);
const twins = (a, b) => a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;
const warn = (e) => { e.preventDefault(); e.returnValue = true; };

/** Zdarzenia: „change” (lista albo stan pliku) i „progress” (same liczby). */
class Uploads extends EventTarget {
  /**
   * {key, file, name, size, id, offset, sent, status, error, final, note, track, saved, versions, turn}
   * status: waiting | sending | checking | added | duplicate | failed; offset: ile potwierdził serwer, sent: ile już wysłano, saved: nazwa na dysku serwera.
   */
  items = [];
  busy = false;
  /** Zdanie, gdy cała kolejka stoi; pliki czekają na resume(). */
  halted = '';
  /** Karta z listą plików. Dopóki ją widać, nie trzeba do niej odsyłać. */
  card = null;
  #part = Infinity;
  #key = 0;
  #turn = 0;
  #tick = 0;
  #current = null; // {item, ctrl}
  #eta = createEta();

  /** Postęp od chwili, gdy kolejka ruszyła. Nieudane pliki się nie liczą. */
  total() {
    const all = this.items.filter((i) => i.turn === this.#turn && i.status !== 'failed');
    const size = all.reduce((n, i) => n + i.size, 0), sent = all.reduce((n, i) => n + i.sent, 0);
    return { count: all.length, done: all.filter((i) => !isOpen(i)).length, share: size ? sent / size : 0, left: this.#eta(this.busy && size ? sent / size : 0) };
  }

  /**
   * Dopisuje pliki do kolejki. Miejsce na dysku sprawdza od razu, razem z tym, co już czeka.
   * Zwraca nazwy tych, których nie dopisał: {other: nieobsługiwane, known: są już na liście}.
   */
  async add(files) {
    const s = await uploadsApi.settings(), other = [], known = [];
    if (!s.on || s.problem) throw new Error(s.problem || 'Wgrywanie utworów jest wyłączone.');
    let room = this.items.reduce((n, i) => n - (i.status === 'waiting' && !i.id ? i.size : 0), s.room_bytes);
    this.#part = Math.min(this.#part, s.part_bytes);
    this.#open();
    for (const file of files) {
      if (file.name.startsWith('.')) continue; // pliki pomocnicze systemu, np. „._utwór.mp3” z macOS
      if (!s.formats.includes(file.name.slice(file.name.lastIndexOf('.')).toLowerCase())) { other.push(file.name); continue; }
      let item = this.items.find((i) => twins(i.file, file));
      if (item && item.status !== 'failed') { known.push(file.name); continue; }
      if (!item) this.items.push(item = { key: ++this.#key, name: file.name, size: file.size, id: null, offset: 0, sent: 0 });
      const wrong = !file.size ? 'Ten plik jest pusty.' : file.size > s.max_bytes ? `Plik jest za duży: ma ${fmtSize(file.size)}, a może mieć najwyżej ${fmtSize(s.max_bytes)}.` : '';
      const full = !wrong && file.size > room ? `Nie zmieści się na dysku: plik ma ${fmtSize(file.size)}, a zostało ${fmtSize(Math.max(0, room))}.` : '';
      Object.assign(item, { file, turn: this.#turn, status: wrong || full ? 'failed' : 'waiting', error: wrong || full, final: !!wrong, note: '' });
      if (item.status === 'waiting') room -= file.size;
    }
    this.#changed();
    this.#work();
    return { other, known };
  }

  /** Zdejmuje pliki z listy, a niedokończone także z serwera. */
  drop(items) {
    if (items.includes(this.#current?.item)) this.#current.ctrl.abort();
    this.items = this.items.filter((i) => !items.includes(i));
    for (const i of items) if (i.id) call('DELETE', `${BASE}/${i.id}`).catch(() => {}); // gdy się nie uda, serwer sprzątnie go po dobie
    this.#changed();
  }

  /** Przerywa wszystko, co nie dotarło. Plik, który serwer już sprawdza, dokończy się sam. */
  dropAll() { this.drop(this.items.filter((i) => ['waiting', 'sending'].includes(i.status))); }

  retry(items) {
    this.#open();
    for (const i of items) Object.assign(i, { status: 'waiting', error: '', turn: this.#turn });
    this.#changed();
    this.#work();
  }

  resume() { this.#work(); }

  /** Utwory usunięte ze sklepu znikają też z tej listy. */
  forget(trackIds) {
    const left = this.items.filter((i) => i.status !== 'added' || !trackIds.includes(i.track.id));
    if (left.length === this.items.length) return;
    this.items = left;
    this.#changed();
  }

  /** Ktoś się wylogował: plik w drodze wraca do kolejki i czeka na wznowienie. */
  hold(message) {
    if (!this.busy || this.halted) return;
    this.halted = message;
    this.#current?.ctrl.abort();
  }

  #open() { if (!this.items.some(isOpen)) this.#turn++; }
  #changed() {
    if (!this.items.some(isOpen)) this.halted = '';
    this.dispatchEvent(new Event('change'));
  }
  #set(item, values) { Object.assign(item, values); this.#changed(); }

  #sent(item, bytes) {
    item.sent = Math.min(item.size, bytes);
    this.#tick ||= setTimeout(() => { this.#tick = 0; this.dispatchEvent(new Event('progress')); }, 200);
  }

  async #work() {
    if (this.busy || !this.items.some((i) => i.status === 'waiting')) return;
    this.busy = true;
    this.halted = '';
    this.#eta = createEta();
    addEventListener('beforeunload', warn);
    for (let item; !this.halted && (item = this.items.find((i) => i.status === 'waiting'));) await this.#one(item);
    this.busy = false;
    removeEventListener('beforeunload', warn);
    this.#changed();
    window.dispatchEvent(new Event('melodex:catalogue')); // liczniki w menu, patrz main.js
    this.#report();
  }

  async #one(item) {
    const ctrl = new AbortController();
    this.#current = { item, ctrl };
    this.#set(item, { status: 'sending', error: '', note: '' });
    try {
      const { status, track, file: saved, versions } = await this.#transfer(item, ctrl.signal);
      api.invalidate();
      this.#set(item, { status, track, saved, versions, id: null, sent: item.size });
    } catch (e) {
      if (e.halt) this.halted = e.message;
      if (e.name === 'AbortError' || e.halt) this.#set(item, { status: 'waiting', note: '', sent: item.offset }); // zdjętego z listy już na niej nie ma
      else {
        if (e.final && item.id && item.offset < item.size) call('DELETE', `${BASE}/${item.id}`).catch(() => {});
        this.#set(item, { status: 'failed', error: e.message, final: !!e.final, ...(e.final ? { id: null, offset: 0, sent: 0 } : {}) });
      }
      if (e.expired) session.expire();
    } finally { this.#current = null; }
  }

  /** Cały plik, od zgłoszenia do odpowiedzi {status, track, file, versions}. Każdy obrót pętli to jedno zapytanie. */
  async #transfer(item, signal) {
    let wait = 0, errors = 0, moved = 0, restarts = 0, stuck = 0;
    for (let ask = false; ;) { // ask: połączenie zerwało się w trakcie części, więc najpierw pytamy, ile dotarło
      const at = item.offset, part = item.id && at < item.size ? item.file.slice(at, at + this.#part) : null, url = `${BASE}/${item.id}`;
      if (item.id && !part) this.#set(item, { status: 'checking' });
      const { status, body } = await (!item.id ? call('POST', BASE, { json: { name: item.name, size: item.size }, signal })
        : ask ? call('GET', url, { signal })
          : part ? call('PUT', `${url}?offset=${at}`, { blob: part, signal, onProgress: (n) => this.#sent(item, at + Math.min(n, part.size)) })
            : call('POST', `${url}/finish`, { signal }));

      if (status >= 200 && status < 300 && body) {
        if (body.status) return body;
        if (body.id) item.id = body.id;
        if (!ask || body.received > at) wait = errors = moved = stuck = 0;
        // Serwer odpowiada, a z tej części znowu nic nie doszło: pośrednik zrywa większe żądania, zamiast odpowiedzieć 413.
        else if (part && ++stuck > 1) this.#part = Math.max(PART_MIN, Math.ceil(part.size / 2));
        ask = false;
        this.#sent(item, item.offset = body.received);
        if (item.note) this.#set(item, { note: '' });
        continue;
      }
      if (status === 409 && Number.isInteger(body?.received) && ++moved < 20) { this.#sent(item, item.offset = body.received); continue; } // serwer ma inną część niż myśleliśmy
      if (status === 404 && item.id && ++restarts <= TRIES) { // sprzątnięty po dobie albo zmienił się folder
        Object.assign(item, { id: null, offset: 0, sent: 0, status: 'sending' });
        ask = false;
        continue;
      }
      if (status === 413 && part) {
        if (part.size <= PART_MIN) throw new Trouble('Serwer pośredniczący, na przykład nginx, odrzuca przesyłane pliki. Trzeba zwiększyć w nim limit wielkości zapytania.', { halt: true });
        this.#part = Math.max(PART_MIN, Math.ceil(part.size / 2));
        this.#sent(item, at);
        continue;
      }
      const detail = typeof body?.detail === 'string' ? body.detail : '';
      if (status === 401 || status === 403) throw new Trouble('Wgrywanie stanęło, bo sesja wygasła. Zaloguj się, żeby je wznowić.', { halt: true, expired: true });
      if (status >= 300 && status < 500 && ![408, 429].includes(status)) throw new Trouble(detail || 'Serwer odrzucił ten plik.', { final: status === 422, halt: status === 409 && !body?.space });

      // Zostały kłopoty, które mijają: brak sieci, restart usługi, przeciążony serwer.
      if (!(await readable(item.file))) throw new Trouble('Nie można odczytać tego pliku. Sprawdź, czy nadal jest w tym samym miejscu, i wybierz go jeszcze raz.', { final: true });
      if ((detail || status === 500) && ++errors >= TRIES) throw new Trouble(detail || 'Serwer nie poradził sobie z tym plikiem. Spróbuj ponownie później.');
      this.#sent(item, at);
      this.#set(item, { status: 'sending', note: detail || 'Brak połączenia z serwerem. Wysyłanie ruszy dalej, gdy wróci.' });
      await pause(Math.min(WAIT_MAX, 1000 * 2 ** wait++), signal);
      ask = !!part;
    }
  }

  /** Podsumowanie po ostatnim pliku; z innej strony prowadzi do listy. */
  #report() {
    const seen = this.card?.offsetParent, show = { label: 'Pokaż', run: () => navigate('#/settings/biblioteka') };
    if (this.halted) {
      if (!session.isAdmin) toast(this.halted, { type: 'error', timeout: 10000, action: { label: 'Zaloguj się', run: () => navigate(loginHref()) } });
      else if (!seen) toast(`Wgrywanie stanęło. ${this.halted}`, { type: 'error', timeout: 10000, action: show });
      return;
    }
    const n = (status) => this.items.filter((i) => i.turn === this.#turn && i.status === status).length;
    const added = n('added'), again = n('duplicate'), failed = n('failed');
    const unseen = this.items.filter((i) => i.turn === this.#turn && i.status === 'added' && i.track.hidden).length; // czekają na decyzję albo na premierę
    const parts = [added && `dodano ${nTracks(added)}${unseen ? ` (ukryte: ${fmtNum(unseen)})` : ''}`, again && `${plural(again, 'plik był', 'pliki były', 'plików było')} już w sklepie`,
      failed && `nie udało się wgrać ${failed === 1 ? '1 pliku' : `${fmtNum(failed)} plików`}`].filter(Boolean);
    if (parts.length) toast(`Wgrywanie zakończone: ${parts.join(', ')}`, { type: failed ? 'error' : 'ok', timeout: 8000, action: seen ? null : show });
  }
}

export const uploads = new Uploads();
session.addEventListener('change', () => { if (!session.isAdmin) uploads.hold('Wgrywanie stanęło po wylogowaniu. Zaloguj się, żeby je wznowić.'); });
