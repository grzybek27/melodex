// Separacja wokal / podkład: panel na stronie produktu (docs/API.md, „Separacja”). Ustawienia: stems-control.js.
import { api } from '../api.js';
import { h, clamp, fmtNum, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { playButton, ctaButton, keyOf, syncPlayState } from '../components/product.js';
import { player } from '../player.js';
import { session } from '../session.js';
import { toast } from '../components/toast.js';
import { mixPanel } from '../components/mixer.js';
import { duetButton } from '../components/duet.js';
import { openKaraoke } from '../components/karaoke.js';
import { createEta, withEta } from '../eta.js';
import { shownSections } from '../track-page.js';

const POLL_MS = 3000;
const TIME_FACTOR = 4.7; // czas separacji względem długości utworu, zmierzony na 4 rdzeniach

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
  const models = info.models || []; // tylko administrator; pusta lista przy starszym kontenerze
  let chosen = info.model;
  const minutes = Math.max(1, Math.round((t.duration * TIME_FACTOR) / 60));
  const timeText = `Dla tego utworu potrwa to około ${plural(minutes, 'minuty', 'minut', 'minut')}, zależnie od procesora serwera.`;
  const lead = h('p.muted', { text: tooLong ? `Rozdzielanie działa dla utworów do ${info.max_minutes} min.` : `Rozdziela utwór na wokal i podkład. ${timeText}` });
  const out = h('div', { 'aria-live': 'polite', testid: 'stems-out' });

  const orderBtn = () => {
    const b = h('button.btn.primary', { type: 'button', testid: 'stems-order', disabled: tooLong }, icon('mic'), 'Rozdziel utwór');
    b.addEventListener('click', () => order());
    return b;
  };
  /** Wybór modelu dla tego jednego utworu; przy jednym dostępnym nie ma czego wybierać. */
  const modelField = () => {
    if (models.length < 2) return null;
    const select = h('select.field', { id: 'stems-model', testid: 'stems-model' }, models.map((m) => h('option', { value: m.id, text: m.name })));
    select.value = chosen;
    select.addEventListener('change', () => { chosen = select.value; });
    return h('div.stems-model', h('label.label', { for: 'stems-model', text: 'Model' }), select);
  };
  const showIdle = () => out.replaceChildren(h('div.pitch-form', tooLong ? null : modelField(), orderBtn()));

  /** Dla administratora: gotowy utwór jeszcze raz, innym modelem albo z nowszymi ustawieniami. */
  const againBox = (j) => {
    if (!models.length || tooLong) return null;
    const go = h('button.btn', { type: 'button', testid: 'stems-again' }, icon('refresh'), 'Rozdziel od nowa');
    go.addEventListener('click', () => order(true));
    return h('details.stems-again', { testid: 'stems-again-box' }, h('summary', { text: 'Rozdziel od nowa' }),
      h('p.muted', { testid: 'stems-used-model', text: `Te ścieżki przygotował model ${j.model || 'podstawowy'}. Zostaną zastąpione, gdy nowe będą gotowe. ${timeText}` }),
      h('div.pitch-form', modelField(), go));
  };

  let ready = null; // ostatnie gotowe ścieżki; zostają na stronie także podczas rozdzielania od nowa
  const ofList = []; // sprzątanie po liście ścieżek i mikserze, zanim powstaną nowe
  const clearList = () => { for (const f of ofList.splice(0)) f(); };
  cleanups.push(clearList);

  const showError = (message) => {
    if (ready) { toast(message, { type: 'error', timeout: 8000 }); showReady(ready); return; }
    const retry = h('button.btn.sm', { type: 'button', testid: 'stems-retry' }, icon('refresh'), 'Spróbuj ponownie');
    retry.addEventListener('click', () => order());
    out.replaceChildren(h('div.pitch-out', h('div.pitch-error', { role: 'alert', testid: 'stems-error' },
      icon('error'), h('span', { text: message }), info.can_order ? retry : null)));
  };

  /** Skala melodii liczy się z wokalu, więc voice.js czeka na te ścieżki. */
  const announce = () => document.dispatchEvent(new CustomEvent('melodex:stems', { detail: t.id }));

  const eta = createEta();
  const showProgress = (j) => {
    const left = eta(j.status === 'queued' ? 0 : j.progress || 0);
    const pct = Math.round(clamp(j.progress || 0, 0, 1) * 100);
    const waiting = j.status === 'queued' || pct === 0;
    let box = out.querySelector('.pitch-progress');
    if (!box) {
      box = h('div.pitch-progress', { testid: 'stems-progress' }, h('div.pp-text'),
        h('div.progress', { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Postęp rozdzielania' }, h('i')));
      if (j.stems?.length) {
        if (!out.querySelector('.stems-list')) showReady(j);
        out.querySelector('.stems-again')?.remove();
        out.prepend(h('div.pitch-out', box, h('p.muted', { testid: 'stems-keeps', text: 'Do tego czasu działają dotychczasowe ścieżki.' })));
      } else out.replaceChildren(h('div.pitch-out', box));
    }
    box.querySelector('.pp-text').textContent = j.status === 'queued' ? `W kolejce (pozycja ${j.queue_position || 1})`
      : pct === 0 ? 'Przygotowuję model…' : `Rozdzielam: ${withEta(`${pct}%`, left)}. Możesz zamknąć stronę, zadanie działa dalej.`;
    const bar = box.querySelector('.progress');
    bar.classList.toggle('indeterminate', waiting);
    bar.setAttribute('aria-valuenow', String(pct));
    bar.firstElementChild.style.width = waiting ? '' : `${pct}%`;
  };

  const showReady = (j) => {
    ready = j;
    clearList();
    announce();
    lead.textContent = j.stems.some((s) => s.id === 'instrumental_level')
      ? 'Osobna ścieżka wokalu i dwa podkłady do wyboru: oryginalny oraz wyrównany, z podgłośnionymi miejscami, w których muzyka cichnie pod wokalem.'
      : 'Osobna ścieżka wokalu i podkład bez wokalu.';
    const mix = j.mix_url && (window.AudioContext || window.webkitAudioContext) && ['mixer', 'karaoke'].some((f) => session.features.has(f)) ? mixPanel(t, j.mix_url, j.mix_level_url, signal, ofList) : null;
    if (mix && session.features.has('karaoke')) offerKaraoke(mix);
    out.replaceChildren(h('div.pitch-out.stems-list', mix?.el, j.stems.map((s) => {
      const variant = { ...t, _key: `${t.id}#${s.id}`, title: `${t.title} (${s.label.toLowerCase()})`, format: s.format,
        stream_url: s.stream_url, download_url: s.download_url };
      return h('div.pitch-ready', { testid: `stem-${s.id}`, dataset: { cardKey: keyOf(variant) } },
        playButton(variant, { cls: 'play-btn', testid: `stem-play-${s.id}` }),
        h('div.pr-text', h('b', { text: s.label }), h('span.muted', { text: `${s.format.toUpperCase()} · ${fmtNum(Math.round(s.size / 1048576 * 10) / 10)} MB` })),
        ctaButton(variant, { size: 'md', label: 'Pobierz', testid: `stem-download-${s.id}` }));
    }), againBox(j)));
    syncPlayState();
  };

  /** Karaoke na dużym ekranie: pilot w „Moja muzyka” od razu włącza ten utwór. */
  const onTv = () => h('a.btn', { href: `#/me/karaoke?utwor=${t.id}`, testid: 'karaoke-tv' }, icon('expand'), 'Na telewizorze');

  async function offerKaraoke(mix) {
    let lines = [], duet = null;
    try { ({ lines, duet = null } = await api.karaoke(t.id, signal)); } catch (e) { if (e.name !== 'AbortError') console.warn(e); return; }
    if (!alive || !mix.el.isConnected) return;
    if (!lines.length) {
      if (session.isAdmin) mix.el.append(h('p.muted', { testid: 'karaoke-missing', text: `Karaoke pojawi się, gdy utwór będzie miał tekst z czasami. Rozpoznasz go w części „Tekst piosenki”${shownSections(t.sections).includes('lyrics') ? '' : ', teraz ukrytej w układzie strony utworu'}.` }));
      return;
    }
    let open = null;
    mix.setKaraoke((variant, backing) => { open = openKaraoke(t, variant, lines, backing, duet); },
      session.features.has('tv') ? onTv() : null, session.features.has('duet') ? duetButton(t, lines, duet, (d) => { duet = d; }) : null);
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

  async function order(again = false) {
    clearTimeout(timer);
    showProgress({ ...(again && ready), status: 'processing', progress: 0 });
    try { handle(await api.stemsOrder(t.id, models.length ? { model: chosen, again } : null)); announce(); } catch (e) {
      if (alive) showError(e.status === 401 ? 'Sesja administratora wygasła. Zaloguj się w Ustawieniach.' : e.message);
    }
  }
  cleanups.push(() => { if (player.playing && player.current._key?.startsWith(`${t.id}#`)) player.pause(); });

  host.append(h('section.card-panel.pitch', { testid: 'stems-panel' },
    h('h2', { text: 'Wokal i podkład' }),
    lead, out));
  if (job) handle(job); else showIdle();
}
