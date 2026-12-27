// Pobieranie: pojedynczy utwór (także w innej tonacji) i archiwum ZIP.
import { api, MOCK, ZIP_MAX } from '../api.js';
import { trackLabel, nTracks } from '../util.js';
import { toast, toastError } from './toast.js';
import { quotaText } from './access-fields.js';
import { accounts } from '../accounts-api.js';
import { session } from '../session.js';

/** Pobranie z kodu (np. skrót klawiszowy). Przycisk CTA używa natywnego <a download> — patrz components/product.js. */
export async function downloadTrack(t) {
  try {
    if (session.quota) await checkQuota(t);
    toast(`Pobieranie: ${trackLabel(t)}`, { type: 'ok' });
    await api.downloadTrack(t);
    t.downloads = (t.downloads || 0) + 1;
  } catch (e) {
    toastError(e, 'Nie udało się pobrać');
  }
}

/** Przeglądarka nie pokazuje powodu, gdy serwer odmówi pobrania z linku, więc konto z limitem pyta najpierw. */
async function checkQuota(t) {
  try { await api.mayDownload(t); } catch (e) {
    const quota = e.status === 429 && (await accounts.me().catch(() => null))?.quota;
    throw quota ? new Error(quotaText(quota)) : e;
  }
}

/** Obsługa kliknięcia w <a download>: w trybie mock plik powstaje w przeglądarce. */
export function onDownloadClick(e, t) {
  e.stopPropagation();
  if (MOCK || session.quota) { e.preventDefault(); downloadTrack(t); return; }
  toast(`Pobieranie: ${trackLabel(t)}`, { type: 'ok' });
  t.downloads = (t.downloads || 0) + 1;
}

/** Pobiera utwory jako ZIP. Gdy jest ich więcej niż limit serwera, informuje i pobiera pierwsze 200. */
export async function downloadZip(tracks) {
  if (!tracks.length) return false;
  let list = tracks;
  if (list.length > ZIP_MAX) {
    list = list.slice(0, ZIP_MAX);
    toast(`Archiwum może zawierać maks. ${ZIP_MAX} utworów — pobieram pierwsze ${ZIP_MAX}.`, { timeout: 6000 });
  }
  const t = toast(`Przygotowywanie archiwum ZIP (${nTracks(list.length)})…`, { spinner: true, timeout: 0 });
  try {
    await api.downloadZip(list.map((x) => x.id));
    t.update(`Pobieranie archiwum: ${nTracks(list.length)}`, { type: 'ok', timeout: 4000 });
    return true;
  } catch (e) {
    t.close();
    toastError(e, 'Nie udało się pobrać archiwum');
    return false;
  }
}
