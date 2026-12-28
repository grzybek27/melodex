// „Udostępnij” na stronie utworu.
import { trackLabel } from '../util.js';
import { session } from '../session.js';
import { shareButton } from './share.js';

/** Pod adresem /u/5 komunikator znajdzie okładkę i tytuł, a człowiek trafi z niego na stronę utworu (docs/API.md, „Podgląd linku”). */
const address = (t) => (session.features.has('link_preview') ? `u/${t.id}` : `#/t/${t.id}`);

export const shareTrackButton = (t) => shareButton(address(t), { name: trackLabel(t), title: 'Udostępnij utwór', linkLabel: 'Link do utworu', testid: 'share-track', linkTestid: 'track-link' });
