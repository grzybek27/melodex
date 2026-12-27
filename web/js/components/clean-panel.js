// „Bez wybranych treści” na stronie utworu: jeden wybór rodzajów dla odsłuchu i pliku, oraz lista miejsc dla administratora. I karta w ustawieniach konta.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, clamp } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { onDownloadClick } from './actions.js';
import { actionFailed } from './track-actions.js';
import { KINDS } from './content-mark.js';
import { cleanPlaces } from './clean-places.js';
import { cleanDefault, cleanKinds, cleanOn, cleanStep, cleanSummary, pickClean, rememberClean } from '../clean.js';
import { player } from '../player.js';
import { isPreview } from '../demo.js';
import { session } from '../session.js';

const POLL_MS = 2000;
const busy = (s) => s.status === 'queued' || s.status === 'processing';

/** Pola wyboru rodzajów treści. mark(ids) dopisuje, które z nich są w tekście utworu. */
function kindPicker(legend, prefix, chosen, onChange) {
  const boxes = Object.entries(KINDS).map(([id, name]) => ({ id, name, note: h('span.muted', { hidden: true, text: ' · jest w tekście' }), el: h('input', { type: 'checkbox', testid: `${prefix}-${id}`, checked: chosen.includes(id), on: { change: () => onChange() } }) }));
  const el = h('fieldset.plain.content-kinds', h('legend', { text: legend }), boxes.map((b) => h('label.check-line', b.el, h('span', b.name, b.note))));
  return { el, get: () => boxes.filter((b) => b.el.checked).map((b) => b.id), set: (ids) => boxes.forEach((b) => { b.el.checked = ids.includes(b.id); }), mark: (ids) => boxes.forEach((b) => { b.note.hidden = !ids.includes(b.id); }) };
}

