// Układ strony głównej i ogłoszenie (docs/API.md, /api/home).
import { api } from './api.js';

export const HOME_DEFAULT = { sections: ['featured', 'new', 'recent', 'foryou', 'label', 'collection', 'genre', 'decade'], picked: null, notice: null };
/** [nazwa, opis dla administratora, opis dla klienta układającego własną stronę] */
export const HOME_SECTIONS = {
  featured: ['Polecane', 'Kafle „Nowości”, „Najczęściej pobierane” i „Hi-Fi”', 'Szybkie przejście do nowości, najczęściej pobieranych i Hi-Fi'],
  picked: ['Wybrane przez sklep', 'Półka z utworami z Twojej listy', 'Utwory wybrane przez sklep'],
  packs: ['Paczki', 'Półka z paczkami; dopóki żadna nie jest widoczna, sekcji nie ma', 'Gotowe zestawy utworów ułożone przez sklep'],
  new: ['Nowości', 'Półka z ostatnio dodanymi utworami', 'Ostatnio dodane utwory'],
  popular: ['Popularne', 'Półka z najczęściej pobieranymi utworami', 'Najczęściej pobierane utwory'],
  recent: ['Ostatnio oglądane', 'Każdy widzi swoje; gdy nic nie oglądał, sekcji nie ma', 'Strony utworów otwierane na tym urządzeniu'],
  foryou: ['Dla Ciebie', 'Tylko dla zalogowanych, gdy Melodex wie już, co lubią', 'Dobrane do tego, czego słuchasz i co lubisz'],
  mygenres: ['Twoje gatunki', 'Nowości z gatunków, które zalogowany wybrał w personalizacji', 'Nowości z gatunków wybranych wyżej'],
  followed: ['Nowe u obserwowanych', 'Tylko dla zalogowanych, którzy kogoś obserwują', 'Nowe utwory wykonawców, których obserwujesz'],
  label: ['Etykiety', 'Kafle etykiet nadanych w Ustawieniach; dopóki żadnej nie ma, sekcji nie ma', 'Kafle utworów dobranych przez sklep, np. na okazje'],
  collection: ['Kolekcje', 'Kafle kolekcji z folderów i rodzajów nagrań', 'Kafle kolekcji utworów'],
  genre: ['Gatunki', 'Kafle gatunków', 'Kafle wszystkich gatunków'],
  decade: ['Dekady', 'Kafle dekad', 'Kafle z latami nagrań'],
};

let pending = null, turn = 0;
/** Pasek ogłoszenia i strona główna pytają w tej samej chwili, więc dostają jedną odpowiedź. `fresh`: po zapisie albo zmianie konta trwające zapytanie jest już nieaktualne. */
export function loadHome(fresh = false) {
  if (pending && !fresh) return pending;
  const my = ++turn;
  const mine = api.home().then((s) => {
    if (my === turn) document.dispatchEvent(new CustomEvent('melodex:home', { detail: s }));
    return s;
  }).finally(() => { if (pending === mine) pending = null; });
  pending = mine;
  return mine;
}
