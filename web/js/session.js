// Kto jest zalogowany, jego ulubione i listy. Jedno źródło stanu dla serduszek, menu list i panelu; zmiany ogłasza zdarzenie „change”.
import { accounts } from './accounts-api.js';

const areas = (desk) => (desk?.areas || []).join();

class Session extends EventTarget {
  user = null;
  /** null | 'new' (świeża instalacja) | 'claim' (jest hasło administratora, ale nie ma jeszcze konta) */
  setup = null;
  registration = false;
  /** Pełne utwory i pobieranie; false = tylko demo. Uprawnień pilnuje serwer. */
  canDownload = false;
  /** Limit pobrań konta: {count, period, used, left, resets_at} albo null. */
  quota = null;
  /** Prośba o pełny dostęp: {status: open | declined, note, answer, created_at, again_at} albo null. */
  accessRequest = null;
  /** Serwer wysyła pocztę, więc hasło można odzyskać samemu. */
  mail = false;
  /** Funkcje, które serwer już obsługuje (docs/KONTA.md). Starszy serwer nie zgłasza żadnej. */
  features = new Set();
  following = new Set();
  /** Obserwowane gatunki, kolekcje i wyszukiwania: [{id, q, category}]. */
  watches = [];
  /** Zapamiętana tonacja: id utworu -> półtony; własne oceny: id utworu -> 1–5. */
  keys = new Map();
  ratings = new Map();
  /** Mój głos: {low, high} jako numery MIDI albo null (components/voice.js). */
  voice = null;
  /** Czego jeszcze nie widział: nowe utwory obserwowanych wykonawców, gatunków i wyszukiwań, odpowiedzi na zgłoszenia i od obsługi. */
  news = { followed: 0, watched: 0, requests: 0, support: 0 };
  /** Dzwonek: {unread, kinds}; null, gdy administrator go wyłączył albo nikt się nie zalogował. */
  inbox = null;
  /** Wielkość kafli i strona startowa (prefs.js); {} dla gościa. */
  prefs = {};
  /** Pomocnik: {areas, waiting: {dział: ile spraw czeka}}; null dla pozostałych i gdy administrator wyłączył wszystkie działy. */
  desk = null;
  /** Poważny problem z serwerem; wie o nim tylko administrator. */
  alert = false;
  /** Administrator ogląda sklep jako klient: {kind, group} (components/preview.js); reszta pól opisuje wtedy zmyślonego klienta. */
  preview = null;
  /** Dokumenty, na które trzeba się jeszcze zgodzić: [{id, slug, title, version, again}] (components/consents.js). */
  consentsDue = [];
  favorites = new Set();
  lists = [];
  #pending = new Set();

  /** Czy administrator nie wyłączył funkcji; serwer bez listy funkcji jest starszy i ma wszystko włączone. */
  offers(name) { return !this.features.size || this.features.has(name); }

  get isAdmin() { return this.user?.role === 'admin'; }
  /** Stan skanowania widzi administrator, a przed założeniem jego konta każdy, bo nie ma jeszcze ról. */
  get seesScan() { return this.isAdmin || this.setup === 'claim'; }

  async load() {
    const me = await accounts.me();
    this.user = me.user;
    this.setup = me.setup;
    this.preview = me.preview || null;
    this.registration = me.registration;
    this.canDownload = me.access === 'full';
    this.quota = me.quota || null;
    this.accessRequest = me.access_request || null;
    this.features = new Set(me.features);
    this.mail = !!me.mail;
    this.prefs = me.prefs || {};
    this.consentsDue = me.consents_due || [];
    this.#setNews(me.news);
    this.setInbox(me.inbox);
    this.#setDesk(me.desk);
    this.setAlert(me.server_alert);
    if (this.user) await this.refreshLibrary();
    else this.#clear();
  }

  /** Administrator mógł w tym czasie zmienić dostęp albo zablokować konto. true = stan się zmienił. */
  async refresh() {
    const me = await accounts.me();
    this.registration = me.registration;
    this.quota = me.quota || null;
    this.accessRequest = me.access_request || null;
    const moved = areas(me.desk) !== areas(this.desk);
    if (me.user && me.user.id === this.user?.id) {
      const answered = (me.news?.requests || 0) > this.news.requests;
      this.#setNews(me.news);
      this.setInbox(me.inbox);
      this.#setDesk(me.desk);
      this.setAlert(me.server_alert);
      this.setConsents(me.consents_due || []);
      if (JSON.stringify(me.prefs || {}) !== JSON.stringify(this.prefs)) this.setPrefs(me.prefs || {}); // zmienione na innym urządzeniu
      if (answered) this.dispatchEvent(new Event('answered'));
    }
    if (me.user?.id === this.user?.id && me.user?.role === this.user?.role && me.setup === this.setup && (me.access === 'full') === this.canDownload && !moved && JSON.stringify(me.preview || null) === JSON.stringify(this.preview)) return false;
    await this.load();
    return true;
  }

