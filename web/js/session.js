// Kto jest zalogowany, jego ulubione i listy. Jedno źródło stanu dla serduszek, menu list i panelu; zmiany ogłasza zdarzenie „change”.
import { accounts } from './accounts-api.js';

class Session extends EventTarget {
  user = null;
  /** null | 'new' (świeża instalacja) | 'claim' (jest hasło administratora, ale nie ma jeszcze konta) */
  setup = null;
  registration = false;
  /** Pełne utwory i pobieranie; false = tylko demo. Uprawnień pilnuje serwer. */
  canDownload = false;
  /** Funkcje, które serwer już obsługuje: 'list-order', 'list-share', 'list-import', 'navidrome'. Starszy serwer nie zgłasza żadnej. */
  features = new Set();
  favorites = new Set();
  lists = [];
  #pending = new Set();

  get isAdmin() { return this.user?.role === 'admin'; }
  /** Stan skanowania widzi administrator, a przed założeniem jego konta każdy, bo nie ma jeszcze ról. */
  get seesScan() { return this.isAdmin || this.setup === 'claim'; }

  async load() {
    const me = await accounts.me();
    this.user = me.user;
    this.setup = me.setup;
    this.registration = me.registration;
    this.canDownload = me.access === 'full';
    this.features = new Set(me.features);
    if (this.user) await this.refreshLibrary();
    else this.#clear();
  }

  /** Administrator mógł w tym czasie zmienić dostęp albo zablokować konto. true = stan się zmienił. */
  async refresh() {
    const me = await accounts.me();
    this.registration = me.registration;
    if (me.user?.id === this.user?.id && me.user?.role === this.user?.role && me.setup === this.setup && (me.access === 'full') === this.canDownload) return false;
    await this.load();
    return true;
  }

  /** Po zmianie list: liczby utworów i okładki liczy serwer. */
  async refreshLibrary() {
    const lib = await accounts.library();
    this.favorites = new Set(lib.favorites);
    this.lists = lib.lists;
    this.#changed();
  }

  async logout() {
    await accounts.logout();
    this.expire();
  }

  /** Sesja skończyła się na serwerze (401) albo użytkownik się wylogował. */
  expire() {
    this.user = null;
    this.canDownload = false;
    this.#clear();
  }

  /** Zmienia od razu, a po błędzie wraca do poprzedniego stanu. Kliknięcia w trakcie zapisu są pomijane. */
  async setFavorite(id, on) {
    if (this.#pending.has(id)) return;
    this.#pending.add(id);
    this.#mark(id, on);
    try { await accounts.setFavorite(id, on); } catch (e) {
      this.#mark(id, !on);
      throw e;
    } finally { this.#pending.delete(id); }
  }

  #mark(id, on) {
    if (on) this.favorites.add(id); else this.favorites.delete(id);
    this.#changed();
  }

  #clear() {
    this.favorites = new Set();
    this.lists = [];
    this.#changed();
  }

  #changed() { this.dispatchEvent(new Event('change')); }
}

export const session = new Session();
