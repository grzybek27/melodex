// „Porównaj kopie”: słuchanie plików tego samego nagrania po kolei i decyzja, który zostaje, a który trafia do kosza (docs/API.md, „Porównywanie kopii”).
import { api } from '../api.js';
import { h, fmtNum, fmtSize, fmtTime, plural } from '../util.js';
import { fileJob, filesChanged, jobTrouble } from '../file-jobs.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { toast, toastError } from './toast.js';
import { comparePlayer, letterOf } from './compare.js';

export const specs = (t) => [t.format?.toUpperCase(), t.bitrate && `${fmtNum(t.bitrate)} kb/s`, fmtSize(t.size), t.duration != null && fmtTime(t.duration)].filter(Boolean).join(' · ');
const nFiles = (n) => plural(n, 'plik', 'pliki', 'plików');
let names = 0;

/**
 * `group`: {files: [{track, path, best}]}, najlepszy pierwszy. `writes`: czy włączono zapis w plikach. `place`: np. „3 z 26”.
 * `after(decided)` po decyzji albo „Pomiń” (false) otwiera następną grupę; `closed()` po zamknięciu okna; `undone()` po „Cofnij”.
 * Dla podobnych nagrań: `title`, `keepAll()` zamiast zapamiętania całej grupy i `keepText`, co wtedy się stanie.
 */
export function compareCopies(group, { writes, place = '', after, closed, undone, title = null, keepAll = null, keepText = 'Wszystkie pliki zostaną osobnymi utworami, a Melodex nie pokaże ich więcej jako powtórki.' }) {
  const files = group.files, t = files[0].track, name = `decide-${++names}`;
  let busy = false, moving = false;
  const sound = comparePlayer(files.map((f) => ({ src: api.streamSrc(f.track), name: specs(f.track) })));
  const rows = files.map((f, i) => {
    const radio = (value, text, on) => {
      const box = h('input', { type: 'radio', name: `${name}-${i}`, value, checked: on, disabled: value === 'drop' && !writes, testid: `compare-${value}` });
      box.addEventListener('change', draw);
      return { box, el: h('label.compare-choice', box, h('span', { text })) };
    };
    const keep = radio('keep', 'Zostaje', true), drop = radio('drop', 'Do kosza', false);
    const el = h('li.compare-file', { testid: 'compare-file' }, h('b.compare-letter', { 'aria-hidden': 'true', text: letterOf(i) }),
      h('div.compare-about', title ? h('b', { text: `${f.track.artist} – ${f.track.title}` }) : null, h('div.quality-specs', f.best ? h('span.badge.new', { text: 'Najlepsza jakość' }) : null, h('span', { text: specs(f.track) })), h('code', { text: f.path })),
      sound.button(i), h('div.compare-choices', { role: 'radiogroup', 'aria-label': `Co zrobić z plikiem ${letterOf(i)}` }, keep.el, drop.el));
    return { el, drop: drop.box, id: f.track.id };
  });
  const text = h('p.compare-sum', { role: 'status', testid: 'compare-sum' }), err = h('p.field-error', { role: 'alert', testid: 'compare-error' });
  const skip = h('button.btn.ghost', { type: 'button', testid: 'compare-skip', text: 'Pomiń' });
  const ok = h('button.btn.primary', { type: 'button', testid: 'compare-ok' });
  const keeps = () => rows.filter((r) => !r.drop.checked).map((r) => r.id), drops = () => rows.filter((r) => r.drop.checked).map((r) => r.id);

  function draw() {
    const k = keeps().length, d = drops().length;
    rows.forEach((r) => r.el.classList.toggle('is-dropped', r.drop.checked));
    ok.disabled = skip.disabled = busy;
    if (!k) { ok.disabled = true; text.textContent = 'Przynajmniej jeden plik musi zostać.'; ok.textContent = 'Zatwierdź'; return; }
    ok.textContent = d ? `Do kosza: ${nFiles(d)}` : 'Zostaw wszystkie';
    text.textContent = d ? `${k === 1 ? 'Zostaje 1 plik' : `Zostają ${nFiles(k)}`}. Ulubione, miejsca na listach i oceny przejdą na plik ${letterOf(rows.findIndex((r) => !r.drop.checked))}.`
      : keepText;
  }
  async function undo(copies, made) {
    try {
      const job = await fileJob(() => api.filesRestore(made));
      const trouble = jobTrouble(job);
      if (trouble) { toast(`Nie udało się cofnąć: ${trouble}`, { type: 'error', timeout: 8000 }); return; }
      for (const id of copies) await api.splitTrack(id);
      toast('Cofnięto: pliki wróciły na swoje miejsca', { type: 'ok' });
    } catch (e) { toastError(e, 'Nie udało się cofnąć'); } finally { await filesChanged(); undone?.(); }
  }
  ok.addEventListener('click', async () => {
    const copies = drops();
    busy = true; err.textContent = ''; draw();
    try {
      const job = !copies.length && keepAll ? (await keepAll(), { done: 0, failed: 0, errors: [] }) : await fileJob(() => api.decideCopies(keeps(), copies));
      const trouble = jobTrouble(job);
      if (trouble) toast(`Część plików została na miejscu: ${trouble}`, { type: 'error', timeout: 10000 });
      if (job.done) toast(`Przeniesiono do kosza: ${nFiles(job.done)}`, { type: 'ok', timeout: 8000, action: { label: 'Cofnij', run: () => undo(copies, job.made) } });
      else if (!copies.length) toast('Zostają wszystkie pliki', { type: 'ok' });
      await filesChanged();
      next(true);
    } catch (e) { busy = false; draw(); err.textContent = e.message; }
  });
  skip.addEventListener('click', () => next(false));
  function next(decided) { moving = true; m.close(); after(decided); }

  const m = openModal({ title: title || `${t.artist} – ${t.title}`, wide: true, testid: 'compare-dialog', footer: [skip, ok], onClose() { sound.stop(); if (!moving) closed?.(); },
    body: [h('p.muted', { testid: 'compare-place', text: `${place ? `${place}. ` : ''}Przełączaj się między plikami: każdy gra od tego samego miejsca.` }), sound.el, h('ul.compare-files', rows.map((r) => r.el)),
      writes ? null : h('p.note', icon('info'), h('span', { testid: 'compare-off', text: 'Żeby przenosić pliki do kosza, włącz wyżej „Zapisywanie w plikach”. Bez tego możesz tu tylko posłuchać i zostawić wszystkie.' })), text, err] });
  draw();
  return m;
}
