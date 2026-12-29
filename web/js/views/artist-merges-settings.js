// Ustawienia → Biblioteka: różne nazwy tego samego wykonawcy połączone w jedną.
import { api } from '../api.js';
import { h, nTracks } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';

export function artistMergesSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const names = h('datalist', { id: 'artist-merge-names' });
  const input = (id, label) => {
    const el = h('input.field', { id, testid: id, list: 'artist-merge-names', autocomplete: 'off', maxlength: '300', 'aria-describedby': 'artist-merge-error' });
    return { el, box: h('div.form-field', h('label.label', { for: id, text: label }), el) };
  };
  const from = input('artist-merge-from', 'Ta nazwa zniknie'), into = input('artist-merge-into', 'Ta zostanie');
  const error = h('p.field-error', { id: 'artist-merge-error', role: 'alert', testid: 'artist-merge-error' });
  const save = h('button.btn', { type: 'submit', testid: 'artist-merge-save' }, icon('check'), 'Połącz');
  const form = h('form.artist-merge-form', { testid: 'artist-merge-form', novalidate: true }, from.box, into.box, save);
  const count = h('p.muted', { role: 'status', testid: 'artist-merge-count', tabindex: '-1', text: 'Wczytywanie…' });
  const list = h('ul.edit-list', { testid: 'artist-merge-list' });

  function draw(items) {
    count.textContent = items.length ? '' : 'Nie ma jeszcze połączonych nazw.';
    count.hidden = !!items.length;
    list.replaceChildren(...items.map((x) => {
      const off = h('button.btn', { type: 'button', testid: 'artist-merge-split', text: 'Rozdziel', 'aria-label': `Rozdziel: ${x.name} i ${x.into}` });
      off.addEventListener('click', async () => {
        off.disabled = true;
        try { changed(await api.splitArtist(x.key)); } catch (e) { off.disabled = false; failed(e, 'Nie udało się rozdzielić'); return; }
        toast(`Znowu osobny wykonawca: ${x.name}`, { type: 'ok' });
        (list.querySelector('button') || from.el).focus();
      });
      return h('li', { testid: 'artist-merge-row' }, h('div.t-text', h('div.t-title', { text: `${x.name} → ${x.into}` }), h('div.t-sub', { text: nTracks(x.tracks) })), off);
    }));
  }
  function changed(r) {
    draw(r.items);
    api.invalidate();
    window.dispatchEvent(new Event('melodex:catalogue'));
    loadNames();
  }
  async function loadNames() {
    try { const { items } = await api.artists(); names.replaceChildren(...items.map((a) => h('option', { value: a.name }))); } catch { /* nazwę da się wpisać ręcznie */ }
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const a = from.el.value.trim(), b = into.el.value.trim();
    error.textContent = !a || !b ? 'Wybierz obie nazwy.' : '';
    if (error.textContent) { (a ? into : from).el.focus(); return; }
    save.disabled = true;
    try {
      changed(await api.mergeArtists(a, b));
      from.el.value = into.el.value = '';
      toast(`Połączono: ${a} → ${b}`, { type: 'ok' });
      from.el.focus();
    } catch (x) { if (x.status === 409) { error.textContent = x.message; from.el.focus(); } else failed(x, 'Nie udało się połączyć'); } finally { save.disabled = false; }
  });

  api.artistMerges(signal).then((r) => draw(r.items)).catch((e) => { if (!signal.aborted) count.textContent = 'Nie udało się wczytać listy.'; failed(e, 'Nie udało się wczytać połączonych wykonawców'); });
  loadNames();
  return h('section.card-panel', { testid: 'settings-artist-merges' }, h('h2', { text: 'Łączenie wykonawców' }),
    h('p.muted', { text: 'Gdy ten sam wykonawca występuje pod dwiema nazwami, np. „2Pac” i „Tupac”, połącz je w jedną. Dotyczy to też utworów dodanych później. Różnice w polskich znakach i wielkości liter Melodex łączy sam. Pliki się nie zmieniają.' }),
    names, form, error, count, list);
}
