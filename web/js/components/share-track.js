// „Udostępnij” na stronie utworu.
import { trackLabel } from '../util.js';
import { shareButton } from './share.js';

export const shareTrackButton = (t) => shareButton(`#/t/${t.id}`, { name: trackLabel(t), title: 'Udostępnij utwór', linkLabel: 'Link do utworu', testid: 'share-track', linkTestid: 'track-link' });
