// Sekcje strony utworu w domyślnej kolejności (docs/API.md, /api/settings/track-page): [nazwa, opis dla administratora].
export const TRACK_SECTIONS = {
  listen: ['Odsłuch', 'Wykres dźwięku, przewijanie, wybór dema i ćwiczenie'],
  demo_versions: ['Inne wersje dema', 'Demo w innej tonacji, sam podkład albo sam wokal'],
  clean: ['Bez wybranych treści', 'Odtwarzanie z wyciszonymi słowami'],
  pitch: ['Zmień tonację', 'Tylko z pełnym dostępem'],
  stems: ['Wokal i podkład', 'Tylko z pełnym dostępem'],
  lyrics: ['Tekst piosenki', 'Widzi tylko administrator'],
  content: ['Oznaczenie treści', 'Widzi tylko administrator'],
  versions: ['Inne wersje utworu', 'Ten sam tytuł w innych nagraniach i wykonaniach'],
  artist: ['Więcej od wykonawcy', 'Półka z utworami tego samego wykonawcy'],
  similar: ['Podobne utwory', 'Utwory o podobnym brzmieniu albo z tego samego gatunku'],
  collection: ['Z kolekcji', 'Półka z kolekcji, do której należy utwór'],
  comments: ['Komentarze', 'Gdy komentarze są włączone'],
};

/** Każda znana sekcja dokładnie raz, także gdy serwer jest starszy albo nowszy od strony. */
export const trackOrder = (saved = []) => [...new Set([...saved.filter((id) => TRACK_SECTIONS[id]), ...Object.keys(TRACK_SECTIONS)])];