export function cleanPanel(t, signal, cleanups) {
  const has = (f) => session.features.has(f), full = session.canDownload;
  const listens = has('clean'), saves = has('cleanmix') && full;
  let alive = true, state = null, wanted = false, timer = 0, later = 0, seq = 0;

  // Kto ma już wybór dla wszystkich utworów, widzi ten wybór. Pozostali: to, co jest w tym utworze; wulgaryzmy zawsze, bo zaznaczone na zapas niczego nie psują.
  const present = t.content?.checked ? t.content.kinds : [];
  let own = cleanDefault();
  const kinds = kindPicker('Co wyciszyć', 'clean-kind', own ? cleanKinds(t.id) : ['vulgar', ...present], () => { own = true; changed(true); });
  kinds.mark(present);
  const box = h('input', { type: 'checkbox', testid: 'clean-switch', checked: cleanOn(t.id) });
  const always = session.user ? null : h('input', { type: 'checkbox', testid: 'clean-always', checked: cleanDefault() });
  const playText = h('span'), saveText = h('span', { text: 'Pobierz' });
  const play = h('button.btn.primary', { type: 'button', testid: 'clean-play' }, playText);
  const save = h('button.btn', { type: 'button', testid: 'clean-download' }, icon('download'), saveText);
  const make = h('button.btn.primary', { type: 'button', testid: 'clean-make', hidden: true }, icon('refresh'), h('span', { text: 'Przygotuj' }));
  const text = h('p.muted', { role: 'status', testid: 'clean-status' });
  const bar = h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp przygotowania', hidden: true }, h('i'));

  /** Gra właśnie ta strona, w wersji bez wybranych treści. */
  const mine = () => box.checked && player.current?.id === t.id && !isPreview(player.current) && player.original !== t.id;
  function drawPlay() {
    const on = mine() && player.active;
    play.replaceChildren(icon(on ? 'pause' : 'play'), playText);
    playText.textContent = on ? 'Wstrzymaj' : 'Posłuchaj';
  }

  function say(message) { seq++; clearTimeout(timer); text.textContent = message; bar.hidden = make.hidden = true; }

  /** Stan z serwera. Drogie kroki (rozpoznanie, rozdzielenie) mają jeden przycisk „Przygotuj”; sam plik robi się przy odsłuchu albo pobraniu. */
  function show(s) {
    state = s;
    if (s.present) kinds.mark(s.present);
    if (s.present?.some((k) => !kinds.get().includes(k)) && !own && !busy(s)) { // dopiero rozpoznany tekst pokazał, co w nim jest
      kinds.set(['vulgar', ...s.present]);
      if (box.checked) pickClean(t.id, true, kinds.get());
      load();
      return;
    }
    const on = busy(s), pct = Math.round(clamp(s.progress || 0, 0, 1) * 100), waiting = s.status === 'queued' || !pct;
    const costly = ['none', 'unchecked', 'error'].includes(s.status) && (s.status === 'error' || s.missing?.length > 0 || !s.can_order);
    text.textContent = on ? `${cleanStep(s)}. Możesz zamknąć stronę, praca trwa dalej.`
      : s.status === 'none' && !costly ? 'Możesz słuchać od razu. Przed pierwszym odsłuchem serwer przez chwilę przygotuje tę wersję.' : cleanSummary(s);
    bar.hidden = !on;
    bar.classList.toggle('indeterminate', waiting);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = waiting ? '' : `${pct}%`;
    make.hidden = !costly || !s.can_order;
    make.lastElementChild.textContent = s.status === 'error' ? 'Spróbuj ponownie' : 'Przygotuj';
    const possible = !costly && s.status !== 'failed' && (!on || s.step === 'mix');
    play.disabled = !possible;
    save.disabled = !possible || on || s.status === 'clean';
    save.toggleAttribute('aria-busy', on && wanted);
    saveText.textContent = on && wanted ? 'Przygotowuję…' : 'Pobierz';
    clearTimeout(timer);
    if (on) { timer = setTimeout(load, POLL_MS); return; }
    if (wanted && s.status === 'ready') download(s);
    wanted = false;
  }
  async function run(send, fails = 0) {
    const mine = ++seq;
    clearTimeout(timer);
    try { const s = await send(); if (alive && mine === seq) show(s); } catch (e) {
      if (!alive || mine !== seq || e.name === 'AbortError') return;
      if (e.status === 0 && fails < 5) { timer = setTimeout(() => run(send, fails + 1), POLL_MS * 2); return; }
      show({ status: 'failed', message: e.message });
    }
  }
  const load = () => run(() => api.clean(t.id, { kinds: kinds.get() }, signal));
  const order = () => { make.hidden = true; run(() => api.orderClean(t.id, { kinds: kinds.get() })); };

  function download(s) {
    const a = h('a', { href: s.download_url, download: '', hidden: true });
    a.addEventListener('click', (e) => onDownloadClick(e, { ...t, title: `${t.title} (${s.label})`, download_url: s.download_url }));
    document.body.append(a);
    a.click();
    a.remove();
  }

  /** Kto słucha demo, tego dotyczy tylko fragment. */
  const demoText = (i) => say(i.status === 'refused' ? i.message : i.start == null ? '' : i.muted || i.unplaced ? cleanSummary({ ...i, status: 'ready' }) : 'W tym fragmencie automat nic nie znalazł. Mógł coś przeoczyć.');
  function refresh() {
    const list = kinds.get();
    if (!list.length) { say('Zaznacz, co ma być wyciszone.'); play.disabled = save.disabled = true; return; }
    if (full) { load(); return; }
    play.disabled = false;
    const mine = ++seq;
    api.demoInfo(t.id, 0, '', list).then((i) => { if (alive && mine === seq) demoText(i); }).catch((e) => { if (alive && mine === seq) say(e.message); });
  }

  /** `soon`: przy klikaniu kilku rodzajów pod rząd grający utwór zmienia wersję raz, po ostatnim. */
  function changed(soon = false) {
    wanted = false;
    if (listens) {
      pickClean(t.id, box.checked, kinds.get());
      if (always?.checked) rememberClean(true, kinds.get());
      clearTimeout(later);
      if (!soon) player.switchClean(t.id);
      else if (box.checked && kinds.get().length) later = setTimeout(() => player.switchClean(t.id), 700);
    }
    refresh();
    drawPlay();
  }
  box.addEventListener('change', () => changed());
  always?.addEventListener('change', () => {
    rememberClean(always.checked, kinds.get());
    if (always.checked && !box.checked) { box.checked = true; changed(); }
  });
  play.addEventListener('click', () => {
    if (mine()) { player.toggle(); return; }
    clearTimeout(later);
    box.checked = true;
    pickClean(t.id, true, kinds.get());
    const same = player.current?.id === t.id && !isPreview(player.current) && player.active;
    player.switchClean(t.id); // grający oryginał przechodzi na tę wersję od tej samej chwili
    if (!same) player.playTrack(t);
  });
  make.addEventListener('click', order);
  save.addEventListener('click', () => {
    if (state?.status === 'ready') { download(state); return; }
    wanted = true;
    save.disabled = true;
    order();
  });

  const onDemo = (e) => { if (!full && e.detail.id === t.id && 'muted' in e.detail.info) demoText(e.detail.info); };
  const onTrack = () => {
    drawPlay();
    if (full && player.current?.id === t.id && state?.status === 'none') load(); // odsłuch zlecił brakujący plik
  };
  const subs = [['demo', onDemo], ['state', drawPlay], ['track', onTrack]];
  subs.forEach(([ev, fn]) => player.addEventListener(ev, fn));
  cleanups.push(() => { alive = false; clearTimeout(timer); clearTimeout(later); subs.forEach(([ev, fn]) => player.removeEventListener(ev, fn)); pickClean(null); });

  const panel = h('section.card-panel.clean-panel', { testid: 'clean-panel' }, h('h2', { text: 'Bez wybranych treści' }),
    h('p.muted', { text: `Na czas niechcianych słów cichnie sam wokal, a muzyka gra dalej. Wulgaryzmy znikają jako pojedyncze słowa, pozostałe treści całymi wersami.${listens && saves ? ' Słuchasz bez pobierania, a plik zapisujesz tylko wtedy, gdy chcesz.' : ''}` }),
    kinds.el, h('div.set-actions', make, listens ? play : null, saves ? save : null), h('div.clean-state', text, bar),
    listens ? h('label.check-row', box, h('span', h('b', { text: 'Graj ten utwór w tej wersji' }),
      h('span.muted', 'Dotyczy odtwarzacza na tej stronie.', session.user ? [' Dla wszystkich utworów włączysz to w ', h('a', { href: '#/me/konto', text: 'ustawieniach konta' }), '.'] : null))) : null,
    listens && always ? h('label.check-row', always, h('span', h('b', { text: 'Tak samo dla wszystkich utworów' }), h('span.muted', { text: 'Zapamiętamy wybór w tej przeglądarce.' }))) : null);
  if (session.isAdmin) panel.append(cleanPlaces(t, signal, refresh));
  drawPlay();
  refresh();
  return panel;
}

