// Ustawienia → Wygląd sklepu → „Podgląd linku do utworu” (docs/API.md, /api/settings/link-preview).
import { api } from '../api.js';
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { spinner } from '../components/ui.js';
import { toast, toastError } from '../components/toast.js';
import { session } from '../session.js';

/** Wysłana wiadomość tak, jak pokaże ją komunikator. Bez podglądu zostaje w niej sam adres. */
function message({ enabled, site, example: x }) {
  const at = site || location.origin;
  return h('figure.link-look', h('figcaption.label', { text: 'Tak wygląda wysłany link' }), h('div.link-message', { testid: 'link-preview-look' },
    enabled ? h('div.link-card', h('img', { src: x.image, alt: '', width: 88, height: 88 }),
      h('div', h('b', { text: x.title }), h('span', { text: x.text }), h('span.muted', { text: new URL(at).host }))) : null,
    h('span.link-address', { text: enabled ? `${at}/u/${x.id}` : `${at}/#/t/${x.id}` })));
}

/** Kiedy podgląd działa, a gdy na pewno nie zadziała: dlaczego. `open(target)`: przejście do innego ustawienia. */
function when({ site, reachable }, open) {
  const testid = 'link-preview-when', at = site ? new URL(site).host : location.host;
  if (reachable) {
    return h('p.note', { testid }, icon('info'), h('span', { text: at === location.host
      ? 'Działa, gdy sklep jest dostępny z internetu: komunikator otwiera wysłany adres jak zwykły gość i stąd bierze okładkę. Taki adres daje przycisk „Udostępnij” na stronie utworu.'
      : `Działa w linkach skopiowanych ze sklepu otwartego pod adresem ${at}. Teraz masz otwarty adres ${location.host} i taki trafia do linków z przycisku „Udostępnij”.` }));
  }
  if (at === location.host) {
    return h('p.note.warn', { testid }, icon('info'), h('span', { text: `Adres ${at} działa tylko w Twojej sieci. Komunikator go nie otworzy, więc nie pokaże okładki ani tytułu. Podgląd zadziała w linkach skopiowanych ze sklepu otwartego pod adresem z internetu.` }));
  }
  return h('div.link-when', { testid }, h('p.note.warn', icon('info'), h('span', { text: `Serwer zna ten sklep tylko pod adresem ${at}, więc komunikator nie dostanie okładki. Pośrednik, np. nginx, musi przekazywać nazwę strony (nagłówek Host). Zamiast tego możesz wpisać adres z internetu w ustawieniach poczty, w polu „Adres tej strony”.` })),
    h('button.btn', { type: 'button', testid: 'link-preview-mail', text: 'Otwórz ustawienia poczty', on: { click: () => open('mail-host') } }));
}

export function linkPreviewSettings(signal, onUnauthorized, open) {
  const on = h('input', { type: 'checkbox', testid: 'link-preview-on', disabled: true, on: { change: save } });
  const body = h('div', spinner('Wczytywanie…'));

  function draw(s) {
    on.checked = s.enabled;
    on.disabled = false;
    body.replaceChildren(s.example ? message(s) : h('p.hint', { testid: 'link-preview-empty', text: 'Przykład pojawi się tutaj, gdy w sklepie będą utwory.' }), s.enabled ? when(s, open) : '');
  }
  async function save() {
    on.disabled = true;
    try {
      draw(await api.saveLinkPreview(on.checked));
      toast('Zapisano', { type: 'ok' });
      session.load().catch(() => {}); // administrator też udostępnia: jego przycisk od razu daje właściwy adres
    } catch (e) {
      on.checked = !on.checked;
      if (e.status === 401) onUnauthorized(); else toastError(e, 'Nie udało się zapisać');
    } finally { on.disabled = false; on.focus({ preventScroll: true }); }
  }

  api.linkPreview(signal).then(draw).catch((e) => {
    if (signal.aborted) return;
    if (e.status === 401) onUnauthorized();
    body.replaceChildren(h('p.field-error', { role: 'alert', text: e.message }));
  });
  return h('section.card-panel', { testid: 'settings-link-preview' }, h('h2', { text: 'Podgląd linku do utworu' }),
    h('p.muted', { text: 'Link wysłany w Messengerze albo WhatsAppie pokazuje okładkę, tytuł i wykonawcę zamiast samego adresu.' }),
    h('label.check-row', on, h('span', h('b', { text: 'Pokazuj podgląd' }), h('span.muted', { text: 'Po wyłączeniu wysłane wcześniej linki dalej otwierają utwór, tylko bez okładki i tytułu.' }))), body);
}
