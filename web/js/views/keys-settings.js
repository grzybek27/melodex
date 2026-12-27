// Ustawienia → „Niepewne tonacje”: utwory z niepewną tonacją. Akord do porównania i zatwierdzenie jednym kliknięciem.
import { api } from '../api.js';
import { h, fmtNum } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toastError } from '../components/toast.js';
import { trackCover } from '../components/cover.js';
import { playButton, productHref } from '../components/product.js';
import { chordButton } from '../components/chord.js';

const PAGE = 20;

export function keysSettings(signal, onUnauthorized) {
  const count = h('p.muted', { testid: 'keys-count', role: 'status' });
  const list = h('ul.key-check', { testid: 'keys-list' });
  const more = h('button.btn', { type: 'button', testid: 'keys-more', text: 'Pokaż więcej', hidden: true });
  const body = h('div', spinner('Wczytywanie…'));
  const shown = new Set(); // zatwierdzone znikają z odpowiedzi serwera, ale zostają na ekranie z „Cofnij”
  let done = 0, stats = null;
  const failed = (e, msg) => { if (signal.aborted) return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };

  function drawCount() {
    const left = stats.total - done;
    const known = `Rozpoznano tonację ${fmtNum(stats.known)} z ${fmtNum(stats.tracks)} utworów.`;
    count.textContent = left > 0 ? `Do sprawdzenia: ${fmtNum(left)}. ${known}` : `Nie ma niepewnych tonacji. ${known}`;
  }

  function row(item) {
    const t = item.track;
    const choices = h('div.key-choices');
    const li = h('li', { testid: 'keys-row' }, h('span.row-cover', trackCover(t, 64), playButton(t, { cls: 'play-btn.row-play', testid: 'keys-play' })),
      h('div.t-text', h('a.t-title', { href: productHref(t), text: t.title }), h('div.t-sub', { text: t.artist })), choices);

    const save = async (key, then, msg) => {
      const buttons = choices.querySelectorAll('button');
      buttons.forEach((b) => { b.disabled = true; });
      try { await api.saveTrackKey(t.id, key && { tonic: key.tonic, mode: key.mode }); if (!signal.aborted) { then(); drawCount(); choices.querySelector('button')?.focus(); } }
      catch (e) { buttons.forEach((b) => { b.disabled = false; }); failed(e, msg); }
    };
    const ask = () => choices.replaceChildren(...[item.key, item.alternative].filter(Boolean).map((k) => h('div.key-choice', h('b', { text: k.name }),
      chordButton(() => k, () => k.name, { testid: 'keys-chord' }),
      h('button.btn.sm', { type: 'button', testid: 'keys-pick', 'aria-label': `Zapisz ${k.name}: ${t.artist} – ${t.title}`, on: { click: () => save(k, () => { done++; saved(k); }, 'Nie udało się zapisać tonacji') } }, icon('check'), 'To ta'))));
    const saved = (k) => choices.replaceChildren(h('span.key-saved', icon('check'), `Zapisano: ${k.name}`),
      h('button.btn.sm.ghost', { type: 'button', testid: 'keys-undo', text: 'Cofnij', on: { click: () => save(null, () => { done--; ask(); }, 'Nie udało się cofnąć') } }));
    ask();
    return li;
  }

  async function load() {
    // Zatwierdzonych nie ma już w odpowiedzi, więc przesunięcie liczymy bez nich.
    const r = await api.unsureKeys({ limit: PAGE, offset: shown.size - done }, signal);
    if (signal.aborted) return;
    stats = { ...r, total: r.total + done };
    const fresh = r.items.filter((i) => !shown.has(i.track.id));
    fresh.forEach((i) => shown.add(i.track.id));
    list.append(...fresh.map(row));
    more.hidden = !r.items.length || shown.size >= stats.total;
    drawCount();
  }
  more.addEventListener('click', async () => { more.disabled = true; try { await load(); } catch (e) { failed(e, 'Nie udało się wczytać utworów'); } finally { more.disabled = false; } });

  load().then(() => { if (!signal.aborted) body.replaceChildren(count, list, more); }).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized(); else body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-keys' }, h('h2', { text: 'Niepewne tonacje' }),
    h('p.muted', { text: 'Włącz utwór i zagraj akordy obu tonacji. Pasuje ta, której akord brzmi jak miejsce, w którym melodia się kończy. Gdy żadna nie pasuje, otwórz utwór i w części „Zmień tonację” wybierz „Popraw”.' }),
    h('p.muted', { text: 'Na liście są tylko utwory, których tonację Melodex już rozpoznał. Pozostałe rozpozna po wejściu na ich stronę albo w „Przygotowywanie na zapas”.' }), body);
}
