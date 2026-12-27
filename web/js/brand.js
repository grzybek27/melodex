// Wygląd sklepu: nazwa, logo, kolor i powitanie. Serwer wpisuje je w index.html, więc są znane przed pierwszym rysowaniem.
import { h } from './util.js';

const DEFAULT = { name: 'Melodex', color: null, welcome_title: '', welcome_text: '', logo: null, icon: null, touch_icon: null, style: null };
const served = document.querySelector('meta[name="melodex-brand"]')?.content;
let shop = { ...DEFAULT, ...(served ? JSON.parse(served) : {}) };

export const shopName = () => shop.name;
/** Tytuł karty przeglądarki; bez tekstu sama nazwa sklepu. */
export const setTitle = (text) => { document.title = text ? `${text} — ${shop.name}` : shop.name; };

/** Logo albo znak domyślny. `theme` podaje tylko podgląd, bo jego motyw nie jest motywem strony. */
export function logoMark(logo = shop.logo, theme = null) {
  if (!logo) return h('img.brand-mark', { src: 'favicon.svg', alt: '' });
  const img = h('img.brand-logo', { src: logo.url, alt: '', width: logo.width, height: logo.height, class: logo.wide ? 'wide' : '' });
  if (theme) img.dataset.plate = (logo.plate === 'light') === (theme === 'dark') && logo.plate ? 'on' : 'off';
  else if (logo.plate) img.dataset.plate = logo.plate;
  return img;
}

/** Powitanie ze strony głównej albo null. */
export function welcome({ welcome_title: title, welcome_text: text } = shop) {
  if (!title && !text) return null;
  return h('section.welcome', { testid: 'welcome' }, title ? h('h2', { text: title }) : null, text ? h('p', { text }) : null);
}

/** Po zapisaniu: to samo, co serwer wpisze przy następnym wejściu. */
export function applyBrand(next) {
  shop = { ...DEFAULT, ...next };
  const link = document.querySelector('.brand');
  link.setAttribute('aria-label', `${shop.name} — strona główna`);
  link.querySelector('.brand-name').textContent = shop.name;
  link.querySelector('.brand-mark, .brand-logo').replaceWith(logoMark());
  document.querySelector('meta[name="apple-mobile-web-app-title"]').content = shop.name;
  const tab = document.querySelector('link[rel="icon"]');
  tab.type = shop.icon ? 'image/png' : 'image/svg+xml';
  tab.href = shop.icon || 'favicon.svg';
  document.querySelector('link[rel="apple-touch-icon"]').href = shop.touch_icon || 'icons/apple-touch-icon.png';
  setTitle();
  applyStyle();
}

function applyStyle() {
  const old = document.getElementById('brand-style');
  if ((old?.getAttribute('href') || null) === shop.style) return;
  const redraw = () => { old?.remove(); document.dispatchEvent(new Event('melodex:theme')); }; // wykresy dźwięku biorą kolory z CSS
  old?.removeAttribute('id');
  if (!shop.style) { redraw(); return; }
  // contrast.css zostaje ostatni; stary arkusz znika dopiero, gdy nowy jest gotowy.
  document.querySelector('link[rel="stylesheet"][href*="contrast.css"]').before(h('link', { id: 'brand-style', rel: 'stylesheet', href: shop.style, on: { load: redraw, error: redraw } }));
}
