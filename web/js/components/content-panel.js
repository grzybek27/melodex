// Strona utworu, tylko administrator: skąd wzięło się oznaczenie treści i ręczna poprawka.
import { api } from '../api.js';
import { h, fmtDate, plural } from '../util.js';
import { icon } from './icons.js';
import { toast } from './toast.js';
import { actionFailed } from './track-actions.js';
import { KINDS, kindNames, contentLine } from './content-mark.js';

const REASON = { no_text: 'Niesprawdzony: utwór nie ma tekstu.', waiting: 'Tekst czeka na sprawdzenie. Potrwa to najwyżej kilka minut.', language: 'Niesprawdzony: tekst nie jest po polsku ani po angielsku, a tylko te języki zna słownik.' };

export async function loadContentPanel(host, t, signal) {
  let info;
  try { info = await api.trackContent(t.id, signal); } catch (e) {
    if (e.name !== 'AbortError') console.warn(e); // np. starszy serwer
    return;
  }
  const body = h('div');
  const heading = h('h2', { text: 'Oznaczenie treści', tabindex: '-1' });
  host.append(h('section.card-panel.content-panel', { testid: 'content-panel' }, heading, body));

  function status() {
    if (info.manual) return `Ustalone przez Ciebie lub innego administratora (${fmtDate(info.manual.at)}): ${kindNames(info.manual.kinds) || 'nic kontrowersyjnego'}.`;
    if (!info.checked) return REASON[info.reason];
    return info.kinds.length ? `Automat znalazł: ${kindNames(info.kinds)}.` : 'Automat nic nie znalazł. Mógł coś przeoczyć, zwłaszcza treści opisane nie wprost.';
  }

  /** Linijka z zaznaczonymi słowami; miejsca liczy serwer w znakach, nie w jednostkach UTF-16. */
  function quote({ line, text, marks }) {
    const chars = [...text], parts = [];
    let at = 0;
    for (const [a, b] of marks) {
      if (b <= at) continue;
      parts.push(chars.slice(at, Math.max(a, at)).join(''), h('mark', { text: chars.slice(Math.max(a, at), b).join('') }));
      at = b;
    }
    parts.push(chars.slice(at).join(''));
    return h('li', h('span.muted', { text: `${line}. ` }), parts);
  }
  const reasons = () => info.hits.map((x) => h('div.content-why', { testid: 'content-why' }, h('b', { text: KINDS[x.kind] }),
    x.enough ? null : h('span.muted', { text: ' · za słabe poszlaki, żeby oznaczyć' }),
    h('ul', x.lines.map(quote)), x.more ? h('p.muted', { text: `I jeszcze ${plural(x.more, 'linijka', 'linijki', 'linijek')}.` }) : null));

  function draw() {
    const now = new Set(info.checked ? info.kinds : []);
    const boxes = Object.entries(KINDS).map(([id, name]) => ({ id, el: h('input', { type: 'checkbox', testid: `content-${id}`, checked: now.has(id) }), name }));
    const save = h('button.btn.primary', { type: 'submit', testid: 'content-save' }, icon('check'), 'Zapisz oznaczenie');
    const back = info.manual ? h('button.btn', { type: 'button', testid: 'content-auto', on: { click: () => send(null) } }, icon('refresh'), 'Wróć do automatu') : null;
    const form = h('form', { testid: 'content-form', on: { submit: (e) => { e.preventDefault(); send(boxes.filter((b) => b.el.checked).map((b) => b.id)); } } },
      h('fieldset.plain.content-kinds', h('legend', { text: 'Popraw, jeśli automat się pomylił' }), boxes.map((b) => h('label.check-line', b.el, h('span', { text: b.name })))),
      h('p.muted', { text: 'Zapisane oznaczenie zostaje na stałe, także po zmianie tekstu i ponownym sprawdzaniu. Bez zaznaczeń utwór będzie miał opis „Nie znaleziono”.' }),
      h('div.set-actions', save, back));
    const why = info.hits.length ? h('details', { testid: 'content-reasons', open: info.hits.some((x) => x.enough) && !info.manual }, h('summary', { text: 'Które słowa zdecydowały' }), h('p.muted', { text: 'Cytaty widzi tylko administrator.' }), reasons()) : null;
    body.replaceChildren(h('p', { testid: 'content-status', role: 'status', text: status() }), ...(why ? [why] : []), form);

    async function send(kinds) {
      save.disabled = true;
      if (back) back.disabled = true;
      try {
        info = await api.saveTrackContent(t.id, kinds);
        if (signal.aborted) return;
        api.invalidate();
        if (t.content) {
          t.content = info.checked ? { checked: true, kinds: info.kinds, source: info.source } : { checked: false, reason: info.reason };
          document.querySelector('[data-testid="content-line"]')?.replaceWith(contentLine(t));
        }
        draw();
        document.dispatchEvent(new CustomEvent('melodex:content', { detail: t.id })); // słucha clean-panel.js
        heading.focus({ preventScroll: true });
        toast(kinds ? 'Zapisano oznaczenie' : 'Przywrócono wynik automatu', { type: 'ok' });
      } catch (e) { save.disabled = false; if (back) back.disabled = false; if (!signal.aborted) actionFailed(e, 'Nie udało się zapisać oznaczenia'); }
    }
  }
  draw();
}
