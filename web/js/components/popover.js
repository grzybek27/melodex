// Rozwijany panel pod ikoną w górnym pasku (wygląd, powiadomienia): Escape, kliknięcie obok i wyjście Tabem go zamykają.
import { h } from '../util.js';

/** Zwraca {el, show(bool)}. `onShow(bool)` woła po każdej zmianie. */
export function popover(btn, menu, { cls = '', onShow = null } = {}) {
  const el = h(`div.look${cls}`, btn, menu);
  btn.setAttribute('aria-expanded', 'false');
  btn.setAttribute('aria-controls', menu.id);
  menu.hidden = true;
  const outside = (e) => { if (!el.contains(e.target) && !e.target.closest?.('#toasts')) show(false); };
  const escape = (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    show(false);
    btn.focus();
  };
  function show(on) {
    if (menu.hidden === !on) return;
    menu.hidden = !on;
    btn.setAttribute('aria-expanded', String(on));
    const listen = on ? 'addEventListener' : 'removeEventListener';
    document[listen]('pointerdown', outside);
    document[listen]('keydown', escape, true); // także gdy po kliknięciu w opis nic nie ma fokusu
    onShow?.(on);
  }
  btn.addEventListener('click', () => show(menu.hidden));
  el.addEventListener('focusout', (e) => { if (e.relatedTarget && !el.contains(e.relatedTarget)) show(false); }); // Tab poza panel
  return { el, show };
}