  /** Po zmianie list: liczby utworów i okładki liczy serwer. */
  async refreshLibrary() {
    const lib = await accounts.library();
    this.favorites = new Set(lib.favorites);
    this.lists = lib.lists;
    this.following = new Set(lib.following);
    this.watches = lib.watches || [];
    const byId = (o) => new Map(Object.entries(o || {}).map(([id, v]) => [Number(id), v]));
    this.keys = byId(lib.keys);
    this.ratings = byId(lib.ratings);
    this.voice = lib.voice || null;
    this.#changed();
  }

  /** Po obejrzeniu; `kind`: followed | watched | requests. */
  seenNews(kind) {
    this.#setNews({ ...this.news, [kind]: 0 });
    if (this.inbox?.unread) this.syncNews().catch(() => {}); // to samo gaśnie pod dzwonkiem
  }

  /** Same liczniki, po zmianie pod dzwonkiem albo w „Mojej muzyce”. */
  async syncNews() {
    const me = await accounts.me();
    if (me.user?.id !== this.user?.id) return;
    this.#setNews(me.news);
    this.setInbox(me.inbox);
    this.#setDesk(me.desk);
  }

  setInbox(inbox) {
    const next = inbox ? { unread: inbox.unread, kinds: inbox.kinds } : null;
    if (JSON.stringify(next) === JSON.stringify(this.inbox)) return;
    this.inbox = next;
    this.dispatchEvent(new Event('news'));
  }

  #setDesk(desk) {
    if (JSON.stringify(desk || null) === JSON.stringify(this.desk)) return;
    this.desk = desk || null;
    this.dispatchEvent(new Event('desk'));
  }

  #setNews(news) {
    const next = { followed: news?.followed || 0, watched: news?.watched || 0, requests: news?.requests || 0, support: news?.support || 0 };
    if (Object.keys(next).every((k) => next[k] === this.news[k])) return;
    this.news = next;
    this.dispatchEvent(new Event('news'));
  }

  setAlert(on) {
    if (!!on === this.alert) return;
    this.alert = !!on;
    this.dispatchEvent(new Event('alert'));
  }

  /** Nowa nazwa, e-mail albo avatar. */
  setUser(user) {
    this.user = user;
    this.#changed();
  }

  setConsents(due) {
    if (JSON.stringify(due) === JSON.stringify(this.consentsDue)) return;
    this.consentsDue = due;
    this.#changed();
  }

  setPrefs(prefs) {
    this.prefs = prefs;
    this.#changed();
  }

  setWatches(watches) {
    this.watches = watches;
    this.#changed();
  }

  async logout() {
    await accounts.logout();
    this.preview = null;
    this.expire();
  }

  /** Sesja skończyła się na serwerze (401) albo użytkownik się wylogował. */
  expire() {
    this.user = null;
    this.prefs = {};
    this.consentsDue = [];
    this.canDownload = false;
    this.quota = this.accessRequest = null;
    this.#clear();
  }

  setFavorite(id, on) { return this.#toggle(this.favorites, id, on, () => accounts.setFavorite(id, on)); }
  setFollowing(artist, on) { return this.#toggle(this.following, artist, on, () => accounts.setFollowing(artist, on)); }

  /** Zmienia od razu, a po błędzie wraca do poprzedniego stanu. Kliknięcia w trakcie zapisu są pomijane. */
  async #toggle(set, key, on, send) {
    if (this.#pending.has(key)) return;
    const mark = (yes) => { if (yes) set.add(key); else set.delete(key); this.#changed(); };
    this.#pending.add(key);
    mark(on);
    try { await send(); } catch (e) {
      mark(!on);
      throw e;
    } finally { this.#pending.delete(key); }
  }

  #clear() {
    this.#setNews(null);
    this.setInbox(null);
    this.#setDesk(null);
    this.setAlert(false);
    this.favorites = new Set();
    this.lists = [];
    this.following = new Set();
    this.watches = [];
    this.keys = new Map();
    this.ratings = new Map();
    this.voice = null;
    this.#changed();
  }

  #changed() { this.dispatchEvent(new Event('change')); }
}

export const session = new Session();
