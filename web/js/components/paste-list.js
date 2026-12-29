// Lista z wklejonego spisu: człowiek wkleja tytuły, serwer szuka ich w katalogu, a niepewne trafienia rozstrzyga się na miejscu.
import { accounts } from '../accounts-api.js';
import { h, fmtTime, nTracks } from '../util.js';
import { session } from '../session.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { field, bindForm, required } from './form.js';
import { createWithTracks } from './list-files.js';
import { toast } from './toast.js';

const MAX_LINES = 300, MAX_REQUESTS = 50;
const name = (t) => [t.artist, t.title].filter(Boolean).join(' – ');

export function pasteDialog(onDone) {
  let turn = 0, sent = false;
  const made = {};
  const text = field('paste-text', 'Spis utworów', { multiline: true, rows: 9, autofocus: true, placeholder: '1. Ed Sheeran – Perfect\n2. Dancing Queen ABBA\nWaterloo', spellcheck: 'false',
    hint: 'Każdy utwór w osobnym wierszu, najlepiej wykonawca i tytuł w dowolnej kolejności. Numery i czasy na początku lub końcu nie przeszkadzają.' });
  const search = h('button.btn.primary', { type: 'submit', testid: 'paste-search' }, icon('search'), 'Szukaj w katalogu');
  const first = h('form.dialog-form', { testid: 'paste-form', novalidate: true }, text.el, search);
  const second = h('div', { testid: 'paste-result', hidden: true });
  const rowsOf = () => text.value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  bindForm(first, search, {
    check: () => [[text, !rowsOf().length ? 'Wklej przynajmniej jeden tytuł.' : rowsOf().length > MAX_LINES && `Naraz można wkleić najwyżej ${MAX_LINES} wierszy, a tu jest ${rowsOf().length}.`]],
    send: async () => {
      const mine = ++turn, { items } = await accounts.pasteList(rowsOf());
      if (mine !== turn) return;
      if (!items.length) { text.setError('Nie widzę tu żadnego tytułu.'); return; }
      result(items);
    },
  });

  function show(step) { first.hidden = step !== 1; second.hidden = step !== 2; }

  function result(items) {
    const missing = items.filter((x) => !x.tracks.length), chosen = new Map(items.map((x) => [x, x.choice]));
    const ids = () => [...new Set([...chosen.values()].filter(Boolean))];
    const count = h('p', { role: 'status', testid: 'paste-count' });
    const row = (x) => {
      const only = x.tracks.length === 1 && x.choice === x.tracks[0].id;
      const li = h('li.paste-row', { testid: 'paste-row' });
      const mark = h('span.paste-mark', { 'aria-hidden': 'true' });
      const what = h('div.paste-what', h('span.t-sub', { text: x.text }));
      if (!x.tracks.length) what.prepend(h('b', { text: 'Nie ma w katalogu' }));
      else if (only) what.prepend(h('b', { text: name(x.tracks[0]) }));
      else {
        const pick = h('select.field', { testid: 'paste-pick', 'aria-label': `Utwór dla wiersza „${x.text}”` }, h('option', { value: '', text: 'Wybierz albo pomiń' }),
          x.tracks.map((t) => h('option', { value: t.id, text: `${name(t)} (${fmtTime(t.duration)})` })));
        pick.value = x.choice || '';
        pick.addEventListener('change', () => { chosen.set(x, Number(pick.value) || null); draw(); });
        what.append(pick);
      }
      const paint = () => { const on = !!chosen.get(x); li.dataset.state = on ? 'found' : x.tracks.length ? 'pick' : 'missing'; mark.replaceChildren(icon(on ? 'check' : x.tracks.length ? 'info' : 'close')); };
      li.append(mark, what);
      return { li, paint };
    };
    const rows = items.map(row);
    const title = field('paste-name', 'Nazwa listy', { maxlength: 80, autocomplete: 'off' });
    const save = h('button.btn.primary', { type: 'submit', testid: 'paste-save' });
    const canAsk = session.features.has('requests') && missing.length > 0 && !sent;
    const ask = canAsk && h('input', { type: 'checkbox', testid: 'paste-ask' });
    const askBox = ask && h('label.check-line', ask, h('span', { text: missing.length > MAX_REQUESTS ? `Zgłoś obsłudze pierwsze ${MAX_REQUESTS} brakujących utworów` : `Zgłoś obsłudze brakujące utwory (${missing.length})` }));
    const again = h('button.btn.ghost', { type: 'button', testid: 'paste-back', text: 'Popraw spis' });
    again.addEventListener('click', () => { turn++; show(1); text.input.focus(); });
    const form = h('form.dialog-form', { testid: 'paste-save-form', novalidate: true }, title.el, askBox || null, save, again);
    const send = async () => {
      if (ask?.checked && !sent) {
        const r = await accounts.requestMany(missing.slice(0, MAX_REQUESTS).map((x) => ({ title: x.title.slice(0, 200), artist: (x.artist || '').slice(0, 200) })));
        sent = true; ask.disabled = true;
        toast(r.left ? `Zgłoszono ${r.sent}. Pozostałe (${r.left}) nie zmieściły się w limicie zgłoszeń.` : `Zgłoszono brakujące utwory: ${r.sent}`, { type: 'ok', timeout: 6000 });
      }
      if (!ids().length) { m.close(); return; }
      const l = await createWithTracks({ name: title.value.trim(), description: '' }, ids(), made);
      m.close();
      onDone(l);
    };
    bindForm(form, save, { check: () => (ids().length ? [required(title, 'Wpisz nazwę listy.')] : []), send });
    function draw() {
      const n = ids().length, open = items.filter((x) => x.tracks.length && !chosen.get(x)).length;
      rows.forEach((r) => r.paint());
      count.replaceChildren(h('b', { text: `Na liście: ${nTracks(n)}.` }), open ? ` Do wyboru: ${open}.` : '', missing.length ? ` Nie ma w katalogu: ${missing.length}.` : '');
      title.el.hidden = !n;
      save.replaceChildren(icon('check'), n ? `Utwórz listę (${nTracks(n)})` : 'Wyślij zgłoszenia');
      save.hidden = !n && !ask?.checked;
    }
    ask?.addEventListener('change', draw);
    second.replaceChildren(count, h('ul.paste-rows', { testid: 'paste-rows', tabindex: '0', 'aria-label': 'Wynik wyszukiwania' }, rows.map((r) => r.li)), form);
    draw();
    show(2);
    (ids().length ? title.input : again).focus();
  }

  const m = openModal({ title: 'Ułóż listę ze spisu', testid: 'paste-dialog', wide: true, onClose: () => { turn++; }, body: [first, second] });
}
