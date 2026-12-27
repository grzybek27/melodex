// Personalizacja (docs/KONTA.md): to, co strona stosuje od razu po otwarciu, czyli wielkość kafli i strona startowa.
import { session } from './session.js';

export const TILES = { small: 'Małe', normal: 'Zwykłe', large: 'Duże' };
/** [nazwa, adres] */
export const STARTS = {
  home: ['Strona główna sklepu', null], foryou: ['Dla Ciebie', '#/me/dla-ciebie'], favorites: ['Ulubione', '#/me/ulubione'], lists: ['Moje listy', '#/me/listy'],
  new: ['Nowości', '#/c/new'], genres: ['Gatunki', '#/genres'], artists: ['Wykonawcy', '#/artists'],
};
/** Adres wybranej strony startowej albo null, gdy nic nie wybrano. */
export const startHref = () => (session.user && STARTS[session.prefs.start]?.[1]) || null;

export function initPrefs() {
  const apply = () => {
    const size = session.prefs.tiles;
    if (size && size !== 'normal') document.documentElement.dataset.tiles = size; else delete document.documentElement.dataset.tiles;
  };
  session.addEventListener('change', apply);
  apply();
  // Tylko goły adres sklepu: odświeżenie i link do konkretnej strony, także „#/”, zostają tam, gdzie były.
  const start = !location.hash && startHref();
  if (start) history.replaceState(history.state, '', start);
}
