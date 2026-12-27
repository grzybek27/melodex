// Dostęp do pełnych utworów: bez zgody administratora słychać tylko demo, a pobierania pilnuje serwer.
import { h } from '../util.js';
import { icon } from './icons.js';
import { session } from '../session.js';

export const demoBadge = () => h('span.demo-badge', { testid: 'demo-badge', title: 'Krótki fragment utworu', text: 'Demo' });

/** Czy klient może coś zrobić na stronie „Pełny dostęp”. */
export const canAsk = () => session.features.has('access-request') || session.features.has('access-codes');

/** W miejscu „Pobierz”. Gościa nie odsyła do logowania, bo samo konto nie daje pobierania. */
export const downloadLock = () => (canAsk() ? h('a.access-note', { testid: 'access-note', href: '#/dostep' }, icon('lock'), session.accessRequest?.status === 'open' ? 'Prośba o dostęp wysłana' : 'Uzyskaj pełny dostęp') : h('span.access-note', { testid: 'access-note' }, icon('lock'), session.user ? 'Poproś administratora o dostęp' : 'Tylko demo'));
