// Ekrany wspólne: pusta biblioteka, błąd ładowania, nie znaleziono.
import { h } from '../util.js';
import { icon } from '../components/icons.js';
import { emptyState } from '../components/ui.js';
import { render } from '../router.js';
import { session } from '../session.js';

export function emptyLibrary() {
  if (!session.isAdmin && !session.setup) return emptyState('note', 'Nie ma tu jeszcze muzyki', 'Utwory pojawią się tutaj, gdy doda je administrator.');
  return emptyState('folderOpen', 'Biblioteka jest pusta',
    'Dodaj folder z muzyką w ustawieniach i uruchom skanowanie. Utwory pojawią się tutaj automatycznie.',
    h('a.btn.primary', { href: '#/settings/biblioteka', testid: 'empty-go-settings' }, icon('settings'), 'Przejdź do ustawień'));
}

export async function errorView(root, { error }) {
  const offline = error && error.status === 0;
  const retry = h('button.btn.primary', { type: 'button', testid: 'retry' }, icon('refresh'), 'Spróbuj ponownie');
  retry.addEventListener('click', () => render());
  root.append(emptyState('error',
    offline ? 'Brak połączenia z serwerem' : 'Nie udało się wczytać strony',
    offline ? 'Sprawdź, czy kontener Melodex działa i czy jesteś w tej samej sieci.' : (error && error.message) || 'Nieznany błąd.',
    retry));
}

export async function notFoundView(root) {
  root.append(emptyState('search', 'Nie ma takiej strony', 'Adres jest nieprawidłowy albo strona została przeniesiona.',
    h('a.btn', { href: '#/', text: 'Strona główna' })));
}
