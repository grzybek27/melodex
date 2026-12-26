// Zmiana kolejności wierszy: przeciąganie uchwytu (mysz, dotyk) oraz strzałki góra/dół na uchwycie.
import { h } from '../util.js';
import { icon } from './icons.js';

const EDGE = 110, SPEED = 14; // px od krawędzi, przy których strona przewija się sama

/** reorderable(list, {onChange}) -> {handle(li, label), live, destroy()}; onChange po każdej zakończonej zmianie. */
export function reorderable(list, { onChange }) {
  const live = h('span.sr-only', { 'aria-live': 'assertive', testid: 'reorder-live' });
  let stop = null;

  const announce = (li) => { live.textContent = `Pozycja ${[...list.children].indexOf(li) + 1} z ${list.children.length}`; };

  function drag(li, handle, e) {
    if (e.button || stop) return;
    e.preventDefault(); // bez zaznaczania tekstu
    handle.focus({ preventScroll: true });
    const scroller = list.closest('.main'), before = li.nextElementSibling;
    let y = e.clientY, frame = 0, moved = false;
    li.classList.add('dragging');
    const middle = (el) => { const r = el.getBoundingClientRect(); return r.top + r.height / 2; };
    // Przesuwamy sąsiadów, nie sam wiersz: uchwyt zostaje w drzewie i nie traci fokusu ani dotyku.
    const place = () => {
      let next;
      while ((next = li.previousElementSibling) && y < middle(next)) { li.after(next); moved = true; }
      while ((next = li.nextElementSibling) && y > middle(next)) { li.before(next); moved = true; }
    };
    const tick = () => {
      const dir = y < EDGE ? -1 : y > innerHeight - EDGE ? 1 : 0;
      if (dir) { scroller.scrollTop += dir * SPEED; place(); }
      frame = requestAnimationFrame(tick);
    };
    const move = (ev) => { if (ev.pointerId === e.pointerId) { y = ev.clientY; place(); } };
    const up = (ev) => { if (ev.pointerId === e.pointerId) stop(ev.type === 'pointerup'); };
    stop = (keep) => {
      stop = null;
      cancelAnimationFrame(frame);
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', up);
      li.classList.remove('dragging');
      if (!keep) list.insertBefore(li, before);
      else if (moved) { announce(li); onChange(); }
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', up);
    frame = requestAnimationFrame(tick);
  }

  function handle(li, label) {
    const b = h('button.icon-btn.row-handle', { type: 'button', testid: 'row-handle', title: 'Przeciągnij albo użyj strzałek', 'aria-label': `Zmień kolejność: ${label}` }, icon('grip'));
    b.addEventListener('pointerdown', (e) => drag(li, b, e));
    b.addEventListener('keydown', (e) => {
      const up = e.key === 'ArrowUp', other = up ? li.previousElementSibling : e.key === 'ArrowDown' ? li.nextElementSibling : null;
      if (!up && e.key !== 'ArrowDown') return;
      e.preventDefault();
      if (!other) return;
      if (up) li.after(other); else li.before(other);
      li.scrollIntoView({ block: 'nearest' });
      announce(li);
      onChange();
    });
    return b;
  }
  return { handle, live, destroy: () => stop?.(false) };
}
