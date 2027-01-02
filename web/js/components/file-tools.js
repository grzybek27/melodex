// Plik utworu: podmiana na lepszy i przeniesienie do kosza, na stronie utworu i dla zaznaczonych (docs/API.md, „Podmiana pliku” i „Zapisywanie w plikach”). Tylko administrator.
import { api } from '../api.js';
import { h, fmtNum, fmtSize, fmtTime, nTracks, trackLabel } from '../util.js';
import { fileJob, filesChanged, jobTrouble, sendReplacement } from '../file-jobs.js';
import { navigate, render } from '../router.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { toast, toastError } from './toast.js';
import { confirmDialog } from './lists.js';
import { comparePlayer } from './compare.js';

const ACCEPT = '.mp3,.flac,.m4a,.ogg,.opus,.wav,.aac';
const WARN = {
  length: 'Nowy plik ma inną długość. Posłuchaj, czy to na pewno to samo nagranie.',
  bitrate: 'Nowy plik ma niższy bitrate niż obecny.',
  lossy: 'Obecny plik jest bezstratny, a nowy jest skompresowany, więc brzmi gorzej albo najwyżej tak samo.',
};

async function undo(made, then) {
  try {
    const trouble = jobTrouble(await fileJob(() => api.filesRestore(made)));
    toast(trouble ? `Nie udało się cofnąć: ${trouble}` : 'Cofnięto', { type: trouble ? 'error' : 'ok', timeout: 8000 });
  } catch (e) { toastError(e, 'Nie udało się cofnąć'); }
  await filesChanged();
  then();
}

/** Pyta i przenosi utwory do kosza. `done()`: co pokazać potem. */
export function trashTracks(tracks, { done }) {
  const one = tracks.length === 1, what = one ? `„${trackLabel(tracks[0])}”` : nTracks(tracks.length);
  confirmDialog({
    title: one ? 'Przenieść utwór do kosza?' : `Przenieść do kosza ${what}?`, label: 'Przenieś do kosza',
    text: `${one ? `${what} zniknie` : 'Te utwory znikną'} ze sklepu, a ${one ? 'plik trafi' : 'pliki trafią'} do kosza. Do czasu opróżnienia kosza możesz ${one ? 'go' : 'je'} przywrócić, razem z miejscami na listach, ulubionymi i ocenami.`,
    async run() {
      const job = await fileJob(() => api.filesTrashTracks(tracks.map((t) => t.id)));
      const trouble = jobTrouble(job);
      if (trouble && !job.done) throw new Error(trouble);
      await filesChanged();
      if (trouble) toast(`Nie udało się przenieść ${nTracks(tracks.length - job.done)}: ${trouble}`, { type: 'error', timeout: 10000 });
      toast(`Przeniesiono do kosza: ${one ? trackLabel(tracks[0]) : nTracks(job.done)}`, { type: 'ok', timeout: 8000, action: { label: 'Cofnij', run() {
        const from = location.hash;
        undo(job.made, () => location.hash === from && (one ? navigate(`#/t/${tracks[0].id}`) : render())); // kto poszedł dalej, zostaje tam, gdzie jest
      } } });
      done();
    },
  });
}

/** Przycisk na stronie utworu. */
export function fileButton(t) {
  const b = h('button.btn.edit-open', { type: 'button', testid: 'file-open', 'aria-haspopup': 'dialog', 'aria-label': `Plik utworu: ${trackLabel(t)}` }, icon('file'), 'Plik');
  b.addEventListener('click', () => fileDialog(t));
  return b;
}

