// Strona utworu: wybór „Cały utwór | Demo”, opis fragmentu demo i jego poprawka przez administratora.
import { api } from '../api.js';
import { h, fmtTime } from '../util.js';
import { toast } from './toast.js';
import { demoBadge } from './access.js';
import { field, bindForm } from './form.js';
import { preferDemo } from '../demo.js';
import { player } from '../player.js';
import { session } from '../session.js';

const SOURCE = { manual: 'ustawiony ręcznie', lyrics: 'refren z tekstu', audio: 'refren wykryty z dźwięku' };

/** „1:02,5” albo „62.5” → sekundy; NaN, gdy to nie czas. */
export function parseTime(s) {
  const m = /^(?:(\d+):)?(\d+(?:[.,]\d+)?)$/.exec(s.trim());
  return m ? Number(m[1] || 0) * 60 + Number(m[2].replace(',', '.')) : NaN;
}

/**
 * demoPanel(t, {position(), onRange(range|null, draft), onMode()}) -> {el, destroy()}
 * position: bieżąca chwila w całym utworze; onRange(range, draft): {start, duration} do zaznaczenia; draft to niezapisany podgląd.
 */
export function demoPanel(t, { position, onRange, onMode }) {
  if (!session.offers('demo')) {
    const off = session.canDownload ? h('div', { hidden: true }) : h('div.demo-panel', { testid: 'demo-off' }, h('span.demo-text', { text: 'Odsłuch dem jest wyłączony.' }));
    return { el: off, destroy() {} };
  }
  let info = null, gone = false;
  const text = h('span.demo-text', { testid: 'demo-text' });
  const el = h('div.demo-panel', { testid: 'demo-panel' });

  const setInfo = (next) => {
    info = next;
    const known = info.start != null;
    text.textContent = known ? `Fragment ${fmtTime(info.start)}–${fmtTime(info.start + info.duration)}${SOURCE[info.source] ? ` · ${SOURCE[info.source]}` : ''}` : 'Fragment demo powstanie przy pierwszym odsłuchu';
    onRange(known ? info : null);
  };

  if (session.canDownload) {
    const modes = [['full', 'Cały utwór'], ['demo', 'Demo']].map(([mode, label]) => {
      const b = h('button', { type: 'button', testid: `mode-${mode}`, 'aria-pressed': String(mode === 'full'), text: label });
      b.addEventListener('click', () => {
        if (b.getAttribute('aria-pressed') === 'true') return;
        modes.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        const at = mode === 'full' ? position() : 0;
        preferDemo(mode === 'demo' ? t.id : null);
        if (player.current?.id === t.id) { if (player.active) player.playTrack(player.current.demoOnly ? t : player.current, at); else player.stop(); }
        onMode();
      });
      return b;
    });
    el.append(h('div.segmented', { role: 'group', 'aria-label': 'Co odtwarzać' }, modes));
  } else el.append(demoBadge());
  el.append(text);

  if (session.isAdmin) {
    const edit = h('button.btn.sm', { type: 'button', testid: 'demo-edit', text: 'Zmień fragment demo', 'aria-expanded': 'false' });
    const form = editor();
    edit.addEventListener('click', () => form.open(form.el.hidden));
    el.append(edit, form.el);

    function editor() {
      const start = field('demo-start', 'Początek (min:sek)', { autocomplete: 'off', inputmode: 'text', maxlength: 9 });
      const length = field('demo-duration', 'Długość (s)', { type: 'number', min: '15', max: '60', step: '1' });
      const here = h('button.btn.sm', { type: 'button', testid: 'demo-here', text: 'Od bieżącej chwili' });
      const save = h('button.btn.sm.primary', { type: 'submit', testid: 'demo-save', text: 'Zapisz' });
      const auto = h('button.btn.sm', { type: 'button', testid: 'demo-auto', text: 'Przywróć automatyczny' });
      const cancel = h('button.btn.sm.ghost', { type: 'button', text: 'Anuluj' });
      const box = h('form.demo-form', { testid: 'demo-form', hidden: true, novalidate: true }, start.el, length.el, h('div.demo-actions', here, save, auto, cancel));
      const values = () => ({ start: parseTime(start.value), duration: Number(length.value) });
      const setStart = (sec) => {
        const tenths = Math.round(sec * 10), s = (tenths % 600) / 10;
        start.input.value = `${Math.floor(tenths / 600)}:${s < 10 ? '0' : ''}${String(s).replace('.', ',')}`;
      };
      const preview = () => { const v = values(); onRange(Number.isFinite(v.start) && v.duration > 0 ? v : null, true); };

      function open(on) {
        box.hidden = !on;
        edit.setAttribute('aria-expanded', String(on));
        if (on) {
          setStart(info?.start ?? 0);
          length.input.value = String(Math.round(info?.duration ?? 30));
          auto.hidden = info?.source !== 'manual';
          start.input.focus();
          preview();
        } else { onRange(info?.start != null ? info : null); edit.focus(); }
      }
      const saved = (next, msg) => {
        if (gone) return;
        // Grające demo to stary fragment, więc nie zostaje pod nowym opisem.
        if (player.current?.id === t.id && player.demo) player.stop();
        setInfo(next);
        open(false);
        toast(msg, { type: 'ok' });
      };
      box.addEventListener('input', preview);
      box.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); open(false); } });
      here.addEventListener('click', () => { setStart(position()); start.setError(''); preview(); });
      cancel.addEventListener('click', () => open(false));
      bindForm(box, save, {
        check: () => {
          const v = values();
          return [[start, !Number.isFinite(v.start) && 'Wpisz czas, np. 1:05.'], [length, !(v.duration > 0) && 'Wpisz długość w sekundach.']];
        },
        send: async () => saved(await api.saveDemo(t.id, values()), 'Zapisano fragment demo'),
      });
      auto.addEventListener('click', async () => {
        auto.disabled = true;
        try { saved(await api.resetDemo(t.id), 'Przywrócono automatyczny fragment'); } catch (e) { start.setError(e.message); } finally { auto.disabled = false; }
      });
      return { el: box, open };
    }
  }

  // Automat zna fragment dopiero po analizie, a ta rusza przy pierwszym odsłuchu.
  const onPrepared = (e) => { if (e.detail.id === t.id) setInfo(e.detail.info); };
  player.addEventListener('demo', onPrepared);
  api.demoInfo(t.id, 0).then((i) => { if (!gone) setInfo(i); }).catch((e) => console.warn('Demo:', e));
  return {
    el,
    destroy() { gone = true; preferDemo(null); player.removeEventListener('demo', onPrepared); },
  };
}
