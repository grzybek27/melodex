// Dostęp do pełnych utworów: bez zgody administratora słychać tylko demo, a pobierania pilnuje serwer.
import { h } from '../util.js';
import { icon } from './icons.js';
import { session } from '../session.js';

export const demoBadge = () => h('span.demo-badge', { testid: 'demo-badge', title: 'Krótki fragment utworu', text: 'Demo' });

/** W miejscu „Pobierz”. Gościa nie odsyła do logowania, bo samo konto nie daje pobierania. */
export const downloadLock = () => h('span.access-note', { testid: 'access-note' }, icon('lock'), session.user ? 'Poproś administratora o dostęp' : 'Tylko demo');
