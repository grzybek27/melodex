// „Ostatnio szukane” pod pustym polem wyszukiwania. Zostają w tej przeglądarce, osobno dla każdego konta i dla gościa.
import { h, store } from '../util.js';
import { icon } from './icons.js';
import { session } from '../session.js';

const KEEP = 6;
const key = () => `searches.${session.user?.id ?? 'guest'}`;
const saved = () => { const v = store.get(key(), []); return Array.isArray(v) ? v.filter((q) => typeof q === 'string') : []; };

export function recentSearches({ input, host, blocked, pick }) {
  const list = h('ul', { testid: 'searches-list' });
  const el = h('div.searches', { testid: 'searches', role: 'group', 'aria-label': 'Ostatnio szukane', hidden: true },
    h('div.searches-head', h('b', { text: 'Ostatnio szukane' }), h('button.link-btn', { type: 'button', testid: 'searches-clear', text: 'Wyczyść', on: { click: () => { store.set(key(), []); hide(); input.focus(); } } })), list);
  host.append(el);

  const hide = () => { el.hidden = true; };
  function show() {
    const items = saved();
    if (!items.length || input.value.trim() || blocked()) { hide(); return; }
    list.replaceChildren(...items.map((q) => h('li', h('button', { type: 'button', testid: 'searches-item', on: { click: () => { hide(); pick(q); } } }, icon('clock'), h('span', { text: q })))));
    el.hidden = false;
  }
  function remember(q) {
    const text = String(q || '').trim();
    if (text.length < 2) return;
    store.set(key(), [text, ...saved().filter((x) => x.toLowerCase() !== text.toLowerCase())].slice(0, KEEP));
  }

  input.addEventListener('focus', show);
  input.addEventListener('click', show); // drugie kliknięcie w pole, które ma już fokus
  input.addEventListener('input', show);
  host.addEventListener('focusout', (e) => { if (!host.contains(e.relatedTarget)) hide(); });
  el.addEventListener('pointerdown', (e) => e.preventDefault()); // Safari nie daje przyciskom fokusu, więc lista znikłaby przed kliknięciem
  host.addEventListener('keydown', (e) => {
    if (el.hidden) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); hide(); input.focus(); hide(); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const items = [input, ...list.querySelectorAll('button')];
    const at = items.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
    items[Math.max(0, Math.min(items.length - 1, at))].focus();
  }, true);
  return { remember, hide };
}
