// „Udostępnij” na stronie utworu: systemowe okno udostępniania, a gdzie go nie ma, okno z linkiem.
import { h, trackLabel } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { copyField, pageUrl } from './copy-field.js';

export function shareTrackButton(t) {
  const path = `#/t/${t.id}`;
  const b = h('button.icon-btn', { type: 'button', testid: 'share-track', title: 'Udostępnij', 'aria-label': `Udostępnij: ${trackLabel(t)}` }, icon('share'));
  const dialog = () => openModal({ title: 'Udostępnij utwór', testid: 'share-track-dialog', body: [h('p.muted.dialog-what', { text: trackLabel(t) }), copyField(path, { label: 'Link do utworu', testid: 'track-link' })] });
  b.addEventListener('click', async () => {
    if (!navigator.share) { dialog(); return; } // przeglądarka daje je tylko po HTTPS
    try { await navigator.share({ title: trackLabel(t), url: pageUrl(path) }); } catch (e) { if (e.name !== 'AbortError') dialog(); }
  });
  return b;
}
