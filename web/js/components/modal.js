// Okno modalne — dostępne z klawiatury (Esc, pułapka fokusu).
import { h } from '../util.js';
import { icon } from './icons.js';

/**
 * openModal({title, body, footer, testid, onClose}) -> {el, close}. `locked`: zamyka je tylko kod, nie Esc ani kliknięcie obok.
 */
export function openModal({ title, body, footer, testid = 'modal', onClose, wide = false, locked = false }) {
  const prevFocus = document.activeElement;
  const titleId = `m-${Math.random().toString(36).slice(2, 8)}`;
  const closeBtn = h('button.icon-btn', { type: 'button', 'aria-label': 'Zamknij', title: 'Zamknij (Esc)' }, icon('close'));
  const dialog = h('div.modal', { role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId, testid },
    h('header.modal-head', h('h2', { id: titleId, text: title }), locked ? null : closeBtn),
    h('div.modal-body', body),
    footer ? h('footer.modal-foot', footer) : null);
  if (wide) dialog.classList.add('wide');
  const backdrop = h('div.backdrop', dialog);
  document.body.append(backdrop);
  document.getElementById('app')?.setAttribute('inert', '');

  const focusables = () => [...dialog.querySelectorAll('button:not([disabled]), a[href], input:not([disabled]), select, [tabindex="0"]')].filter((e) => e.getClientRects().length); // bez ukrytych: okno bywa w dwóch krokach
  (dialog.querySelector('[autofocus]') || focusables()[locked ? 0 : 1] || closeBtn).focus();

  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); if (!locked) close(); }
    if (e.key === 'Tab') {
      const f = focusables();
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  };
  document.addEventListener('keydown', onKey, true);
  backdrop.addEventListener('pointerdown', (e) => { if (e.target === backdrop && !locked) close(); });
  closeBtn.addEventListener('click', () => close());

  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    document.removeEventListener('keydown', onKey, true);
    document.getElementById('app')?.removeAttribute('inert');
    backdrop.remove();
    onClose?.();
    prevFocus?.focus?.();
  }
  return { el: dialog, close };
}
