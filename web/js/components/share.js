// „Udostępnij”: systemowe okno udostępniania, a gdzie go nie ma, okno z linkiem.
import { h } from '../util.js';
import { icon } from './icons.js';
import { openModal } from './modal.js';
import { copyField, pageUrl } from './copy-field.js';

/** shareButton(ścieżka dla pageUrl, {name, title, linkLabel, testid, linkTestid}); okno ma testid „{testid}-dialog”. */
export function shareButton(path, { name, title, linkLabel, testid, linkTestid }) {
  const b = h('button.icon-btn', { type: 'button', testid, title: 'Udostępnij', 'aria-label': `Udostępnij: ${name}` }, icon('share'));
  const dialog = () => openModal({ title, testid: `${testid}-dialog`, body: [h('p.muted.dialog-what', { text: name }), copyField(path, { label: linkLabel, testid: linkTestid })] });
  b.addEventListener('click', async () => {
    if (!navigator.share) { dialog(); return; } // przeglądarka daje je tylko po HTTPS
    try { await navigator.share({ title: name, url: pageUrl(path) }); } catch (e) { if (e.name !== 'AbortError') dialog(); }
  });
  return b;
}
