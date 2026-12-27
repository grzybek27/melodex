// Ustawienia → „Inne wersje dema”: kto może zamówić demo w innej tonacji i instrumental oraz ile dziennie (docs/API.md, /api/settings/demo/variants).
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { session } from '../session.js';

const LEVELS = [['all', 'Wszystkie zalogowane konta'], ['full', 'Tylko konta z pełnym dostępem'], ['off', 'Wyłączone']];
const LIMITS = [1, 3, 5, 10, 20, 50, 100, 200, 500, 1000];

export function demoVersionsSettings(signal, onUnauthorized) {
  const body = h('div', spinner('Wczytywanie…'));

  const choice = (id, label, items, value, hint) => {
    const select = h('select.field', { id, testid: id, 'aria-describedby': `${id}-hint` }, items.map(([v, l]) => h('option', { value: String(v), text: l })));
    select.value = String(value);
    return { select, el: h('div.set-field', h('label.label', { for: id, text: label }), select, h('p.muted', { id: `${id}-hint`, text: hint })) };
  };
  // Wartość ustawiona przez API może być spoza listy: zostaje na niej, żeby zapis jej nie zmienił.
  const limits = (value) => [...new Set([...LIMITS, ...(value ? [value] : [])])].sort((a, b) => a - b).map((n) => [n, fmtNum(n)]).concat([['', 'Bez limitu']]);

  function draw(s) {
    const keys = choice('demo-keys-access', 'Demo w innej tonacji', LEVELS, s.keys, 'Kilka sekund pracy procesora na każdą nową tonację.');
    const keysLimit = choice('demo-keys-daily', 'Nowe tonacje dziennie na konto', limits(s.daily_keys), s.daily_keys ?? '', 'Nie dotyczy kont z pełnym dostępem.');
    const inst = choice('demo-instrumental-access', 'Demo bez wokalu (instrumental)', LEVELS, s.instrumental, 'Minuta lub kilka minut pracy kontenera separacji na utwór. Rozdzielany jest tylko fragment.');
    const instLimit = choice('demo-instrumental-daily', 'Nowe instrumentale dziennie na konto', limits(s.daily_instrumental), s.daily_instrumental ?? '', 'Jeden utwór liczy się raz, także w kilku tonacjach. Nie dotyczy administratora.');
    const vocals = h('input', { type: 'checkbox', id: 'demo-vocals', testid: 'demo-vocals', checked: s.vocals });
    const sync = () => {
      keysLimit.select.disabled = keys.select.value === 'off';
      instLimit.select.disabled = vocals.disabled = inst.select.value === 'off';
    };
    for (const x of [keys, inst]) x.select.addEventListener('change', sync);
    sync();

    const off = [!s.features.demo && '„Odsłuch dem”', !s.features.pitch && '„Zmiana tonacji”', !s.features.stems && '„Separacja wokalu i podkładu”'].filter(Boolean);
    const warnings = [
      off.length ? `Wyłączone w „Funkcjach”: ${off.join(', ')}. Te ustawienia zadziałają po włączeniu.` : '',
      s.features.stems && !s.stems_online ? 'Kontener separacji nie odpowiada, więc nowe instrumentale na razie nie powstaną.' : '',
    ].filter(Boolean).map((text) => h('p.note.warn', { testid: 'demo-versions-warning' }, icon('info'), h('span', { text })));

    const err = h('p.field-error', { role: 'alert', testid: 'demo-versions-error' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'demo-versions-save' }, icon('check'), 'Zapisz');
    const form = h('form', { novalidate: true, testid: 'demo-versions-form' }, h('div.set-grid.pairs', keys.el, keysLimit.el, inst.el, instLimit.el),
      h('label.check-row', vocals, h('span', h('b', { text: 'Także sam wokal' }), h('span.muted', { text: 'Powstaje razem z instrumentalem, więc prawie nic nie kosztuje.' }))), err, h('div.set-actions', save));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      err.textContent = '';
      save.disabled = true;
      try {
        const next = await api.saveDemoVersionSettings({ keys: keys.select.value, instrumental: inst.select.value, vocals: vocals.checked,
          daily_keys: Number(keysLimit.select.value) || null, daily_instrumental: Number(instLimit.select.value) || null });
        // Administrator widzi zmianę na stronie utworu bez odświeżania.
        const on = { 'demo-keys': next.keys !== 'off' && next.features.demo && next.features.pitch, 'demo-instrumental': next.instrumental !== 'off' && next.features.demo && next.features.stems };
        for (const [f, yes] of Object.entries(on)) if (yes) session.features.add(f); else session.features.delete(f);
        toast('Zapisano ustawienia wersji dema', { type: 'ok' });
      } catch (ex) { if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message; } finally { save.disabled = false; }
    });
    body.replaceChildren(...warnings, form);
  }

  (async () => {
    try { const s = await api.demoVersionSettings(signal); if (!signal.aborted) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  })();
  return h('section.card-panel.demo-versions-set', { testid: 'settings-demo-versions' }, h('h2', { text: 'Inne wersje dema' }),
    h('p.muted', { text: 'Zalogowane osoby mogą posłuchać tego samego fragmentu w innej tonacji i bez wokalu. Zawsze jest to tylko demo, bez pobierania. Gotowe wersje nie zużywają limitu.' }), body);
}
