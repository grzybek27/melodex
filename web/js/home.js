// Układ strony głównej i ogłoszenie (docs/API.md, /api/home).
import { api } from './api.js';

export const HOME_DEFAULT = { sections: ['featured', 'new', 'recent', 'foryou', 'collection', 'genre', 'decade'], picked: null, notice: null };
/** [nazwa, opis dla administratora] */
export const HOME_SECTIONS = {
  featured: ['Polecane', 'Kafle „Nowości”, „Najczęściej pobierane” i „Hi-Fi”'],
  picked: ['Wybrane przez sklep', 'Półka z utworami z Twojej listy'],
  new: ['Nowości', 'Półka z ostatnio dodanymi utworami'],
  popular: ['Popularne', 'Półka z najczęściej pobieranymi utworami'],
  recent: ['Ostatnio oglądane', 'Każdy widzi swoje; gdy nic nie oglądał, sekcji nie ma'],
  foryou: ['Dla Ciebie', 'Tylko dla zalogowanych, gdy Melodex wie już, co lubią'],
  collection: ['Kolekcje', 'Kafle kolekcji z folderów i rodzajów nagrań'],
  genre: ['Gatunki', 'Kafle gatunków'],
  decade: ['Dekady', 'Kafle dekad'],
};

let pending = null;
/** Pasek ogłoszenia i strona główna pytają w tej samej chwili, więc dostają jedną odpowiedź. */
export function loadHome() {
  pending ??= api.home().then((s) => { document.dispatchEvent(new CustomEvent('melodex:home', { detail: s })); return s; }).finally(() => { pending = null; });
  return pending;
}
