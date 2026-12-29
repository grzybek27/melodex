// Ustawienia → Zgłoszenia → „Pomyłki w utworach”: co klienci zgłosili na stronach utworów (docs/API.md, /api/settings/reports).
import { api } from '../api.js';
import { h, fmtDate, fmtTime, plural } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { MISTAKES } from '../components/report-mistake.js';
import { player } from '../player.js';

const PAGE = 20, BEFORE = 3; // s przed zgłoszonym miejscem

export function reportsSettings(signal, onUnauthorized) {
  const failed = (e, msg) => { if (signal.aborted || e.name === 'AbortError') return; if (e.status === 401) onUnauthorized(); else toastError(e, msg); };
  const on = h('input', { type: 'checkbox', testid: 'reports-on', disabled: true });
  const status = h('p.muted', { role: 'status', testid: 'reports-count', tabindex: '-1' }), list = h('div', { testid: 'reports-list', tabindex: '-1', 'aria-label': 'Zgłoszone pomyłki' }, spinner('Wczytywanie…'));
  const more = h('button.btn', { type: 'button', testid: 'reports-more', text: 'Pokaż następne', hidden: true });
  let total = 0, heard = null; // zgłoszenie, którego miejsce właśnie słychać

  on.addEventListener('change', async () => {
    on.disabled = true;
    try { on.checked = (await api.saveReports(on.checked)).on; toast(on.checked ? 'Zgłaszanie pomyłek włączone' : 'Zgłaszanie pomyłek wyłączone', { type: 'ok' }); } catch (e) { on.checked = !on.checked; failed(e, 'Nie udało się zapisać'); } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  });

  const paint = () => {
    for (const b of list.querySelectorAll('[data-testid=report-listen]')) {
      const playing = b._id === heard && player.active;
      b.replaceChildren(icon(playing ? 'pause' : 'play'));
      b.setAttribute('aria-label', playing ? 'Zatrzymaj' : `Posłuchaj oryginału od ${b._from}`);
    }
  };
  player.addEventListener('state', paint, { signal });
  player.addEventListener('track', paint, { signal });
  signal.addEventListener('abort', () => { if (heard) player.pause(); heard = null; });

  function listen(t, r) {
    const start = Math.max(0, r.at - BEFORE);
    const b = h('button.icon-btn', { type: 'button', testid: 'report-listen', 'aria-label': `Posłuchaj oryginału od ${fmtTime(start)}` }, icon('play'));
    Object.assign(b, { _id: r.id, _from: fmtTime(start) });
    b.addEventListener('click', () => {
      if (heard === r.id && player.active) { player.pause(); return; }
      heard = r.id;
      player.playTrack(t, start, { anyway: true, whole: true, preview: true })?.catch?.(() => {});
      paint();
    });
    return b;
  }

  const count = () => { status.textContent = total ? `${plural(total, 'utwór czeka', 'utwory czekają', 'utworów czeka')} na sprawdzenie.` : 'Nikt nie zgłosił pomyłki.'; };

  function group(x) {
    const ids = x.reports.map((r) => r.id), el = h('section.report-track', { testid: 'report-track' });
    const button = h('button.btn.sm', { type: 'button' }), mark = h('span.muted', { testid: 'report-state' });
    const draw = (done) => {
      el.classList.toggle('done', done);
      mark.textContent = done ? 'Załatwione' : '';
      mark.hidden = !done;
      button.textContent = done ? 'Cofnij' : 'Załatwione';
      button.dataset.testid = done ? 'report-undo' : 'report-done';
      button.setAttribute('aria-label', `${button.textContent}: ${x.name}`);
      el._done = done;
    };
    button.addEventListener('click', async () => {
      const done = !el._done;
      button.disabled = true;
      try { await api.finishReports(ids, done); if (signal.aborted) return; total += done ? -1 : 1; draw(done); count(); } catch (e) { failed(e, 'Nie udało się zapisać'); } finally { button.disabled = false; button.focus({ preventScroll: true }); }
    });
    draw(false);
    el.append(h('div.report-head', h('h3', x.track ? h('a', { href: `#/t/${x.track.id}`, testid: 'report-open', text: `${x.track.artist} – ${x.track.title}` }) : x.name), h('div.actions-inline', mark, button)),
      x.track ? '' : h('p.muted', { text: 'Tego utworu nie ma już w bibliotece.' }),
      h('ul.clean-list', x.reports.map((r) => h('li.clean-row', { testid: 'report-row' }, x.track && r.at != null ? listen(x.track, r) : null,
        h('div.clean-what', h('b', { text: MISTAKES[r.kind][1] }), r.at != null ? h('span.muted', { text: ` · ${fmtTime(r.at)}` }) : null, r.note ? h('p.report-note', { text: r.note }) : null,
          h('div.muted', { text: `${r.user.name} (${r.user.email}), ${fmtDate(r.created_at, true)}` }))))));
    return el;
  }

  async function load(older) {
    more.disabled = true;
    try {
      const groups = () => [...list.querySelectorAll('[data-testid=report-track]')];
      const r = await api.reports({ limit: PAGE, offset: older ? groups().filter((g) => !g._done).length : 0 }, signal); // załatwione wypadły już z kolejności na serwerze
      if (signal.aborted) return;
      total = r.total;
      on.checked = r.on; on.disabled = false;
      const fresh = r.items.map(group);
      if (older) list.append(...fresh); else list.replaceChildren(...fresh);
      count();
      more.hidden = groups().filter((g) => !g._done).length >= total || !fresh.length;
      if (older) (fresh[0]?.querySelector('a, button') || list).focus();
    } catch (e) {
      if (signal.aborted || e.name === 'AbortError') return;
      if (e.status === 401) onUnauthorized(); else if (older) toastError(e, 'Nie udało się wczytać'); else list.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
    } finally { more.disabled = false; }
  }
  more.addEventListener('click', () => load(true));
  load(false);

  return h('section.card-panel', { testid: 'settings-reports' }, h('h2', { text: 'Pomyłki w utworach' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pozwól zgłaszać pomyłki' }), h('span.muted', { text: 'Zalogowani mogą na stronie utworu zgłosić źle wyciszone słowo, zły tekst, tonację, tempo albo opis. Po wyłączeniu zebrane zgłoszenia zostają.' }))),
    status, list, more, h('p.note', icon('info'), h('span', { text: 'Poprawki robisz na stronie utworu. Załatwione zgłoszenia znikają po odświeżeniu, a z bazy po 30 dniach.' })));
}