function fileDialog(t) {
  const ctrl = new AbortController();
  let upload = null, sound = null, url = null, approved = false;
  const body = h('div.file-dialog'), err = h('p.field-error', { role: 'alert', testid: 'file-error' });
  const input = h('input', { type: 'file', accept: ACCEPT, hidden: true, tabindex: '-1', testid: 'file-input' });
  const m = openModal({ title: 'Plik utworu', wide: true, testid: 'file-dialog', body: [body, err, input], onClose() {
    ctrl.abort();
    drop();
  } });
  function drop() {
    sound?.stop(); sound = null;
    if (url) URL.revokeObjectURL(url);
    url = null;
    if (upload && !approved) api.replaceCancel(upload).catch(() => {}); // gdy się nie uda, serwer sprzątnie go po dobie
    upload = null;
  }

  function start() {
    drop();
    const choose = h('button.btn.primary', { type: 'button', testid: 'file-choose' }, icon('upload'), 'Wybierz lepszy plik');
    choose.addEventListener('click', () => input.click());
    const bin = h('button.btn.danger', { type: 'button', testid: 'file-trash' }, icon('trash'), 'Przenieś do kosza');
    bin.addEventListener('click', () => { m.close(); trashTracks([t], { done: () => navigate('#/') }); });
    body.replaceChildren(h('p', h('b', { text: trackLabel(t) }), h('br'), h('span.muted', { text: facts(t) })),
      h('h3.set-h3', { text: 'Podmień na lepszy' }), h('p.muted', { text: 'Utwór zostaje ten sam: opis, okładka, miejsca na listach, ulubione, oceny i statystyki. Zmienia się tylko dźwięk, a dawny plik trafia do kosza. Najpierw porównasz oba.' }), h('div.set-actions', choose),
      h('h3.set-h3', { text: 'Usuń ze sklepu' }), h('p.muted', { text: 'Plik trafi do kosza, skąd możesz go przywrócić.' }), h('div.set-actions', bin));
  }
  const facts = (x) => [x.format?.toUpperCase(), x.bitrate && `${fmtNum(x.bitrate)} kb/s`, x.size && fmtSize(x.size), x.duration != null && fmtTime(x.duration)].filter(Boolean).join(' · ');

  input.addEventListener('change', async () => {
    const file = input.files[0];
    input.value = '';
    if (!file) return;
    err.textContent = '';
    const fill = h('i'), bar = h('div.progress', { role: 'progressbar', 'aria-label': 'Wysyłanie pliku', 'aria-valuemin': '0', 'aria-valuemax': '100' }, fill), text = h('p', { role: 'status', tabindex: '-1', text: `Wysyłanie: ${file.name}` });
    body.replaceChildren(text, bar);
    text.focus();
    try {
      upload = await sendReplacement(t.id, file, { signal: ctrl.signal, onProgress(share) { const p = Math.floor(share * 100); fill.style.width = `${p}%`; bar.setAttribute('aria-valuenow', String(p)); } });
      text.textContent = 'Sprawdzanie pliku…';
      const c = await api.replaceCheck(upload);
      if (!ctrl.signal.aborted) decide(c, file);
    } catch (e) {
      if (ctrl.signal.aborted || e.name === 'AbortError') return;
      err.textContent = e.message;
      start();
      body.querySelector('[data-testid="file-choose"]').focus();
    }
  });

  function decide(c, file) {
    url = URL.createObjectURL(file);
    sound = comparePlayer([{ src: api.streamSrc(t), name: 'obecny' }, { src: url, name: 'nowy' }]);
    const side = (i, name, x, extra) => h('li.compare-file', { testid: 'file-side' }, h('b.compare-letter', { 'aria-hidden': 'true', text: 'AB'[i] }), h('div.compare-about', h('b', { text: name }), h('span', { text: facts(x) }), extra && h('span.muted', { text: extra })), sound.button(i));
    const ok = h('button.btn.primary', { type: 'button', testid: 'file-replace', text: 'Podmień plik' });
    const other = h('button.btn.ghost', { type: 'button', testid: 'file-other', text: 'Wybierz inny plik', on: { click: () => { start(); input.click(); } } });
    const head = h('p', { tabindex: '-1', text: 'Posłuchaj obu i zdecyduj. Po przełączeniu drugi gra od tego samego miejsca.' });
    body.replaceChildren(...[head, sound.el, h('ul.compare-files', side(0, 'Obecny', c.old), side(1, 'Nowy', c.new, file.name)),
      ...c.warnings.map((w) => h('p.note.warn', { testid: `file-warn-${w}` }, icon('error'), h('span', { text: WARN[w] || w }))),
      c.same_as && h('p.note.warn', { testid: 'file-same' }, icon('error'), h('span', { text: `Taki sam plik jest już w sklepie jako „${trackLabel(c.same_as)}”.` })),
      h('div.set-actions', ok, other)].filter(Boolean));
    head.focus();
    ok.addEventListener('click', async () => {
      ok.disabled = other.disabled = true;
      err.textContent = '';
      approved = true;
      try {
        const job = await fileJob(() => api.replaceApprove(c.id, t.id));
        const trouble = jobTrouble(job);
        if (trouble) throw new Error(trouble);
        await filesChanged();
        m.close();
        toast('Podmieniono plik. Dawny jest w koszu.', { type: 'ok', timeout: 8000, action: { label: 'Cofnij', run: () => undo(job.made, render) } });
        render();
      } catch (e) { approved = false; ok.disabled = other.disabled = false; err.textContent = e.message; }
    });
  }
  start();
}
