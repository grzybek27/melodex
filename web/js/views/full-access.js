// Strona „Pełny dostęp” (#/dostep, #/kod/ABCD): prośba do administratora i kod dostępu.
import { accounts } from '../accounts-api.js';
import { h, fmtDate } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { field, bindForm, required } from '../components/form.js';
import { loginHref, actionFailed } from '../components/track-actions.js';
import { dayName, limitName } from '../components/access-fields.js';
import { toast } from '../components/toast.js';
import { session } from '../session.js';
import { setTitle } from '../brand.js';

/** „do 31.12.2026 włącznie, 10 na dzień, grupa: DJ-e” */
const given = (g) => [g.access_until ? `do ${dayName(g.access_until)} włącznie` : 'bez końca', g.download_limit ? `pobrania: ${limitName(g.download_limit)}` : 'bez limitu pobrań', g.group && `grupa: ${g.group}`].filter(Boolean).join(', ');

export async function fullAccessView(root, { params }) {
  setTitle('Pełny dostęp');
  let code = params.code || '';
  if (!session.user) {
    root.append(emptyState('lock', code ? 'Masz kod dostępu' : 'Pełny dostęp', `${code ? 'Kod wykorzystasz po zalogowaniu.' : 'Bez konta słuchasz fragmentów demo.'} Zaloguj się${session.registration ? ' albo załóż konto' : ''}, a wrócisz na tę stronę.`,
      h('div.empty-actions', h('a.btn.primary', { href: loginHref(), testid: 'access-login', text: 'Zaloguj się' }),
        session.registration ? h('a.btn', { href: loginHref().replace('#/login', '#/register'), testid: 'access-register', text: 'Załóż konto' }) : null)));
    return;
  }
  const head = h('div.page-head', h('div', h('h1', { text: 'Pełny dostęp' }), h('div.sub', { testid: 'access-state', role: 'status' })));
  const body = h('div.access-page');
  root.append(head, body);
  const draw = (used = false) => {
    if (used) code = '';
    const until = session.user.access_until;
    head.querySelector('.sub').textContent = session.canDownload ? `Słuchasz całych utworów i możesz je pobierać${until ? ` do ${dayName(until)} włącznie` : ''}.`
      : `${until ? `Pełny dostęp skończył się po ${dayName(until)}. ` : ''}Teraz słuchasz fragmentów demo.`;
    body.replaceChildren(...[
      session.features.has('access-codes') ? codeCard(code, draw) : null,
      session.features.has('access-request') && !session.canDownload ? requestCard(draw) : null,
    ].filter(Boolean));
    if (!body.children.length && !session.canDownload) body.append(h('p.muted', { text: 'O pełne utwory i pobieranie poproś administratora tego sklepu.' }));
  };
  draw();
}

// ---------- prośba ----------
function requestCard(redraw) {
  const r = session.accessRequest, card = (...kids) => h('section.card-panel', { testid: 'access-request' }, h('h2', { text: 'Poproś o dostęp' }), kids);
  const refresh = async () => { await session.refresh(); redraw(); };
  if (r?.status === 'open') {
    const back = h('button.btn.ghost', { type: 'button', testid: 'request-withdraw', text: 'Wycofaj prośbę' });
    back.addEventListener('click', async () => { back.disabled = true; try { await accounts.withdrawAccess(); await refresh(); toast('Wycofano prośbę'); } catch (e) { back.disabled = false; actionFailed(e); } });
    return card(h('p', { testid: 'request-state' }, h('b', { text: 'Prośba czeka na odpowiedź.' }), ` Wysłana ${fmtDate(r.created_at, true)}.`), r.note ? h('blockquote.access-quote', { text: r.note }) : null, h('div.actions-inline', back));
  }
  const declined = r?.status === 'declined' && [h('p', { testid: 'request-state', text: 'Ostatnia prośba nie została przyjęta.' }), r.answer ? h('blockquote.access-quote', { testid: 'request-answer', text: r.answer }) : null];
  if (declined && Date.parse(r.again_at) > Date.now()) return card(declined, h('p.muted', { text: `Ponownie możesz poprosić od ${fmtDate(r.again_at)}.` }));
  const note = field('request-note', 'Wiadomość (opcjonalnie)', { multiline: true, maxlength: 500, hint: 'Napisz na przykład, kim jesteś i do czego potrzebujesz utworów.' });
  const send = h('button.btn.primary', { type: 'submit', testid: 'request-send' }, icon('check'), 'Wyślij prośbę');
  const form = h('form', { testid: 'request-form', novalidate: true }, note.el, send);
  bindForm(form, send, { send: async () => { await accounts.askAccess(note.value); await refresh(); toast('Wysłano prośbę', { type: 'ok' }); }, onError: (e) => { if (e.status === 401) actionFailed(e); return null; } });
  return card(declined || h('p.muted', { text: 'Z pełnym dostępem słuchasz całych utworów i możesz je pobierać. Decyduje administrator sklepu.' }), form);
}

// ---------- kod ----------
function codeCard(value, redraw) {
  const code = field('access-code', 'Kod', { value, maxlength: 100, autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false', placeholder: 'XXXX-XXXX-XXXX' });
  const what = h('p', { testid: 'code-gives', role: 'status' });
  const check = h('button.btn', { type: 'submit', testid: 'code-check', text: 'Sprawdź kod' });
  const use = h('button.btn.primary', { type: 'button', testid: 'code-use', hidden: true }, icon('check'), 'Użyj kodu');
  const reset = () => { use.hidden = true; check.hidden = false; what.textContent = ''; };
  code.input.addEventListener('input', reset);
  const form = h('form', { testid: 'code-form', novalidate: true }, code.el, what, h('div.actions-inline', check, use));
  bindForm(form, check, {
    check: () => [required(code, 'Wpisz kod.')],
    send: async () => { what.textContent = `Ten kod daje pełny dostęp: ${given(await accounts.accessCode(code.value, true))}.`; check.hidden = true; use.hidden = false; use.focus(); },
    onError: (e) => { if (e.status === 401) { actionFailed(e); return null; } return [code, e.message]; },
  });
  use.addEventListener('click', async () => {
    use.disabled = true;
    try {
      const g = await accounts.accessCode(code.value, false);
      history.replaceState(history.state, '', '#/dostep'); // odświeżenie strony nie pokaże zużytego kodu
      if (!await session.refresh()) await session.load();
      redraw(true);
      toast(`Masz pełny dostęp: ${given(g)}`, { type: 'ok' });
    } catch (e) { reset(); if (e.status === 401) actionFailed(e); else { code.setError(e.message); code.input.focus(); } } finally { use.disabled = false; }
  });
  return h('section.card-panel', { testid: 'access-code-card' }, h('h2', { text: 'Mam kod' }), h('p.muted', { text: 'Najpierw zobaczysz, co daje kod, a potem zdecydujesz, czy go użyć.' }), form);
}
