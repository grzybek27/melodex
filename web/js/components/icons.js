// Ikony SVG (stałe, zaufane ścieżki). viewBox 24×24, kolor = currentColor.

const P = {
  home: 'M12 3 3 10.2V21h6.5v-6h5v6H21V10.2L12 3Zm7 16h-2.5v-6h-9v6H5v-7.8l7-5.5 7 5.5V19Z',
  search: 'M10.5 3a7.5 7.5 0 0 1 5.92 12.1l4.74 4.74-1.42 1.42-4.74-4.74A7.5 7.5 0 1 1 10.5 3Zm0 2a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11Z',
  library: 'M4 4h2v16H4V4Zm4 0h2v16H8V4Zm4.3.6 1.9-.6 5.5 15.2-1.9.7-5.5-15.3Z',
  mic: 'M12 2a4 4 0 0 1 4 4v6a4 4 0 1 1-8 0V6a4 4 0 0 1 4-4Zm0 2a2 2 0 0 0-2 2v6a2 2 0 1 0 4 0V6a2 2 0 0 0-2-2Zm-7 8h2a5 5 0 0 0 10 0h2a7 7 0 0 1-6 6.93V21h-2v-2.07A7 7 0 0 1 5 12Z',
  chart: 'M4 20V10h3v10H4Zm6.5 0V4h3v16h-3ZM17 20v-7h3v7h-3Z',
  settings: 'M10.3 2h3.4l.5 2.6c.68.27 1.32.64 1.9 1.1l2.5-.9 1.7 2.9-2 1.8a8 8 0 0 1 0 2.2l2 1.8-1.7 2.9-2.5-.9c-.58.46-1.22.83-1.9 1.1l-.5 2.6h-3.4l-.5-2.6a8 8 0 0 1-1.9-1.1l-2.5.9-1.7-2.9 2-1.8a8 8 0 0 1 0-2.2l-2-1.8 1.7-2.9 2.5.9c.58-.46 1.22-.83 1.9-1.1l.5-2.6ZM12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z',
  folder: 'M3 5a1 1 0 0 1 1-1h5.6l2 2H20a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5Z',
  folderOpen: 'M3 5a1 1 0 0 1 1-1h5.6l2 2H19a1 1 0 0 1 1 1v2H6.4a1 1 0 0 0-.95.68L3 17V5Zm3.9 6H22l-2.7 7.3a1 1 0 0 1-.94.7H4l2.9-8Z',
  play: 'M8 5.14v13.72a1 1 0 0 0 1.52.85l11-6.86a1 1 0 0 0 0-1.7l-11-6.86A1 1 0 0 0 8 5.14Z',
  pause: 'M7 4h3.5v16H7V4Zm6.5 0H17v16h-3.5V4Z',
  next: 'M17 5h2v14h-2V5ZM5 5.9a.9.9 0 0 1 1.4-.75l9.1 6.1a.9.9 0 0 1 0 1.5l-9.1 6.1A.9.9 0 0 1 5 18.1V5.9Z',
  prev: 'M5 5h2v14H5V5Zm14 .9a.9.9 0 0 0-1.4-.75l-9.1 6.1a.9.9 0 0 0 0 1.5l9.1 6.1a.9.9 0 0 0 1.4-.75V5.9Z',
  shuffle: 'M17 3l4 4-4 4V8h-2.1a3 3 0 0 0-2.4 1.2l-1.2 1.6-1.25-1.67 1.05-1.4A5 5 0 0 1 14.9 6H17V3ZM3 6h3.1a5 5 0 0 1 4 2l4.4 5.8a3 3 0 0 0 2.4 1.2H17v-3l4 4-4 4v-3h-.1a5 5 0 0 1-4-2L8.5 9.2A3 3 0 0 0 6.1 8H3V6Zm0 10h3.1a3 3 0 0 0 2.4-1.2l1.2-1.6 1.25 1.67-1.05 1.4A5 5 0 0 1 6.1 18H3v-2Z',
  repeat: 'M7 7h10v3l4-4-4-4v3H5v6h2V7Zm10 10H7v-3l-4 4 4 4v-3h12v-6h-2v4Z',
  repeatOne: 'M7 7h10v3l4-4-4-4v3H5v6h2V7Zm10 10H7v-3l-4 4 4 4v-3h12v-6h-2v4Zm-4-2V9h-1.5L10 10v1h1.5v4H13Z',
  volume: 'M3 9v6h4l5 5V4L7 9H3Zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.47 4.47 0 0 0 2.5-4ZM14 3.23v2.06a7 7 0 0 1 0 13.42v2.06A9 9 0 0 0 14 3.23Z',
  volumeLow: 'M5 9v6h4l5 5V4L9 9H5Zm13.5 3A4.5 4.5 0 0 0 16 8v8a4.47 4.47 0 0 0 2.5-4Z',
  mute: 'M3 9v6h4l5 5V4L7 9H3Zm13.59 3L14 9.41 15.41 8 18 10.59 20.59 8 22 9.41 19.41 12 22 14.59 20.59 16 18 13.41 15.41 16 14 14.59 16.59 12Z',
  download: 'M11 3h2v9.17l3.59-3.58L18 10l-6 6-6-6 1.41-1.41L11 12.17V3ZM4 18h16v2H4v-2Z',
  queue: 'M3 5h12v2H3V5Zm0 4h12v2H3V9Zm0 4h8v2H3v-2Zm13 0v-2h2v2.13A3 3 0 1 1 16 16v-3Zm2 3a1 1 0 1 0-2 0 1 1 0 0 0 2 0Z',
  wave: 'M3 10h2v4H3v-4Zm4-3h2v10H7V7Zm4-4h2v18h-2V3Zm4 5h2v8h-2V8Zm4 2h2v4h-2v-4Z',
  more: 'M5 14a2 2 0 1 1 0-4 2 2 0 0 1 0 4Zm7 0a2 2 0 1 1 0-4 2 2 0 0 1 0 4Zm7 0a2 2 0 1 1 0-4 2 2 0 0 1 0 4Z',
  filter: 'M3 5h18v2H3V5Zm3 6h12v2H6v-2Zm4 6h4v2h-4v-2Z',
  close: 'M6.4 5 12 10.6 17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19 5 17.6l5.6-5.6L5 6.4 6.4 5Z',
  chevronLeft: 'M15.4 6.4 14 5l-7 7 7 7 1.4-1.4L9.8 12l5.6-5.6Z',
  chevronRight: 'M8.6 6.4 10 5l7 7-7 7-1.4-1.4 5.6-5.6-5.6-5.6Z',
  chevronDown: 'M6.4 8.6 5 10l7 7 7-7-1.4-1.4-5.6 5.6-5.6-5.6Z',
  arrowUp: 'M11 20V7.8l-5.6 5.6L4 12l8-8 8 8-1.4 1.4L13 7.8V20h-2Z',
  arrowDown: 'M13 4v12.2l5.6-5.6L20 12l-8 8-8-8 1.4-1.4 5.6 5.6V4h2Z',
  plus: 'M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6V5Z',
  playNext: 'M3 5h12v2H3V5Zm0 4h12v2H3V9Zm0 4h8v2H3v-2Zm11 0 7 4-7 4v-8Z',
  note: 'M12 3v10.55A4 4 0 1 0 14 17V7h4V3h-6Z',
  refresh: 'M17.65 6.35A8 8 0 1 0 19.73 14h-2.08A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35Z',
  check: 'M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2Z',
  clock: 'M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm0 2a8 8 0 1 0 0 16 8 8 0 0 0 0-16Zm1 3v5.2l3.6 2.2-1 1.6L11 13V7h2Z',
  dice: 'M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm0 2v14h14V5H5Zm2.5 1a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3Zm9 9a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3Zm-4.5-4.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3Z',
  bars: 'M4 18h3V8H4v10Zm6.5 0h3V4h-3v14Zm6.5 0h3v-6h-3v6Z',
  radial: 'M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm0 2a8 8 0 1 0 0 16 8 8 0 0 0 0-16Zm0 3a5 5 0 1 1 0 10 5 5 0 0 1 0-10Z',
  error: 'M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm-1 5v7h2V7h-2Zm0 9v2h2v-2h-2Z',
  info: 'M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm-1 8v7h2v-7h-2Zm0-4v2h2V6h-2Z',
  lock: 'M12 2a5 5 0 0 1 5 5v3h1a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h1V7a5 5 0 0 1 5-5Zm0 2a3 3 0 0 0-3 3v3h6V7a3 3 0 0 0-3-3Zm0 9a2 2 0 0 0-1 3.73V19h2v-2.27A2 2 0 0 0 12 13Z',
  logout: 'M5 3h8v2H5v14h8v2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm11 4 5 5-5 5-1.4-1.4 2.6-2.6H9v-2h8.2l-2.6-2.6L16 7Z',
  trash: 'M9 3h6l1 1h4v2H4V4h4l1-1ZM5 7h14l-1 14H6L5 7Zm4 3v8h2v-8H9Zm4 0v8h2v-8h-2Z',
  zip: 'M6 2h8l6 6v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Zm4 2v2h2V4h-2Zm0 4v2h2V8h-2Zm0 4v2h2v-2h-2Zm-2-6v2h2V6H8Zm0 4v2h2v-2H8Zm0 6v2.5a1.5 1.5 0 0 0 3 0V16H8Z',
  grip: 'M8 5h3v3H8V5Zm5 0h3v3h-3V5Zm-5 5.500h3v3H8v-3Zm5 0h3v3h-3v-3ZM8 16h3v3H8v-3Zm5 0h3v3h-3v-3Z',
  copy: 'M8 3h12v14H8V3Zm2 2v10h8V5h-8ZM4 7h2v12h10v2H4V7Z',
  share: 'M18 2.500a3.500 3.500 0 1 1-2.660 5.770l-5.900 3.070a3.500 3.500 0 0 1 0 1.320l5.900 3.070a3.500 3.500 0 1 1-.92 1.770l-5.900-3.070a3.500 3.500 0 1 1 0-4.860l5.900-3.070A3.500 3.500 0 0 1 18 2.500Z',
  heart: 'M12 21 10.6 19.7C5.4 15 2 11.9 2 8.1A5.1 5.1 0 0 1 7.2 3C9 3 10.800 3.900 12 5.300 13.200 3.900 15 3 16.800 3A5.100 5.100 0 0 1 22 8.100c0 3.800-3.400 6.900-8.600 11.600L12 21Z',
  heartOutline: 'M16.800 3C15 3 13.200 3.900 12 5.300 10.800 3.900 9 3 7.200 3A5.100 5.100 0 0 0 2 8.100c0 3.800 3.400 6.900 8.600 11.600L12 21l1.400-1.300C18.600 15 22 11.900 22 8.100A5.100 5.100 0 0 0 16.800 3Zm-4.700 15.200-.1.100-.1-.1C7.100 13.900 4 11.100 4 8.100 4 6.300 5.400 5 7.200 5c1.500 0 3 1 3.600 2.400h2.400C13.800 6 15.300 5 16.800 5 18.600 5 20 6.300 20 8.100c0 3-3.100 5.800-7.900 10.100Z',
  listAdd: 'M3 5h12v2H3V5Zm0 5h12v2H3v-2Zm0 5h8v2H3v-2Zm13-1h2v3h3v2h-3v3h-2v-3h-3v-2h3v-3Z',
  star: 'm12 2.500 2.900 6 6.600.900-4.800 4.600 1.200 6.500L12 17.300 6.100 20.500 7.300 14 2.500 9.400l6.600-.900L12 2.500Z',
  user: 'M12 3a4.500 4.500 0 1 1 0 9 4.500 4.500 0 0 1 0-9Zm0 11c5 0 9 2.500 9 5.500V21H3v-1.500C3 16.500 7 14 12 14Z',
  contrast: 'M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm0 2v16a8 8 0 0 0 0-16Z',
  edit: 'M4 16.600V20h3.400L17.700 9.700l-3.400-3.400L4 16.600Zm16.300-9.500a1 1 0 0 0 0-1.400l-2-2a1 1 0 0 0-1.400 0l-1.200 1.200 3.400 3.400 1.200-1.200Z',
  expand: 'M7 14H5v5h5v-2H7v-3Zm-2-4h2V7h3V5H5v5Zm12 7h-3v2h5v-5h-2v3ZM14 5v2h3v3h2V5h-5Z',
  print: 'M7 3h10v4H7V3ZM4 8h16a2 2 0 0 1 2 2v7h-4v4H6v-4H2v-7a2 2 0 0 1 2-2Zm4 6v5h8v-5H8Z',
};

export function icon(name, cls = '') {
  const s = document.createElement('span');
  s.className = 'ico' + (cls ? ' ' + cls : '');
  s.dataset.name = name;
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = `<svg viewBox="0 0 24 24" focusable="false"><path d="${P[name] || P.note}"/></svg>`; // stałe ścieżki, bez danych użytkownika
  return s;
}

/** Zamienia <span data-icon="x"> w szablonie HTML na ikony. */
export function hydrateIcons(root = document) {
  root.querySelectorAll('[data-icon]').forEach((el) => el.replaceWith(icon(el.dataset.icon)));
}

/** Podmienia ikonę w przycisku (np. play/pauza), jeśli się zmieniła. */
export function setIcon(host, name) {
  const cur = host.querySelector('.ico');
  if (cur && cur.dataset.name === name) return;
  const n = icon(name);
  if (cur) cur.replaceWith(n); else host.prepend(n);
}
