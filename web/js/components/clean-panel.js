// „Bez wybranych treści” na stronie utworu: przełącznik odsłuchu, plik do pobrania i lista miejsc dla administratora. Oraz karta w ustawieniach konta.
import { api } from '../api.js';
import { accounts } from '../accounts-api.js';
import { h, clamp, store } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { onDownloadClick } from './actions.js';
import { actionFailed } from './track-actions.js';
import { KINDS } from './content-mark.js';
import { cleanPlaces } from './clean-places.js';
import { cleanDefault, cleanOn, cleanStep, cleanSummary, pickClean } from '../clean.js';
import { player } from '../player.js';
import { session } from '../session.js';

const POLL_MS = 2000;
const busy = (s) => s.status === 'queued' || s.status === 'processing';

export function cleanPanel(t, signal, cleanups) {
  const has = (f) => session.features.has(f), jobs = [];
  let alive = true;
  cleanups.push(() => { alive = false; jobs.forEach((j) => j.stop()); pickClean(null); });

  /** Stan jednej wersji (`kinds()`): opis, postęp i „Przygotuj”. onState dostaje każdą odpowiedź serwera. */
  function follow(testid, kinds, onState = () => {}) {
    const text = h('p.muted', { role: 'status', testid: `${testid}-status` });
    const bar = h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp przygotowania', hidden: true }, h('i'));
    const make = h('button.btn', { type: 'button', testid: `${testid}-make`, hidden: true, on: { click: () => order() } }, icon('refresh'), h('span', { text: 'Przygotuj' }));
    let timer = 0, seq = 0;
    const show = (s) => {
      const on = busy(s), pct = Math.round(clamp(s.progress || 0, 0, 1) * 100), waiting = s.status === 'queued' || !pct;
      text.textContent = on ? `${cleanStep(s)}. Możesz zamknąć stronę, praca trwa dalej.` : cleanSummary(s);
      bar.hidden = !on;
      bar.classList.toggle('indeterminate', waiting);
      bar.setAttribute('aria-valuenow', String(pct));
      bar.firstElementChild.style.width = waiting ? '' : `${pct}%`;
      make.hidden = on || !s.can_order || !['none', 'unchecked', 'error'].includes(s.status) || !make.dataset.own;
      make.lastElementChild.textContent = s.status === 'error' ? 'Spróbuj ponownie' : 'Przygotuj';
      onState(s);
      clearTimeout(timer);
      if (on) timer = setTimeout(() => load(), POLL_MS);
    };
    async function run(send, fails = 0) {
      const mine = ++seq;
      clearTimeout(timer);
      try { const s = await send(); if (alive && mine === seq) show(s); return s; } catch (e) {
        if (!alive || mine !== seq || e.name === 'AbortError') return null;
        if (e.status === 0 && fails < 5) timer = setTimeout(() => run(send, fails + 1), POLL_MS * 2);
        else { text.textContent = e.message; bar.hidden = true; onState({ status: 'failed' }); }
        return null;
      }
    }
    const load = () => run(() => api.clean(t.id, { kinds: kinds() }, signal));
    const order = () => { make.hidden = true; return run(() => api.orderClean(t.id, { kinds: kinds() })); };
    const job = { el: h('div.clean-state', text, bar, make), make, load, order, stop: () => clearTimeout(timer), say: (m) => { seq++; clearTimeout(timer); text.textContent = m; bar.hidden = make.hidden = true; } };
    jobs.push(job);
    return job;
  }

  const panel = h('section.card-panel.clean-panel', { testid: 'clean-panel' }, h('h2', { text: 'Bez wybranych treści' }),
    h('p.muted', { text: 'Na czas niechcianych słów cichnie sam wokal, a muzyka gra dalej.' }));

  // ---------- odsłuch ----------
  let listen = null;
  if (has('clean')) {
    const box = h('input', { type: 'checkbox', testid: 'clean-switch', checked: cleanOn(t.id) });
    listen = follow('clean', () => ['vulgar'], () => {});
    listen.make.dataset.own = '1';
    box.addEventListener('change', () => {
      if (session.user) pickClean(t.id, box.checked); else store.set('clean', box.checked); // gość nie ma ustawień konta
      player.switchClean(t.id);
      refresh();
    });
    panel.append(h('label.check-row', box, h('span', h('b', { text: 'Bez wulgaryzmów' }),
      h('span.muted', { text: session.user ? 'Tylko dla tego utworu. Na stałe włączysz to w ustawieniach konta.' : 'Zapamiętamy to w tej przeglądarce dla wszystkich utworów.' }))), listen.el);
    // Kto słucha demo, tego dotyczy tylko fragment.
    const demoText = (i) => {
      if (session.canDownload) return;
      listen.say(i.status === 'refused' ? i.message : i.start == null ? '' : i.muted || i.unplaced ? cleanSummary({ ...i, status: 'ready' }) : 'W tym fragmencie automat nic nie znalazł. Mógł coś przeoczyć.');
    };
    listen.refresh = () => {
      if (session.canDownload) { listen.load(); return; }
      if (!box.checked) { listen.say(''); return; }
      api.demoInfo(t.id, 0, '', true).then((i) => { if (alive) demoText(i); }).catch((e) => { if (alive) listen.say(e.message); });
    };
    const onDemo = (e) => { if (e.detail.id === t.id && 'muted' in e.detail.info) demoText(e.detail.info); };
    player.addEventListener('demo', onDemo);
    cleanups.push(() => player.removeEventListener('demo', onDemo));
  }

  // ---------- pobieranie ----------
  let file = null;
  if (has('cleanmix') && session.canDownload) {
    const boxes = Object.entries(KINDS).map(([id, name]) => ({ id, name, el: h('input', { type: 'checkbox', testid: `clean-kind-${id}`, checked: id === 'vulgar' }) }));
    const chosen = () => boxes.filter((b) => b.el.checked).map((b) => b.id);
    const label = h('span', { text: 'Pobierz bez wybranych treści' });
    const button = h('button.btn.primary', { type: 'button', testid: 'clean-download' }, icon('download'), label);
    let state = null, wanted = false;
    const save = (s) => {
      const a = h('a', { href: s.download_url, download: '', hidden: true });
      a.addEventListener('click', (e) => onDownloadClick(e, { ...t, title: `${t.title} (${s.label})`, download_url: s.download_url }));
      document.body.append(a);
      a.click();
      a.remove();
    };
    file = follow('clean-file', chosen, (s) => {
      state = s;
      const on = busy(s);
      button.toggleAttribute('aria-busy', on);
      label.textContent = on ? 'Przygotowuję…' : s.status === 'ready' || !s.can_order || !s.missing?.length ? 'Pobierz bez wybranych treści' : 'Przygotuj i pobierz';
      button.disabled = on || !(s.status === 'ready' || s.can_order);
      if (s.status === 'clean') file.say('Automat nie znalazł wybranych treści, więc nie ma czego wyciszać. Mógł coś przeoczyć.');
      if (on || !wanted) return;
      wanted = false;
      if (s.status === 'ready') save(s);
    });
    const check = () => {
      wanted = false;
      if (chosen().length) { file.load(); return; }
      button.disabled = true;
      file.say('Zaznacz, co ma być wyciszone.');
    };
    boxes.forEach((b) => b.el.addEventListener('change', check));
    button.addEventListener('click', () => {
      if (state?.status === 'ready') { save(state); return; }
      wanted = true;
      button.disabled = true;
      file.order();
    });
    file.refresh = check;
    panel.append(h('fieldset.plain.content-kinds', h('legend', { text: 'Co wyciszyć w pliku do pobrania' }), boxes.map((b) => h('label.check-line', b.el, h('span', { text: b.name })))),
      h('p.muted', { text: 'Wulgaryzmy znikają jako pojedyncze słowa, pozostałe treści całymi wersami.' }), h('div.set-actions', button), file.el);
  }

  const refresh = () => { listen?.refresh(); file?.refresh(); };
  if (session.isAdmin) panel.append(cleanPlaces(t, signal, refresh));
  refresh();
  return panel;
}

/** Ustawienie konta, od razu zapisywane. */
export function cleanCard() {
  const box = h('input', { type: 'checkbox', testid: 'clean-default', checked: cleanDefault() });
  box.addEventListener('change', async () => {
    box.disabled = true;
    try {
      session.setUser(await accounts.saveClean(box.checked));
      player.switchClean();
      toast(box.checked ? 'Utwory będą grały bez wulgaryzmów' : 'Utwory będą grały w oryginale', { type: 'ok' });
    } catch (e) { box.checked = !box.checked; actionFailed(e, 'Nie udało się zapisać'); } finally { box.disabled = false; box.focus(); }
  });
  return h('section.card-panel', { testid: 'clean-card' }, h('h2', { text: 'Odtwarzanie' }),
    h('label.check-row', box, h('span', h('b', { text: 'Odtwarzaj bez wulgaryzmów' }),
      h('span.muted', { text: 'Na czas takich słów wokal cichnie, a muzyka gra dalej. Gdy utwór nie ma takiej wersji albo nie jest sprawdzony, zapytamy, czy zagrać oryginał. Automat może coś przeoczyć.' }))));
}