/** Ustawienie konta, od razu zapisywane. */
export function cleanCard() {
  const box = h('input', { type: 'checkbox', testid: 'clean-default', checked: cleanDefault() });
  const kinds = kindPicker('Co wyciszać', 'clean-default-kind', cleanKinds(null), () => save(false));
  let last = kinds.get();
  kinds.el.hidden = !box.checked;
  async function save(toggled) {
    const list = kinds.get();
    if (!list.length) { kinds.set(last); toast('Zostaw przynajmniej jeden rodzaj albo wyłącz całość.'); return; }
    const inputs = [box, ...kinds.el.querySelectorAll('input')], back = document.activeElement;
    inputs.forEach((x) => { x.disabled = true; });
    try {
      session.setUser(await accounts.saveClean(box.checked, list));
      last = list;
      player.switchClean();
      if (toggled) toast(box.checked ? 'Utwory będą grały bez wybranych treści' : 'Utwory będą grały w oryginale', { type: 'ok' });
    } catch (e) { if (toggled) box.checked = !box.checked; kinds.set(last); actionFailed(e, 'Nie udało się zapisać'); } finally {
      inputs.forEach((x) => { x.disabled = false; });
      kinds.el.hidden = !box.checked;
      back?.focus();
    }
  }
  box.addEventListener('change', () => save(true));
  return h('section.card-panel.clean-card', { testid: 'clean-card' }, h('h2', { text: 'Odtwarzanie' }),
    h('label.check-row', box, h('span', h('b', { text: 'Odtwarzaj bez wybranych treści' }),
      h('span.muted', { text: 'Na czas takich słów wokal cichnie, a muzyka gra dalej. Gdy utwór nie ma takiej wersji albo nie jest sprawdzony, zapytamy, czy zagrać oryginał. Automat może coś przeoczyć.' }))), kinds.el);
}
