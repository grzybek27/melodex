// Atrapa wyglądu sklepu (docs/API.md, „Wygląd sklepu”). Woła ją mock.js. Stan trwa w obrębie karty.
const KEY = 'melodex-mock-brand';
const DEFAULT = { name: 'Melodex', color: null, welcome_title: '', welcome_text: '', logo: null };
export const BRAND_PATHS = /^\/api\/(settings\/)?brand(\/|$)/;
let shop = JSON.parse(sessionStorage.getItem(KEY) || 'null') || DEFAULT;
const set = (next) => { shop = next; sessionStorage.setItem(KEY, JSON.stringify(shop)); };

const BASE = {
  dark: { '--bg': '#0c0b12', '--surface': '#14121c', '--text': '#f3f1f8', '--text-2': '#b9b3c9', '--on-accent': '#0c0b12' },
  light: { '--bg': '#eceaf3', '--surface': '#ffffff', '--text': '#1a1726', '--text-2': '#4a445e', '--on-accent': '#ffffff' },
};
const OWN = {
  dark: { '--accent-soft': '#a78bfa', '--accent-2-soft': '#2dd4bf', '--grad': 'linear-gradient(135deg, #a78bfa 0%, #2dd4bf 100%)' },
  light: { '--accent-soft': '#6d28d9', '--accent-2-soft': '#0b625b', '--grad': 'linear-gradient(135deg, #7c3aed 0%, #0f766e 100%)' },
};

/** Uproszczenie na potrzeby atrapy: miesza kolor z bielą albo czernią do bezpiecznej jasności. Prawdziwe odcienie liczy tylko backend/melodex/brand.py. */
function tone(color, theme) {
  const rgb = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16)), end = theme === 'dark' ? 255 : 0;
  const lum = (c) => c.reduce((sum, v, i) => sum + [0.2126, 0.7152, 0.0722][i] * (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4), 0);
  for (let k = 0; ; k += 0.02) {
    const c = rgb.map((v) => Math.round(v + (end - v) * Math.min(1, k)));
    if (k >= 1 || (theme === 'dark' ? lum(c) > 0.42 : lum(c) < 0.1)) return `#${c.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
  }
}
const vars = (color, theme) => {
  if (!color) return OWN[theme];
  const c = tone(color, theme);
  return { '--accent': c, '--accent-soft': c, '--accent-2-soft': c, '--grad': `linear-gradient(135deg, ${c} 0%, ${c} 100%)`, '--wave-1': c, '--wave-2': c };
};
const rule = (selector, v) => `${selector}{${Object.entries(v).map(([k, x]) => `${k}:${x}`).join(';')}}`;
const style = (color) => `data:text/css,${encodeURIComponent(rule(':root:not([data-contrast="high"])', vars(color, 'dark')) + rule(':root[data-theme="light"]:not([data-contrast="high"])', vars(color, 'light')))}`;
const out = () => ({ ...shop, icon: shop.logo?.url || null, touch_icon: shop.logo?.url || null, style: shop.color ? style(shop.color) : null });

async function readLogo(dataUrl) {
  if (!/^data:image\/(png|jpeg|webp);/.test(dataUrl || '')) return null;
  const img = new Image();
  img.src = dataUrl;
  try { await img.decode(); } catch { return null; }
  return { url: dataUrl, width: img.naturalWidth, height: img.naturalHeight, plate: null, wide: img.naturalWidth >= 2.5 * img.naturalHeight };
}

/** `body` pliku to {dataUrl}. Uprawnienia sprawdza mock.js. */
export async function brandFetch({ path, method, body, url, json, err }) {
  if (path === '/api/brand') return json(out());
  if (path === '/api/settings/brand/palette') {
    const color = url.searchParams.get('color') || null;
    return json(Object.fromEntries(['dark', 'light'].map((t) => [t, { ...BASE[t], ...vars(color, t) }])));
  }
  if (path === '/api/settings/brand/logo') {
    if (method === 'DELETE') { set({ ...shop, logo: null }); return json(out()); }
    const logo = await readLogo(body?.dataUrl);
    if (!logo) return err(422, 'Wybierz obraz PNG, JPEG albo WebP');
    if (method === 'POST') return json(logo);
    set({ ...shop, logo });
    return json(out());
  }
  if (path === '/api/settings/brand' && method === 'DELETE') { set(DEFAULT); return json(out()); }
  if (path === '/api/settings/brand' && method === 'PUT') {
    if (!body.name?.trim() || body.name.trim().length > 40) return err(422, 'Nazwa sklepu musi mieć od 1 do 40 znaków');
    set({ ...shop, ...body });
    return json(out());
  }
  return err(404, `Mock: brak endpointu ${method} ${path}`);
}
