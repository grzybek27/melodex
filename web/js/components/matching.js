// „Co pasuje do tego utworu”: co zagrać następne, czyli zgodna tonacja i podobne tempo (docs/API.md, /api/tracks/{id}/matches).
import { api } from '../api.js';
import { h } from '../util.js';
import { section } from './ui.js';
import { productCard } from './product.js';
import { bpmText } from './bpm.js';
import { session } from '../session.js';
import { knownKey } from '../views/pitch.js';

const TITLE = 'Co pasuje do tego utworu', LIMIT = 12;
const PACE = { same: 'podobne tempo', half: 'połowa tempa', double: 'podwójne tempo' };

/** Dlaczego pasuje, krótko na kafelek: „Ta sama tonacja, 126 BPM”. Nazwa tonacji i liczba zostają w całości w jednej linijce. */
function fitNote({ key, relation, bpm, pace }) {
  const whole = (text) => h('span', { text });
  const parts = [
    key && (relation === 'same' ? 'Ta sama tonacja' : ['Zgodna tonacja: ', whole(key.name)]),
    pace && (!key ? PACE[pace].replace(/^./, (c) => c.toUpperCase()) : pace !== 'same' && PACE[pace]),
    bpm && whole(bpmText({ value: bpm, sure: true })),
  ];
  return parts.filter(Boolean).map((part, i) => (i ? [', ', part] : part));
}

/** Po czym dobraliśmy. `key` i `tempo`: used | unsure | unknown | off (wyłączone, o tym słuchaczowi nie mówimy). */
function why({ key, tempo }) {
  if (key === 'used' && tempo === 'used') return 'Mają zgodną tonację i podobne tempo, więc dobrze brzmią zaraz po tym utworze.';
  if (tempo === 'used') {
    return { unknown: 'Nie znamy jeszcze tonacji tego utworu, więc dobieramy po tempie.', unsure: 'Nie mamy pewności co do tonacji tego utworu, więc dobieramy po tempie.' }[key]
      || 'Mają podobne tempo, więc łatwo zagrać je zaraz po tym utworze.';
  }
  return { unknown: 'Nie znamy tempa tego utworu, więc dobieramy po tonacji.', unsure: 'Nie mamy pewności co do tempa tego utworu, więc dobieramy po tonacji.' }[tempo]
    || 'Mają zgodną tonację, więc dobrze brzmią zaraz po tym utworze.';
}

/** Dlaczego jest pusto; mówimy to tylko administratorowi. */
function empty({ key, tempo }) {
  if (key === 'used' || tempo === 'used') return 'Na razie nic tu nie pasuje. Im więcej utworów ma rozpoznaną tonację i tempo, tym więcej podpowiedzi.';
  const missing = key === 'off' ? 'tempa' : tempo === 'off' ? 'tonacji' : 'ani tonacji, ani tempa';
  return `Nie znamy na pewno ${missing} tego utworu, więc nie mamy po czym dobierać.`;
}

function draw(r) {
  if (r.items.length) {
    return section(TITLE, [h('p.muted.section-note', { testid: 'matching-why', text: why(r) }),
      h('div.pshelf', r.items.map((x) => productCard(x, { note: fitNote(x.fit) })))], { testid: 'matching' });
  }
  if (!session.isAdmin || (r.key === 'off' && r.tempo === 'off')) return null; // klient nie widzi pustej sekcji
  return section(TITLE, h('p.muted.section-note', { testid: 'matching-empty' }, empty(r), ' Klienci nie widzą tej części, dopóki jest pusta. ',
    r.key === 'off' ? null : ['Tonacje całej biblioteki rozpoznasz w Ustawieniach: ', h('a', { href: '#/settings/dzwiek', testid: 'matching-prepare-link', text: 'Dźwięk → Przygotowywanie na zapas' }), '.']), { testid: 'matching' });
}

/** Wypełnia `host`. Podpowiedzi zmieniają się razem z tempem i tonacją rozpoznanymi albo poprawionymi na tej stronie. */
export function matchingSection(host, t, signal) {
  let shown = '', tempo = '', key, turn = 0, timer = 0;

  async function load() {
    const my = ++turn;
    tempo = JSON.stringify(t.bpm);
    try {
      const r = await api.matches(t.id, LIMIT, signal);
      const next = JSON.stringify([r.key, r.tempo, r.items.map((x) => [x.id, x.fit])]);
      if (my !== turn || next === shown || host.contains(document.activeElement)) return; // nie zabieramy kafelków spod palców
      shown = next;
      host.replaceChildren(...[draw(r)].filter(Boolean));
    } catch (e) { if (e.name !== 'AbortError') console.warn(e); } // błąd jednej sekcji nie psuje reszty strony
  }
  const again = () => { clearTimeout(timer); timer = setTimeout(load, 300); };
  document.addEventListener('melodex:bpm', (e) => { if (e.detail === t.id && JSON.stringify(t.bpm) !== tempo) again(); }, { signal });
  document.addEventListener('melodex:key', (e) => {
    if (e.detail !== t.id) return;
    const before = key;
    key = knownKey(t.id);
    if (before || (key && before === null)) again(); // przy pierwszym zdarzeniu strona pokazuje to, co serwer już wiedział
  }, { signal });
  signal.addEventListener('abort', () => clearTimeout(timer));
  load();
}
