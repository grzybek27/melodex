// Separacja wokal / podkład: panel na stronie produktu i sekcja w Ustawieniach (docs/API.md, „Separacja”).
import { api } from '../api.js';
import { h, clamp, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { toast, toastError } from '../components/toast.js';
import { spinner } from '../components/ui.js';
import { playButton, ctaButton, keyOf, syncPlayState } from '../components/product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { mixPanel } from '../components/mixer.js';
import { openKaraoke } from '../components/karaoke.js';
import { createEta, withEta } from '../eta.js';
import { shownSections } from '../track-page.js';

const INSTALL_CMD = 'bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex-stems/main/ct/melodex-stems.sh)"';
const POLL_MS = 3000;
const TIME_FACTOR = 4.7; // czas separacji względem długości utworu, zmierzony na 4 rdzeniach
const GB = 1024 ** 3;
const gb = (bytes) => `${fmtNum(Math.round((bytes / GB) * 10) / 10)} GB`;

// ---------- strona produktu ----------
/** Wypełnia `host` panelem separacji; gdy funkcja jest niedostępna, nie pokazuje nic. */
export async function loadStemsPanel(host, t, signal, cleanups) {
  let info, job = null;
  try {
    info = await api.stems(signal);
    if (!info.available) return;
    job = await api.stemsStatus(t.id, signal);
    if (job.status === 'none') job = null;
  } catch (e) {
    if (e.name !== 'AbortError') console.warn(e);
    return;
  }
  if (signal.aborted) return;
  const tooLong = !t.duration || t.duration > info.max_minutes * 60;
  if (!job && !info.can_order) return; // zwykły użytkownik widzi panel dopiero, gdy jest co pobrać lub śledzić

  let timer = 0, alive = true;
  cleanups.push(() => { alive = false; clearTimeout(timer); });
  const minutes = Math.max(1, Math.round((t.duration * TIME_FACTOR) / 60));
  const lead = h('p.muted', { text: tooLong ? `Rozdzielanie działa dla utworów do ${info.max_minutes} min.`
    : `Rozdziela utwór na wokal i podkład. Dla tego utworu potrwa to około ${plural(minutes, 'minuty', 'minut', 'minut')}, zależnie od procesora serwera.` });
  const out = h('div', { 'aria-live': 'polite', testid: 'stems-out' });

  const orderBtn = () => {
    const b = h('button.btn.primary', { type: 'button', testid: 'stems-order', disabled: tooLong }, icon('mic'), 'Rozdziel utwór');
    b.addEventListener('click', order);
    return b;
  };
  const showIdle = () => out.replaceChildren(h('div.pitch-form', orderBtn()));

  const showError = (message) => {
    const retry = h('button.btn.sm', { type: 'button', testid: 'stems-retry' }, icon('refresh'), 'Spróbuj ponownie');
    retry.addEventListener('click', order);
    out.replaceChildren(h('div.pitch-out', h('div.pitch-error', { role: 'alert', testid: 'stems-error' },
      icon('error'), h('span', { text: message }), info.can_order ? retry : null)));
  };

  const eta = createEta();
  const showProgress = (j) => {
    const left = eta(j.status === 'queued' ? 0 : j.progress || 0);
    const pct = Math.round(clamp(j.progress || 0, 0, 1) * 100);
    const waiting = j.status === 'queued' || pct === 0;
    let box = out.querySelector('.pitch-progress');
    if (!box) {
      box = h('div.pitch-progress', { testid: 'stems-progress' }, h('div.pp-text'),
        h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp rozdzielania' }, h('i')));
      out.replaceChildren(h('div.pitch-out', box));
    }
    box.querySelector('.pp-text').textContent = j.status === 'queued' ? `W kolejce (pozycja ${j.queue_position || 1})`
      : pct === 0 ? 'Przygotowuję model…' : `Rozdzielam: ${withEta(`${pct}%`, left)}. Możesz zamknąć stronę, zadanie działa dalej.`;
    const bar = box.querySelector('.progress');
    bar.classList.toggle('indeterminate', waiting);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = waiting ? '' : `${pct}%`;
  };

  const showReady = (j) => {
    lead.textContent = j.stems.some((s) => s.id === 'instrumental_level')
      ? 'Osobna ścieżka wokalu i dwa podkłady do wyboru: oryginalny oraz wyrównany, z podgłośnionymi miejscami, w których muzyka cichnie pod wokalem.'
      : 'Osobna ścieżka wokalu i podkład bez wokalu.';
    const mix = j.mix_url && (window.AudioContext || window.webkitAudioContext) && ['mixer', 'karaoke'].some((f) => session.features.has(f)) ? mixPanel(t, j.mix_url, j.mix_level_url, signal, cleanups) : null;
    if (mix && session.features.has('karaoke')) offerKaraoke(mix);
    out.replaceChildren(h('div.pitch-out.stems-list', mix?.el, j.stems.map((s) => {
      const variant = { ...t, _key: `${t.id}#${s.id}`, title: `${t.title} (${s.label.toLowerCase()})`, format: s.format,
        stream_url: s.stream_url, download_url: s.download_url };
      return h('div.pitch-ready', { testid: `stem-${s.id}`, dataset: { cardKey: keyOf(variant) } },
        playButton(variant, { cls: 'play-btn', testid: `stem-play-${s.id}` }),
        h('div.pr-text', h('b', { text: s.label }), h('span.muted', { text: `${s.format.toUpperCase()} · ${fmtNum(Math.round(s.size / 1048576 * 10) / 10)} MB` })),
        ctaButton(variant, { size: 'md', label: 'Pobierz', testid: `stem-download-${s.id}` }));
    })));
    syncPlayState();
  };

  async function offerKaraoke(mix) {
    let lines = [];
    try { ({ lines } = await api.karaoke(t.id, signal)); } catch (e) { if (e.name !== 'AbortError') console.warn(e); return; }
    if (!alive) return;
    if (!lines.length) {
      if (session.isAdmin) mix.el.append(h('p.muted', { testid: 'karaoke-missing', text: `Karaoke pojawi się, gdy utwór będzie miał tekst z czasami. Rozpoznasz go w części „Tekst piosenki”${shownSections(t.sections).includes('lyrics') ? '' : ', teraz ukrytej w układzie strony utworu'}.` }));
      return;
    }
    let open = null;
    mix.setKaraoke((variant, backing) => { open = openKaraoke(t, variant, lines, backing); });
    cleanups.push(() => open?.close());
  }

  const handle = (j) => {
    if (!alive) return;
    if (j.status === 'ready') { showReady(j); return; }
    if (j.status === 'none') { showError('Zadanie zostało przerwane.'); return; }
    if (j.status === 'error') { showError(j.error || 'Nie udało się rozdzielić utworu.'); return; }
    showProgress(j);
    timer = setTimeout(() => poll(0), POLL_MS);
  };

  async function poll(fails) {
    try { handle(await api.stemsStatus(t.id, signal)); } catch (e) {
      if (!alive || e.name === 'AbortError') return;
      if ((e.status === 0 || e.status === 503) && fails < 10) { timer = setTimeout(() => poll(fails + 1), POLL_MS * 2); return; }
      showError(e.message);
    }
  }

  async function order() {
    clearTimeout(timer);
    showProgress({ status: 'processing', progress: 0 });
    try { handle(await api.stemsOrder(t.id)); } catch (e) {
      if (alive) showError(e.status === 401 ? 'Sesja administratora wygasła. Zaloguj się w Ustawieniach.' : e.message);
    }
  }
  cleanups.push(() => { if (player.playing && player.current._key?.startsWith(`${t.id}#`)) player.pause(); });

  host.append(h('section.card-panel.pitch', { testid: 'stems-panel' },
    h('h2', { text: 'Wokal i podkład' }),
    lead, out));
  if (job) handle(job); else showIdle();
}

// ---------- Ustawienia ----------
const OUTPUTS = [['flac', 'FLAC (bezstratny)'], ['mp3_320', 'MP3 320 kb/s']];
const CACHE = [2048, 4096, 8192, 12288, 16384, 32768, 65536];
const STATES = { online: 'Działa', offline: 'Nie odpowiada', not_installed: 'Niezainstalowany' };

export function stemsSettings(signal, onUnauthorized) {
  const root = h('section.card-panel', { testid: 'settings-stems' }, h('h2', { text: 'Kontener separacji' }));
  const body = h('div', spinner('Sprawdzanie kontenera…'));
  root.append(body);

  const fail = (e, msg) => { if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function draw(s) {
    const w = s.worker;
    const field = (id, label, el, hint) => h('div.set-field', h('label.label', { for: id, text: label }), el, hint ? h('p.muted', { text: hint }) : null);
    const select = (id, items, value) => {
      const list = items.some(([v]) => v === value) ? items : [...items, [value, String(value)]];
      const el = h('select.field', { id, testid: id }, list.map(([v, l]) => h('option', { value: String(v), text: l })));
      el.value = String(value);
      return el;
    };
    const number = (id, value, min, max) => h('input.field', { type: 'number', id, testid: id, value: String(value), min: String(min), max: String(max), step: '1', required: true });

    const access = select('stems-access', [['admin', 'Tylko administrator'], ['everyone', 'Każdy użytkownik']], s.access);
    const minutes = number('stems-minutes', s.max_minutes, 1, 60);
    const grid = h('div.set-grid',
      field('stems-access', 'Kto może zlecać', access, 'Gotowe ścieżki może pobrać każdy.'),
      field('stems-minutes', 'Najdłuższy utwór (minuty)', minutes));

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
      grid.append(
        field('stems-threads', 'Rdzenie procesora', threads, 'Ile rdzeni kontenera wolno zająć.'),
        field('stems-output', 'Format wyniku', output, 'Dotyczy nowych utworów.'),
        field('stems-cache', 'Limit miejsca na gotowe ścieżki', cache, 'Najstarsze znikają po przekroczeniu limitu lub gdy na dysku brakuje miejsca.'),
        field('stems-queue', 'Długość kolejki', queue, 'Utwory przetwarzane są po jednym.'));
      if ('level' in c) level = h('input', { type: 'checkbox', id: 'stems-level', testid: 'stems-level', checked: c.level }); // starszy kontener tego nie umie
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
      try { draw(await api.saveStemsSettings(payload)); toast('Zapisano ustawienia separacji', { type: 'ok' }); } catch (ex) {
        if (ex.status === 401) onUnauthorized(); else err.textContent = ex.message;
      } finally { save.disabled = false; }
    });

    const kids = [statusTiles(s)];
    if (s.state === 'not_installed') kids.push(note('Uruchom na hoście Proxmox to polecenie. Utworzy kontener i połączy go z Melodexem.'), h('p.note', h('code', { text: INSTALL_CMD })));
    else if (!w) kids.push(note('Sprawdź na hoście Proxmox, czy kontener separacji jest uruchomiony.'));
    else if (!w.model.ready) {
      kids.push(h('p.note.warn', { testid: 'stems-model-missing' }, icon('error'),
        h('span', 'Model nie jest pobrany, więc separacja nie działa. Uruchom na hoście Proxmox: ', h('code', { text: `${INSTALL_CMD} -- repair` }))));
    }
    kids.push(form);
    if (w) kids.push(modelLine(w.model), h('div.set-actions', clearButton(w)), note('Liczbę rdzeni, RAM i dysk kontenera zmienisz na hoście Proxmox skryptem melodex-stems.sh.'));
    body.replaceChildren(...kids);
  }

  function statusTiles(s) {
    const el = h('div.scan-summary', { testid: 'stems-status' }, tile('Stan', STATES[s.state] || s.state, s.state !== 'online'));
    if (s.worker) {
      const { system: { cpus, memory: mem, disk }, jobs } = s.worker;
      el.append(tile('Procesor', `${cpus} rdz.`), tile('Wolny RAM', `${gb(mem.available)} z ${gb(mem.total)}`),
        tile('Wolny dysk', `${gb(disk.free)} z ${gb(disk.total)}`), tile('Gotowe utwory', `${fmtNum(jobs.cache_items)} (${gb(jobs.cache_bytes)})`),
        tile('Kolejka', jobs.active ? `pracuje, czeka ${jobs.queued}` : 'pusta'));
    }
    return el;
  }

  function clearButton(w) {
    const btn = h('button.btn', { type: 'button', testid: 'stems-clear', disabled: !w?.jobs.cache_items }, icon('trash'), 'Usuń gotowe ścieżki');
    btn.addEventListener('click', async () => {
      if (!window.confirm('Usunąć wszystkie gotowe ścieżki? Utwory trzeba będzie rozdzielić ponownie.')) return;
      btn.disabled = true;
      try { const r = await api.stemsClearCache(); toast(`Usunięto: ${fmtNum(r.removed)}`, { type: 'ok' }); } catch (e) {
        btn.disabled = false;
        fail(e, 'Nie udało się usunąć ścieżek');
        return;
      }
      // Tylko kafelki i przycisk: formularz może mieć niezapisane zmiany.
      try {
        const s = await api.stemsSettings();
        if (signal.aborted) return;
        body.querySelector('[data-testid="stems-status"]')?.replaceWith(statusTiles(s));
        btn.replaceWith(clearButton(s.worker));
      } catch (e) { if (!signal.aborted) fail(e, 'Nie udało się odświeżyć stanu kontenera'); }
    });
    return btn;
  }

  (async () => {
    try { const s = await api.stemsSettings(); if (!signal.aborted) draw(s); } catch (e) {
      if (signal.aborted) return;
      if (e.status === 401) { onUnauthorized(); return; }
      body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    }
  })();
  return root;
}

const tile = (label, value, warn = false) => h('div.scan-stat', { class: warn ? 'warn' : '' }, h('b', { text: value }), h('span', { text: label }));
const note = (text) => h('p.note', icon('info'), h('span', { text }));
const modelLine = (m) => h('p.muted', { testid: 'stems-model-info' }, `Model: ${m.name}. Autor: ${m.author}. Licencja: ${m.license}. `,
  h('a', { href: m.source_url, target: '_blank', rel: 'noopener noreferrer', text: 'Źródło' }));
