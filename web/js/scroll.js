// Powrót „Wstecz” do listy: przywraca liczbę wczytanych kafli i pozycję przewinięcia.
// Każdy wpis historii dostaje klucz w history.state; nowy wpis = nowa strona od góry.
const memo = new Map(); // klucz -> {top, count}
let key = null;
let restoring = false;
let seq = 0;

/** Wołane przy każdej zmianie trasy, zanim widok zacznie się ładować. */
export function trackRoute() {
  const k = history.state?.mx;
  if (k && k !== key && memo.has(k)) {
    key = k;
    restoring = true;
    return;
  }
  restoring = false;
  if (!k || k === key) {
    key = k || `${Date.now()}-${++seq}`;
    if (!k) history.replaceState({ ...history.state, mx: key }, '');
  } else key = k;
  memo.set(key, { top: 0, count: 0 });
}

export function saveScroll(top) { const m = memo.get(key); if (m) m.top = top; }
export function saveCount(n) { const m = memo.get(key); if (m) m.count = n; }
/** Ile elementów wczytać na start: strona albo tyle, ile było przed wyjściem (limit API: 500). */
export const firstLimit = (page) => (restoring ? Math.min(500, Math.max(page, memo.get(key)?.count || 0)) : page);
export const scrollTarget = () => (restoring ? memo.get(key)?.top || 0 : 0);
