// Ustawienia → Wygląd sklepu: nazwa, logo, kolor i powitanie dla wszystkich, z podglądem przed zapisem.
import { req } from '../api.js';
import { applyBrand, logoMark, welcome } from '../brand.js';
import { h, debounce } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast } from '../components/toast.js';
import { field, bindForm, required } from '../components/form.js';
import { confirmDialog } from '../components/lists.js';

const URL_SHOP = '/api/settings/brand', URL_LOGO = `${URL_SHOP}/logo`;
const LOGO_MB = 2; // tyle przyjmuje serwer
const COLORS = [[null, 'Domyślny'], ['#2563eb', 'Niebieski'], ['#16a34a', 'Zielony'], ['#ca8a04', 'Złoty'], ['#ea580c', 'Pomarańczowy'], ['#dc2626', 'Czerwony'], ['#db2777', 'Różowy'], ['#64748b', 'Grafitowy']];
const THEMES = [['dark', 'Ciemny motyw'], ['light', 'Jasny motyw']];

export function brandSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));
  const stop = (e) => { if (e.status === 401) onUnauthorized(); };

  function draw(saved) {
    let color = saved.color, logo = saved.logo;
    let file; // undefined: bez zmian, null: usunąć, plik: wgrać

    const name = field('brand-name', 'Nazwa sklepu', { value: saved.name, maxlength: 40, autocomplete: 'off' });
    const title = field('brand-title', 'Tytuł powitania (opcjonalnie)', { value: saved.welcome_title, maxlength: 80, autocomplete: 'off' });
    const text = field('brand-text', 'Opis (opcjonalnie)', { multiline: true, value: saved.welcome_text, maxlength: 500, hint: 'Powitanie widać na górze strony głównej. Puste pola nic nie pokazują.' });

    // ---------- logo ----------
    const input = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp', hidden: true, testid: 'brand-logo-file' });
    const pick = h('button.btn', { type: 'button', testid: 'brand-logo-pick', 'aria-describedby': 'brand-logo-hint', on: { click: () => input.click() } }, 'Wybierz logo');
    const drop = h('button.btn.ghost', { type: 'button', testid: 'brand-logo-delete' }, icon('trash'), 'Usuń logo');
    const logoErr = h('p.field-error', { role: 'alert', testid: 'brand-logo-error' });
    input.addEventListener('change', async () => {
      const chosen = input.files[0];
      input.value = ''; // ten sam plik można wybrać jeszcze raz
      if (!chosen) return;
      logoErr.textContent = '';
      if (chosen.size > LOGO_MB * 1024 ** 2) { logoErr.textContent = `Logo może mieć najwyżej ${LOGO_MB} MB.`; return; }
      pick.disabled = save.disabled = true;
      try {
        logo = await req(URL_LOGO, { method: 'POST', headers: { 'Content-Type': chosen.type }, body: chosen, signal }); // samo sprawdzenie, bez zapisu
        file = chosen;
        show();
      } catch (e) { if (signal.aborted) return; stop(e); logoErr.textContent = e.message; } finally { pick.disabled = save.disabled = false; }
    });
    drop.addEventListener('click', () => { logo = null; file = saved.logo ? null : undefined; logoErr.textContent = ''; show(); pick.focus(); });

    // ---------- kolor ----------
    const presets = COLORS.map(([value, label]) => h('button.btn.color-pick', { type: 'button', testid: `brand-color-${value ? value.slice(1) : 'default'}`, on: { click: () => setColor(value) } },
      h('span.color-dot', { class: value ? '' : 'default', style: value ? { background: value } : null }), label));
    const own = h('input.color-own', { type: 'color', id: 'brand-color', testid: 'brand-color', value: color || '#8b5cf6', on: { input: () => setColor(own.value) } });
    const ownBox = h('label.btn.color-pick', { for: 'brand-color' }, own, 'Własny');
    const setColor = (value) => { color = value; if (value) own.value = value; show(); paint(); };

    // ---------- podgląd ----------
    const boxes = THEMES.map(([theme, label]) => ({ theme, el: h('div.look-box', { testid: `brand-preview-${theme}`, role: 'group', 'aria-label': `Podgląd: ${label.toLowerCase()}` }), label }));
    const paletteErr = h('p.field-error', { role: 'alert' });
    let turn = 0;
    const loadPalette = debounce(async () => {
      const my = ++turn;
      try {
        const palette = await req(`${URL_SHOP}/palette?color=${encodeURIComponent(color || '')}`, { signal });
        if (my !== turn) return;
        paletteErr.textContent = '';
        for (const { theme, el } of boxes) {
          el.removeAttribute('style');
          for (const [key, value] of Object.entries(palette[theme])) el.style.setProperty(key, value);
        }
      } catch (e) { if (signal.aborted || my !== turn) return; stop(e); paletteErr.textContent = `Nie udało się pokazać koloru: ${e.message}`; }
    }, 120);
    const paint = () => { turn++; loadPalette(); };

    const note = h('p.hint', { role: 'status', testid: 'brand-unsaved' });
    const draft = () => ({ name: name.value.trim(), color, welcome_title: title.value.trim(), welcome_text: text.value.trim() });
    const dirty = () => file !== undefined || Object.entries(draft()).some(([k, v]) => v !== saved[k]);
    function show() {
      const d = draft();
      for (const { theme, el } of boxes) {
        el.replaceChildren(h('div.look-brand', logoMark(logo, theme), h('b.brand-name', { text: d.name || '…' })), welcome(d) || '',
          h('div.look-row', h('span.btn.primary', 'Przycisk'), h('span.look-link', { text: 'Wyróżniony tekst' })));
      }
      COLORS.forEach(([value], i) => presets[i].setAttribute('aria-pressed', String(value === color)));
      ownBox.classList.toggle('chosen', !COLORS.some(([value]) => value === color));
      drop.hidden = !logo;
      note.textContent = dirty() ? 'Zmiany widać na razie tylko w podglądzie. Zapisz je, żeby zobaczyli je wszyscy.' : '';
    }

    // ---------- zapis ----------
    const save = h('button.btn.primary', { type: 'submit', testid: 'brand-save' }, icon('check'), 'Zapisz');
    const reset = h('button.btn.ghost', { type: 'button', testid: 'brand-reset', text: 'Przywróć domyślne' });
    const done = (next, msg) => {
      applyBrand(next);
      toast(msg, { type: 'ok' });
      if (signal.aborted) return;
      draw(next);
      setTimeout(() => { if (document.activeElement === document.body) body.querySelector('[data-testid="brand-save"]').focus({ preventScroll: true }); }); // formularz powstał od nowa
    };
    reset.addEventListener('click', () => confirmDialog({
      title: 'Przywrócić domyślny wygląd?', text: 'Własna nazwa, logo, kolor i powitanie zostaną usunięte.', label: 'Przywróć',
      run: async () => done(await req(URL_SHOP, { method: 'DELETE' }), 'Przywrócono domyślny wygląd'),
    }));
    const form = h('form.brand-form', { testid: 'brand-form', novalidate: true },
      name.el,
      h('div.form-field', { role: 'group', 'aria-labelledby': 'brand-logo-label' }, h('span.label', { id: 'brand-logo-label', text: 'Logo' }), h('div.actions-inline', pick, drop, input),
        h('p.hint', { id: 'brand-logo-hint', text: `PNG, JPEG albo WebP do ${LOGO_MB} MB. Szerokie logo zastępuje nazwę na pasku.` }), logoErr),
      h('div.form-field', { role: 'group', 'aria-labelledby': 'brand-color-label' }, h('span.label', { id: 'brand-color-label', text: 'Kolor sklepu' }), h('div.color-picks', presets, ownBox),
        h('p.hint', { text: 'Odcień dopasuje się sam do jasnego i ciemnego motywu, żeby napisy były czytelne. Duży kontrast ma własne kolory.' })),
      title.el, text.el,
      h('div.look-preview', { testid: 'brand-preview' }, boxes.map(({ el, label }) => h('div', h('span.label', { text: label }), el))), paletteErr, note,
      h('div.actions-inline.brand-actions', save, reset));
    for (const f of [name, title, text]) f.input.addEventListener('input', show);
    bindForm(form, save, {
      check: () => [required(name, 'Wpisz nazwę sklepu.')],
      send: async () => {
        if (file) await req(URL_LOGO, { method: 'PUT', headers: { 'Content-Type': file.type }, body: file });
        else if (file === null) await req(URL_LOGO, { method: 'DELETE' });
        const next = await req(URL_SHOP, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draft()) });
        done(next, 'Zapisano wygląd sklepu');
      },
      onError: (e) => { stop(e); return e.status === 422 && /^Nazwa/.test(e.message) ? [name, e.message] : null; },
    });
    show();
    paint();
    body.replaceChildren(form);
  }

  req('/api/brand', { signal }).then((s) => { if (!signal.aborted) draw(s); }).catch((e) => {
    if (signal.aborted) return;
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-brand' }, h('h2', { text: 'Wygląd sklepu' }),
    h('p.muted', { text: 'Tak zobaczą sklep wszyscy odwiedzający. Jasność i kontrast każdy wybiera sam ikoną u góry strony.' }), body);
}
