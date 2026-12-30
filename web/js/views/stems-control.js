// Ustawienia → „Kontener separacji”: stan i sterowanie, modele, ustawienia (docs/API.md, „Ustawienia separacji”).
// Lista gotowych ścieżek jest w stems-results.js, a kolejka ma własną kategorię (stems-queue.js).
import { api } from '../api.js';
import { h, clamp, fmtNum, fmtSize } from '../util.js';
import { icon } from '../components/icons.js';
import { confirmDialog } from '../components/lists.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { stemsResults } from './stems-results.js';

const INSTALL_CMD = 'bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex-stems/main/ct/melodex-stems.sh)"';
const BUSY_MS = 2000, IDLE_MS = 5000, RESTART_LIMIT = 90e3;
const OUTPUTS = [['flac', 'FLAC (bezstratny)'], ['mp3_320', 'MP3 320 kb/s']];
const CACHE = [2048, 4096, 8192, 12288, 16384, 32768, 65536];
const STATES = { online: 'Działa', offline: 'Nie odpowiada', not_installed: 'Niezainstalowany' };
const GB = 1024 ** 3;
const gb = (bytes) => `${fmtNum(Math.round((bytes / GB) * 10) / 10)} GB`;
const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };
const note = (...parts) => h('p.note', icon('info'), h('span', ...parts));

/** Czym różnią się modele, z naszych pomiarów (model.py w Melodex Stems). Nieznany model z nowszego kontenera pokaże samą nazwę. */
const CHOICES = {
  kim: ['Podstawowy', 'Najwierniej oddaje muzykę. Przy głośnym śpiewie w podkładzie może zostać cichy ślad wokalu.'],
  duality: ['Czystszy podkład', 'Zostawia w podkładzie dużo mniej wokalu, a muzykę oddaje odrobinę mniej wiernie. Trwa tyle samo.'],
};
const LYRICS = { cohere: 'Rozpoznaje teksty, także w tle. 14 języków.', whisper: 'Rozpoznaje teksty w ok. 100 językach. Wybierasz go przy utworze.' };

