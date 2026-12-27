// Układ Ustawień: wyszukiwarka, menu kategorii i panele. Panele powstają raz, zmienia się tylko ich widoczność,
// więc przełączenie kategorii nie gubi niezapisanych zmian.
import { h, plural, reducedMotion } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { CATEGORIES, SETTINGS, searchSettings } from './settings-index.js';

const HIT_MS = 2400;
const byId = (root, id) => root.querySelector(`[data-testid="${id}"]`);

/** `sections`: {id kategorii: [karty]}. Zwraca {el, update({cat}), setUnsaved(bool), setAlert(bool), reveal(target)}. */
export function settingsShell(sections, cat) {
  let current = null;
  let unsaved = false; // dotyczy Biblioteki, tylko ona ma wspólny pasek zapisu
  let wanted = null; // wynik wyszukiwania otwierany razem ze zmianą kategorii
  let seq = 0;

  const input = h('input.field', { type: 'search', id: 'settings-search', testid: 'settings-search', placeholder: 'np. hasło, limit miejsca, skanowanie', autocomplete: 'off', spellcheck: 'false' });
  const count = h('div.set-count', { role: 'status', testid: 'settings-count' });
  const results = h('div.set-results', { testid: 'settings-results' });
  const dot = h('span.set-dot', { title: 'Niezapisane zmiany', testid: 'settings-unsaved', hidden: true }, h('span.sr-only', { text: ' (niezapisane zmiany)' }));
  const alert = h('span.set-dot', { title: 'Problem z serwerem', testid: 'settings-alert', hidden: true }, h('span.sr-only', { text: ' (problem z serwerem)' }));
  const marks = { biblioteka: dot, system: alert };
  const links = CATEGORIES.map((c) => h('a.set-cat', { href: `#/settings/${c.id}`, testid: `settings-cat-${c.id}`, on: { click: (e) => leaveSearch(e, c.id) } },
    icon(c.icon), h('span', { text: c.name }), marks[c.id]));
  const panels = CATEGORIES.map((c) => h('div', { testid: `settings-panel-${c.id}` }, sections[c.id]));
  const el = h('div.set-layout',
    h('div.set-search', { role: 'search' }, h('label.label', { for: 'settings-search', text: 'Szukaj w ustawieniach' }),
      h('div.set-search-box', icon('search'), input), count),
    h('nav.set-nav', { 'aria-label': 'Kategorie ustawień' }, links),
    h('div.set-panels', results, panels));

  const drawDot = () => { dot.hidden = !unsaved || (!input.value.trim() && current === 'biblioteka'); };

  function draw() {
    const q = input.value.trim();
    CATEGORIES.forEach((c, i) => {
      panels[i].hidden = !!q || c.id !== current;
      if (c.id === current && !q) links[i].setAttribute('aria-current', 'page'); else links[i].removeAttribute('aria-current');
    });
    drawDot();
    results.hidden = !q;
    const found = searchSettings(q);
    count.textContent = q ? (found.length ? plural(found.length, 'wynik', 'wyniki', 'wyników') : 'Brak wyników') : '';
    results.replaceChildren(!found.length ? emptyState('search', 'Nic nie znaleziono', `Żadne ustawienie nie pasuje do „${q}”. Spróbuj innego słowa.`)
      : h('ul', found.map((s) => h('li', h('button.set-result', { type: 'button', testid: 'settings-result', on: { click: () => open(s) } },
        h('b', { text: s.title }), h('span.set-result-cat', { text: CATEGORIES.find((c) => c.id === s.cat).name }), h('span.muted', { text: s.text }))))));
  }

  function clear() { input.value = ''; seq++; }

  function leaveSearch(e, id) {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return; // nowa karta lub okno
    clear();
    draw();
    if (id === current) e.preventDefault(); // bez drugiego wpisu w historii dla tego samego widoku
  }

  function open(s) {
    clear();
    if (s.cat === current) { draw(); reveal(s); } else { wanted = s; location.hash = `#/settings/${s.cat}`; }
  }

  /** Przewija do ustawienia i przenosi na nie fokus. Karty wczytują się same: czekamy na tę i na wyższe, bo zmieniają układ. */
  function reveal(s) {
    const my = ++seq;
    const panel = panels[CATEGORIES.findIndex((c) => c.id === s.cat)];
    const section = byId(panel, s.section);
    const heading = section.querySelector('h2');
    heading.tabIndex = -1;
    const cards = [...panel.children].slice(0, [...panel.children].indexOf(section) + 1);
    const loading = () => cards.some((c) => byId(c, 'loading'));

    function land(target) {
      const box = target ? target.closest('.set-field, .pass-field, .pitch-dir') || target : section;
      (target && !target.disabled ? target : heading).focus({ preventScroll: true });
      el.querySelectorAll('.set-hit').forEach((x) => x.classList.remove('set-hit'));
      box.classList.add('set-hit');
      setTimeout(() => box.classList.remove('set-hit'), HIT_MS);
      box.scrollIntoView({ block: target ? 'center' : 'start', behavior: reducedMotion() ? 'auto' : 'smooth' });
    }
    const find = () => { // brak pola, np. bez kontenera separacji: zostaje sama karta
      const target = s.target && byId(section, s.target);
      return target && target.offsetParent !== null ? target : null;
    };
    if (!loading()) { land(find()); return; }
    land(null);
    const wait = new MutationObserver(() => {
      if (my !== seq) { wait.disconnect(); return; }
      if (loading()) return;
      wait.disconnect();
      // Karta ukryta do czasu wczytania nie przyjmuje fokusu, zostaje on wtedy na <body>. Ktoś poszedł dalej: nie zabieramy fokusu.
      if ([heading, document.body].includes(document.activeElement)) land(find());
    });
    wait.observe(panel, { childList: true, subtree: true });
  }

  input.addEventListener('input', () => { seq++; draw(); });
  el.addEventListener('keydown', (e) => {
    const list = [input, ...results.querySelectorAll('button')];
    const i = list.indexOf(document.activeElement);
    if (i < 0 || !input.value) return;
    if (e.key === 'Escape') { clear(); draw(); input.focus(); }
    else if (e.key === 'ArrowDown') list[Math.min(i + 1, list.length - 1)].focus();
    else if (e.key === 'ArrowUp') list[Math.max(i - 1, 0)].focus();
    else if (e.key === 'Enter' && i === 0) list[1]?.click();
    else return;
    e.preventDefault();
  });

  function show(id) {
    current = CATEGORIES.some((c) => c.id === id) ? id : CATEGORIES[0].id;
    draw();
  }
  show(cat);

  return {
    el,
    /** Zmiana adresu w obrębie Ustawień (menu, „Wstecz”, wynik wyszukiwania). */
    update(params) {
      clear();
      show(params.cat);
      const s = wanted;
      wanted = null;
      if (s) setTimeout(() => reveal(s)); // po przywróceniu pozycji przewinięcia przez router
    },
    setUnsaved(on) { unsaved = on; drawDot(); },
    setAlert(on) { alert.hidden = !on; },
    reveal(target) { open(SETTINGS.find((s) => s.target === target)); },
  };
}
