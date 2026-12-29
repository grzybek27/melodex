// Ustawienia → Dźwięk → „Własny słownik”: słowa do wyciszania i słowa, których nie ruszać. Zapisujemy zawsze cały słownik.
import { api } from '../api.js';
import { h, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { field, bindForm } from '../components/form.js';
import { KINDS } from '../components/content-mark.js';

const SKIP = 'skip', WAIT_MS = 350;

export function wordsSettings(signal, onUnauthorized) {
  const word = field('word-text', 'Słowo albo wyrażenie', { maxlength: 60, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', hint: 'Wielkość liter i polskie znaki nie mają znaczenia. Gwiazdka zastępuje końcówkę: „bimb*” to także „bimbru” i „bimbrem”.' });
  const what = h('select.field', { id: 'word-what', testid: 'word-what' }, h('option', { value: SKIP, text: 'Nie ruszaj' }), Object.entries(KINDS).map(([id, name]) => h('option', { value: id, text: `Wyciszaj jako: ${name}` })));
  what.value = 'vulgar';
  const found = h('div', { testid: 'word-found', role: 'status' }), lists = h('div', spinner('Wczytywanie…'));
  const add = h('button.btn.primary', { type: 'submit', testid: 'word-add', disabled: true }, icon('plus'), 'Dodaj');
  const form = h('form', { testid: 'word-form', novalidate: true }, word.el, h('div.form-field', h('label.label', { for: 'word-what', text: 'Co zrobić' }), what), found, add);
  let words = null, timer = 0, ask = null;
  signal.addEventListener('abort', () => { clearTimeout(timer); ask?.abort(); });

  const failed = (e, msg) => { if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  async function save(next, msg) {
    const saved = await api.saveContentWords(next);
    if (signal.aborted) return;
    words = saved;
    draw();
    toast(msg, { type: 'ok' });
  }

  /** Zanim słowo trafi do słownika, widać, w ilu utworach jest: „bat” bywa też w „batonie”, ale tylko z gwiazdką. */
  word.input.addEventListener('input', () => {
    clearTimeout(timer);
    ask?.abort();
    found.replaceChildren();
    const text = word.value.trim();
    if (text.length > 1) timer = setTimeout(() => look(text), WAIT_MS);
  });
  async function look(text) {
    const mine = ask = new AbortController();
    try {
      const r = await api.whereWord(text, mine.signal);
      if (signal.aborted || mine !== ask) return;
      found.replaceChildren(h('p', { text: r.tracks ? `Jest w ${plural(r.tracks, 'utworze', 'utworach', 'utworach')}, na przykład:` : 'Nie ma go teraz w żadnym tekście. Zadziała, gdy się pojawi.' }),
        r.samples.length ? h('ul.clean-list', r.samples.map((s) => h('li.clean-row', h('div.clean-what', h('div', { text: s.line }), h('a.muted', { href: `#/t/${s.track_id}`, text: `${s.artist || 'Nieznany wykonawca'} – ${s.title}` }))))) : '');
    } catch (e) { if (e.name !== 'AbortError' && !signal.aborted && e.status !== 422) failed(e, 'Nie udało się sprawdzić słowa'); }
  }

  bindForm(form, add, {
    check: () => [[word, !word.value.trim() && 'Wpisz słowo.']],
    send: async () => {
      const text = word.value.trim(), kind = what.value;
      const next = kind === SKIP ? { ...words, skip: [...words.skip, text] } : { ...words, mute: [...words.mute, { text, kind }] };
      try { await save(next, 'Dodano do słownika'); } catch (e) { if (e.status === 401) onUnauthorized(); throw e; }
      clearTimeout(timer);
      ask?.abort();
      word.input.value = '';
      found.replaceChildren();
      word.input.focus();
    },
    onError: (e) => (e.status === 422 ? [word, e.message] : null),
  });

  function draw() {
    add.disabled = false;
    const row = (text, note, rest) => {
      const gone = h('button.btn.sm', { type: 'button', testid: 'word-remove', 'aria-label': `Usuń ze słownika: ${text}`, text: 'Usuń' });
      gone.addEventListener('click', async () => {
        gone.disabled = true;
        try { await save(rest(), 'Usunięto ze słownika'); if (!signal.aborted) word.input.focus({ preventScroll: true }); } catch (e) { gone.disabled = false; if (!signal.aborted) failed(e, 'Nie udało się usunąć'); }
      });
      return h('li.clean-row', { testid: 'word-row' }, h('div.clean-what', h('b', { text }), note ? h('span.muted', { text: ` · ${note}` }) : null), gone);
    };
    const part = (title, rows, empty) => [h('h3', { text: title }), rows.length ? h('ul.clean-list', rows) : h('p.muted', { text: empty })];
    lists.replaceChildren(
      ...part('Wyciszane', words.mute.map((w) => row(w.text, KINDS[w.kind], () => ({ ...words, mute: words.mute.filter((x) => x !== w) }))), 'Nic nie dodano. Działa słownik Melodexa.'),
      ...part('Nie ruszaj', words.skip.map((w) => row(w, '', () => ({ ...words, skip: words.skip.filter((x) => x !== w) }))), 'Nic nie dodano.'));
  }

  const load = async () => {
    try { words = await api.contentWords(signal); draw(); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) onUnauthorized(); else lists.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  };
  load();
  addEventListener('melodex:words', load, { signal }); // słowo dopisane w przeglądzie wyciszeń

  return h('section.card-panel', { testid: 'settings-words' },
    h('div.panel-head', h('div', h('h2', { text: 'Własny słownik' }), h('p.muted', { text: 'Dopisz słowa, które mają być wyciszane, albo takie, których nie ruszać. Działa we wszystkich utworach.' }))),
    form, lists,
    h('p.note', icon('info'), h('span', { text: 'Po zmianie teksty sprawdzą się od nowa, a wersje utworów z tym słowem trzeba będzie przygotować jeszcze raz. Oznaczenia i miejsca poprawione ręcznie zostają.' })));
}