/** Cztery karty korzystają z jednego stanu kontenera, odświeżanego tylko wtedy, gdy je widać. */
export function stemsCards(signal, onUnauthorized) {
  let state = null, timer = 0, seq = 0, restarting = 0;
  const views = [control(), models(), settings()];
  const results = stemsResults(signal, onUnauthorized);
  const cards = [...views.map((v) => v.el), results];
  const head = views[0].el;

  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function apply(s) {
    state = s;
    for (const v of views) v.draw(s);
  }
  const visible = () => !document.hidden && head.offsetParent !== null;
  async function refresh() {
    clearTimeout(timer);
    if (signal.aborted || !visible()) return;
    const mine = ++seq;
    try {
      const s = await api.stemsSettings();
      if (signal.aborted || mine !== seq) return;
      if (restarting && (s.state === 'online' || Date.now() > restarting)) {
        if (s.state === 'online') toast('Kontener separacji działa ponownie', { type: 'ok' }); else toast('Usługa separacji nie wróciła. Sprawdź kontener na hoście Proxmox.', { type: 'error', timeout: 8000 });
        restarting = 0;
      }
      apply(s);
    } catch (e) {
      if (signal.aborted || mine !== seq) return;
      if (e.status === 401) { onUnauthorized(); return; }
      if (!state) for (const v of views) v.fail(e.message); // później zostaje ostatni znany stan
    }
    clearTimeout(timer);
    timer = setTimeout(refresh, restarting || state?.worker?.models?.some((m) => m.download?.active) ? BUSY_MS : IDLE_MS);
  }
  /** Zmiana i od razu nowy stan; wysłane wcześniej odświeżenie nie może jej cofnąć. */
  async function change(run, msg) {
    seq++;
    clearTimeout(timer);
    try { const r = await run(); if (r?.state) apply(r); return true; } catch (e) { failed(e, msg); return false; } finally { refresh(); }
  }

  // ---------- stan i sterowanie ----------
  function control() {
    const tiles = {};
    const tile = (id, label) => {
      const value = h('b'), el = h('div.scan-stat', { testid: `stems-tile-${id}` }, value, h('span', { text: label }));
      tiles[id] = (v, warn = false) => { el.hidden = v == null; setText(value, v ?? ''); el.classList.toggle('warn', warn); };
      return el;
    };
    const status = h('div.scan-summary', { testid: 'stems-status' }, tile('state', 'Stan'), tile('version', 'Wersja'), tile('cpu', 'Procesor'), tile('memory', 'Zajęty RAM'), tile('disk', 'Zajęty dysk'), tile('queue', 'Kolejka'));
    const help = h('div', { testid: 'stems-help' });
    const pause = h('button.btn', { type: 'button', testid: 'stems-pause', on: { click: async () => {
      const paused = !state.worker.config.paused;
      if (await change(() => api.saveStemsSettings({ worker: { paused } }), 'Nie udało się zmienić stanu kolejki')) toast(paused ? 'Wstrzymano. Bieżące zadanie zostanie dokończone.' : 'Wznowiono pracę', { type: 'ok' });
    } } });
    const restart = h('button.btn', { type: 'button', testid: 'stems-restart', on: { click: () => {
      const { active, queued } = state.worker.jobs, n = queued + (active ? 1 : 0);
      confirmDialog({ title: 'Uruchomić usługę ponownie?', label: 'Uruchom ponownie',
        text: `${n ? `Przepadną zlecone rozdzielenia: ${active ? 'bieżące' : ''}${active && queued ? ' i ' : ''}${queued ? `czekające (najwyżej ${fmtNum(queued)})` : ''}. Teksty wrócą do kolejki same.` : 'Nic teraz nie jest liczone.'} Gotowe ścieżki, modele i ustawienia zostają. Potrwa to kilka sekund.`,
        run: async () => { await api.stemsRestart(); restarting = Date.now() + RESTART_LIMIT; seq++; clearTimeout(timer); draw(state); timer = setTimeout(refresh, BUSY_MS); } });
    } } }, icon('refresh'), 'Uruchom ponownie');

    const pre = h('pre', { tabindex: '0', role: 'log', 'aria-label': 'Dziennik usługi separacji', 'aria-live': 'off', testid: 'stems-log' });
    const again = h('button.btn.sm', { type: 'button', testid: 'stems-log-refresh', text: 'Odśwież', on: { click: () => loadLog() } });
    const box = h('div.console', { id: 'stems-log-box', hidden: true }, h('div.console-pane', h('div.console-head', h('h3', { text: 'Dziennik usługi' }), again), pre, h('p.hint', { text: 'Wpisy od ostatniego uruchomienia usługi. Wszystkie pokaże w kontenerze: journalctl -u melodex-stems' })));
    const logText = h('span', { text: 'Pokaż dziennik' });
    const log = h('button.btn', { type: 'button', testid: 'stems-log-toggle', 'aria-expanded': 'false', 'aria-controls': 'stems-log-box', on: { click: () => {
      box.hidden = !box.hidden;
      log.setAttribute('aria-expanded', String(!box.hidden));
      logText.textContent = box.hidden ? 'Pokaż dziennik' : 'Ukryj dziennik';
      if (!box.hidden) loadLog();
    } } }, icon('bars'), logText);
    async function loadLog() {
      if (!pre.textContent) pre.textContent = 'Wczytywanie…';
      try { const { text } = await api.stemsLog(signal); pre.textContent = text || 'Dziennik jest pusty.'; pre.scrollTop = pre.scrollHeight; } catch (e) {
        if (signal.aborted) return;
        if (e.status === 401) onUnauthorized(); else pre.textContent = e.message;
      }
    }
    const actions = h('div.set-actions', pause, restart, log, h('a.btn', { href: '#/settings/kolejka', testid: 'stems-open-queue' }, icon('queue'), 'Otwórz kolejkę'));
    const loading = h('div', spinner('Sprawdzanie kontenera…'));
    const el = h('section.card-panel', { testid: 'settings-stems-control' }, h('h2', { text: 'Kontener separacji' }),
      h('p.muted', { text: 'Osobny kontener, który rozdziela wokal i podkład oraz rozpoznaje teksty.' }), loading, status, help, actions, box);
    status.hidden = actions.hidden = true;

    let shownHelp = null;
    function draw(s) {
      loading.remove();
      const w = s.worker;
      status.hidden = false;
      tiles.state(restarting ? 'Uruchamia się' : w?.config.paused ? 'Wstrzymany' : STATES[s.state] || s.state, !restarting && s.state !== 'online');
      tiles.version(w ? w.version : null);
      const used = (total, free) => `${gb(total - free)} z ${gb(total)}`;
      if (w) {
        const { cpus, cpu, memory: mem, disk } = w.system;
        tiles.cpu(cpu == null ? `${cpus} rdz.` : `${Math.round(cpu * 100)}% z ${cpus} rdz.`);
        tiles.memory(used(mem.total, mem.available), mem.available < mem.total * 0.05);
        tiles.disk(used(disk.total, disk.free), disk.free < 2 * GB);
        tiles.queue(w.jobs.active ? `pracuje, czeka ${fmtNum(w.jobs.queued)}` : w.jobs.queued ? `czeka ${fmtNum(w.jobs.queued)}` : 'pusta');
      } else for (const id of ['cpu', 'memory', 'disk', 'queue']) tiles[id](null);
      actions.hidden = !w;
      if (!w) box.hidden = true;
      const managed = !!w?.models;
      restart.hidden = log.hidden = !managed; // starszy kontener tego nie umie
      restart.disabled = !!restarting;
      if (w && pause.dataset.paused !== String(!!w.config.paused)) {
        pause.dataset.paused = String(!!w.config.paused);
        pause.replaceChildren(icon(w.config.paused ? 'play' : 'pause'), w.config.paused ? 'Wznów pracę' : 'Wstrzymaj pracę');
      }
      const kind = restarting ? '' : s.state === 'not_installed' ? 'install' : !w ? 'offline' : !managed ? 'old' : !w.model.ready ? 'model' : '';
      if (kind === shownHelp) return;
      shownHelp = kind;
      help.replaceChildren(...({
        install: () => [note('Uruchom na hoście Proxmox to polecenie. Utworzy kontener i połączy go z Melodexem.'), h('p.note', h('code', { text: INSTALL_CMD }))],
        offline: () => [note('Sprawdź na hoście Proxmox, czy kontener separacji jest uruchomiony.')],
        old: () => [note('Zaktualizuj kontener separacji, żeby zarządzać stąd modelami, ścieżkami i usługą: ', h('a', { href: '#/settings/system', text: 'Ustawienia → System' }), '.')],
        model: () => [h('p.note.warn', { testid: 'stems-model-missing' }, icon('error'), h('span', 'Podstawowy model nie jest pobrany, więc separacja nie działa. Uruchom na hoście Proxmox: ', h('code', { text: `${INSTALL_CMD} -- repair` })))],
      }[kind] || (() => []))());
    }
    return { el, draw, fail: (m) => loading.replaceChildren(h('p.field-error', { role: 'alert', text: m })) };
  }

  // ---------- modele ----------
  function models() {
    const loading = h('div', spinner('Sprawdzanie modeli…'));
    const pick = h('fieldset.model-pick', { testid: 'stems-choices' }, h('legend.label', { text: 'Czym rozdzielać nowe utwory' }));
    const list = h('ul.model-list', { testid: 'stems-models' });
    const about = h('p.muted', { text: 'Przy pojedynczym utworze możesz wybrać inaczej, na jego stronie. Gotowe utwory zostają bez zmian, dopóki nie rozdzielisz ich ponownie.' });
    const old = h('p.muted', { testid: 'stems-model-info', hidden: true });
    const body = h('div', { hidden: true }, pick, about, h('h3.set-h3', { text: 'Modele w kontenerze' }), list);
    const el = h('section.card-panel', { testid: 'settings-stems-models' }, h('h2', { text: 'Modele' }), loading, old, body);
    const radios = new Map(), rows = new Map();

    function radio(c) {
      const [name, text] = CHOICES[c.id] || [c.name, ''];
      const input = h('input', { type: 'radio', name: 'stems-choice', value: c.id, testid: `stems-choice-${c.id}`, on: { change: async () => {
        if (await change(() => api.saveStemsSettings({ worker: { separation_model: c.id } }), 'Nie udało się zmienić modelu')) toast(`Nowe utwory: ${name.toLowerCase()}`, { type: 'ok' });
        else draw(state);
      } } });
      const missing = h('span.muted', { testid: `stems-choice-missing-${c.id}` });
      const row = h('label.check-row', input, h('span', h('b', { text: CHOICES[c.id] ? `${name}: ${c.name}` : name }), h('span.muted', { text }), missing));
      radios.set(c.id, (x, chosen) => {
        input.disabled = !x.ready;
        input.checked = x.id === chosen;
        setText(missing, x.ready ? '' : 'Najpierw pobierz ten model z listy poniżej.');
        missing.hidden = x.ready;
      });
      return row;
    }

    function row(m) {
      const what = h('p.muted'), bar = h('i'), text = h('span.muted', { role: 'status', testid: `model-state-${m.id}` });
      const progress = h('div.progress', { role: 'progressbar', 'aria-label': `Pobieranie: ${m.name}`, 'aria-valuemin': '0', 'aria-valuemax': '100', hidden: true }, bar);
      const get = h('button.btn', { type: 'button', testid: `model-download-${m.id}`, 'aria-label': `Pobierz model ${m.name}`, on: { click: () => change(() => api.stemsModelDownload(m.id), 'Nie udało się rozpocząć pobierania') } }, icon('download'), 'Pobierz');
      const stop = h('button.btn', { type: 'button', testid: `model-cancel-${m.id}`, 'aria-label': `Przerwij pobieranie modelu ${m.name}`, on: { click: () => change(() => api.stemsModelRemove(m.id), 'Nie udało się przerwać pobierania') } }, icon('close'), 'Przerwij');
      const drop = h('button.btn', { type: 'button', testid: `model-remove-${m.id}`, 'aria-label': `Usuń model ${m.name}`, on: { click: () => confirmDialog({ title: `Usunąć model ${m.name}?`, label: 'Usuń model',
        text: `Zwolni to ${fmtSize(m.size)} na dysku kontenera. Gotowe ścieżki i teksty zostają, a model możesz pobrać ponownie.`,
        run: async () => { await api.stemsModelRemove(m.id); toast('Usunięto model', { type: 'ok' }); refresh(); } }) } }, icon('trash'), 'Usuń');
      what.append(`${m.kind === 'lyrics' ? LYRICS[m.id] || 'Rozpoznaje teksty.' : m.kind === 'instruments' ? 'Usuwa perkusję albo bas.' : 'Rozdziela wokal i podkład.'} ${m.author}, licencja ${m.license}, ${fmtSize(m.size)}. `,
        h('a', { href: m.source_url, target: '_blank', rel: 'noopener noreferrer', 'aria-label': `Źródło modelu ${m.name}`, text: 'Źródło' }));
      const li = h('li', { testid: `model-${m.id}` }, h('div.model-main', h('b', { text: m.name }), what, progress, text), h('div.model-acts', get, stop, drop));
      rows.set(m.id, (x) => {
        const d = x.download, active = !!d?.active, pct = Math.round(clamp(d?.progress || 0, 0, 1) * 100);
        const focused = [get, stop, drop].find((b) => b === document.activeElement);
        progress.hidden = !active;
        bar.style.width = `${pct}%`;
        progress.setAttribute('aria-valuenow', String(pct));
        get.hidden = x.ready || active;
        stop.hidden = !active;
        drop.hidden = !x.ready || x.required;
        text.classList.toggle('field-error', !!d?.error);
        setText(text, d?.error || (active ? (pct ? `Pobieranie: ${pct}%` : 'Pobieranie zaraz ruszy') : x.required ? (x.ready ? 'Zawsze w kontenerze' : 'Niepobrany') : x.ready ? 'Pobrany' : 'Niepobrany'));
        if (focused?.hidden) [get, stop, drop].find((b) => !b.hidden)?.focus({ preventScroll: true }); // kliknięty przycisk zniknął
      });
      return li;
    }

    function draw(s) {
      loading.remove();
      const w = s.worker;
      el.hidden = !w;
      if (!w) return;
      body.hidden = !w.models;
      old.hidden = !!w.models;
      if (!w.models) { setText(old, `${w.model.name}. Autor: ${w.model.author}. Licencja: ${w.model.license}. Zaktualizuj kontener separacji, żeby wybierać modele.`); return; }
      for (const c of w.models.filter((m) => m.kind === 'stems')) { if (!radios.has(c.id)) pick.append(radio(c)); radios.get(c.id)(c, w.config.separation_model); }
      for (const m of w.models) { if (!rows.has(m.id)) list.append(row(m)); rows.get(m.id)(m); }
    }
    return { el, draw, fail: () => { loading.remove(); el.hidden = true; } };
  }

  // ---------- ustawienia ----------
  function settings() {
    const body = h('div', spinner('Wczytywanie ustawień…'));
    const el = h('section.card-panel', { testid: 'settings-stems' }, h('h2', { text: 'Ustawienia separacji' }), body);
    let drawn = null; // formularz może mieć niezapisane zmiany: rysujemy go od nowa tylko, gdy kontener wrócił albo zniknął

    function draw(s, force = false) {
      const shape = `${!!s.worker}${s.worker && 'level' in s.worker.config}`;
      if (!force && drawn === shape) return;
      drawn = shape;
      const w = s.worker;
      const field = (id, label, input, hint) => h('div.set-field', h('label.label', { for: id, text: label }), input, hint ? h('p.muted', { text: hint }) : null);
      const select = (id, items, value) => {
        const all = items.some(([v]) => v === value) ? items : [...items, [value, String(value)]];
        const x = h('select.field', { id, testid: id }, all.map(([v, l]) => h('option', { value: String(v), text: l })));
        x.value = String(value);
        return x;
      };
      const number = (id, value, min, max) => h('input.field', { type: 'number', id, testid: id, value: String(value), min: String(min), max: String(max), step: '1', required: true });

      const access = select('stems-access', [['admin', 'Tylko administrator'], ['everyone', 'Każdy użytkownik']], s.access);
      const minutes = number('stems-minutes', s.max_minutes, 1, 60);
      const grid = h('div.set-grid', field('stems-access', 'Kto może zlecać', access, 'Gotowe ścieżki może pobrać każdy.'), field('stems-minutes', 'Najdłuższy utwór (minuty)', minutes));
      let threads, output, cache, queue, level;
      if (w) {
        const c = w.config, { cpus, disk } = w.system;
        // Limit większy niż dysk kontenera nic by nie ograniczał; obecna wartość zostaje na liście zawsze.
        const limits = CACHE.filter((mb) => mb * 1048576 <= disk.total || mb === c.cache_mb);
        if (!limits.includes(c.cache_mb)) limits.push(c.cache_mb);
        limits.sort((a, b) => a - b);
        threads = select('stems-threads', [[0, `Wszystkie (${cpus})`], ...Array.from({ length: cpus }, (_, i) => [i + 1, String(i + 1)])], c.threads);
        output = select('stems-output', OUTPUTS, c.output);
        cache = select('stems-cache', limits.map((mb) => [mb, gb(mb * 1048576)]), c.cache_mb);
        queue = number('stems-queue', c.max_queue, 1, 50);
        grid.append(field('stems-threads', 'Rdzenie procesora', threads, 'Ile rdzeni kontenera wolno zająć.'), field('stems-output', 'Format wyniku', output, 'Dotyczy nowych utworów.'),
          field('stems-cache', 'Limit miejsca na gotowe ścieżki', cache, 'Najdawniej używane znikają po przekroczeniu limitu lub gdy na dysku brakuje miejsca.'),
          field('stems-queue', 'Długość kolejki', queue, 'Ile utworów może czekać. Liczone są po jednym.'));
        if ('level' in c) level = h('input', { type: 'checkbox', id: 'stems-level', testid: 'stems-level', checked: c.level });
      }
      const err = h('p.field-error', { role: 'alert', testid: 'stems-settings-error' });
      const save = h('button.btn.primary', { type: 'submit', testid: 'stems-save' }, icon('check'), 'Zapisz');
      const form = h('form', { novalidate: true }, grid,
        level ? h('label.check-row', level, h('span', h('b', { text: 'Twórz też wyrównany podkład' }), h('span.muted', { text: 'Druga wersja obok oryginalnego podkładu: podgłaśnia miejsca, w których muzyka cichnie pod wokalem. Dotyczy nowych utworów.' }))) : null, err, h('div.set-actions', save));
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const bad = [minutes, queue].find((x) => x && !x.checkValidity());
        if (bad) { err.textContent = `Podaj liczbę całkowitą od ${bad.min} do ${bad.max}.`; bad.focus(); return; }
        err.textContent = '';
        save.disabled = true;
        const payload = { access: access.value, max_minutes: Number(minutes.value) };
        if (w) payload.worker = { threads: Number(threads.value), output: output.value, cache_mb: Number(cache.value), max_queue: Number(queue.value), ...(level && { level: level.checked }) };
        seq++;
        try { const r = await api.saveStemsSettings(payload); draw(r, true); apply(r); toast('Zapisano ustawienia separacji', { type: 'ok' }); } catch (ex) {
          if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message;
        } finally { save.disabled = false; refresh(); }
      });
      body.replaceChildren(form, ...(w ? [note('Liczbę rdzeni, RAM i dysk kontenera zmienisz na hoście Proxmox skryptem melodex-stems.sh.')] : []));
    }
    return { el, draw, fail: (m) => body.replaceChildren(h('p.field-error', { role: 'alert', text: m })) };
  }

  document.addEventListener('visibilitychange', refresh, { signal });
  let shown = false;
  const watch = new ResizeObserver(() => { if (visible() !== shown) { shown = !shown; if (shown) refresh(); } });
  watch.observe(head);
  signal.addEventListener('abort', () => { clearTimeout(timer); watch.disconnect(); });
  return cards;
}
