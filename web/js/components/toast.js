// Powiadomienia (toast) i tooltip.
import { h } from '../util.js';
import { icon } from './icons.js';

/**
 * toast('Tekst', {type:'info'|'ok'|'error', timeout, spinner, action:{label, run}})
 * Zwraca {update(msg, opts), close()}.
 */
export function toast(msg, { type = 'info', timeout = 3500, action, spinner = false } = {}) {
  const host = document.getElementById('toasts');
  const lead = () => (spinner ? h('div.spinner.sm') : type === 'error' ? icon('error') : type === 'ok' ? icon('check') : icon('info'));
  const text = h('span.toast-msg', { text: msg });
  const el = h('div.toast', { role: type === 'error' ? 'alert' : 'status', testid: 'toast' }, lead(), text);
  if (action) el.append(h('button.toast-action', { type: 'button', text: action.label, on: { click: () => { action.run(); close(); } } }));
  el.classList.toggle('error', type === 'error');
  host.append(el);
  while (host.children.length > 4) host.firstElementChild.remove();

  let timer;
  function close() {
    clearTimeout(timer);
    el.classList.add('out');
    setTimeout(() => el.remove(), 200);
  }
  if (timeout) timer = setTimeout(close, timeout);
  return {
    close,
    update(m, opts = {}) {
      text.textContent = m;
      if (opts.type) {
        el.firstElementChild.replaceWith(opts.type === 'error' ? icon('error') : opts.type === 'ok' ? icon('check') : icon('info'));
        el.classList.toggle('error', opts.type === 'error');
      }
      if (opts.timeout) { clearTimeout(timer); timer = setTimeout(close, opts.timeout); }
    },
  };
}

/** Jednolity komunikat błędu API (błędy przerwania są ignorowane). */
export function toastError(e, prefix = '') {
  if (e && e.name === 'AbortError') return;
  const msg = (e && e.message) || 'Nieznany błąd';
  toast(prefix ? `${prefix}: ${msg}` : msg, { type: 'error', timeout: 6000 });
}

// ---------- Tooltip ----------
const tipEl = () => document.getElementById('tooltip');

export function showTip(x, y, content) {
  const t = tipEl();
  t.replaceChildren(...[].concat(content));
  t.hidden = false;
  const half = t.offsetWidth / 2 + 8;
  t.style.left = `${Math.max(half, Math.min(innerWidth - half, x))}px`;
  t.style.top = `${Math.max(t.offsetHeight + 16, y)}px`;
}
export function hideTip() { tipEl().hidden = true; }

/** Tooltip dla elementu: fn() zwraca zawartość (węzły lub tekst). Działa też z klawiatury (focus). */
export function withTip(el, fn) {
  el.addEventListener('pointermove', (e) => showTip(e.clientX, e.clientY, fn(e)));
  el.addEventListener('pointerleave', hideTip);
  el.addEventListener('focus', () => {
    const r = el.getBoundingClientRect();
    showTip(r.left + r.width / 2, r.top, fn());
  });
  el.addEventListener('blur', hideTip);
  return el;
}
