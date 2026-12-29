// Sekcje strony utworu w domyślnej kolejności (docs/API.md, /api/settings/track-page): [nazwa, opis dla administratora].
export const TRACK_SECTIONS = {
  listen: ['Odsłuch', 'Wykres dźwięku, przewijanie, głośność, tempo i wybór dema. Utwór można włączyć też na górze strony'],
  demo_versions: ['Inne wersje dema', 'Demo w innej tonacji, sam podkład albo sam wokal'],
  clean: ['Bez niepożądanych treści', 'Odtwarzanie i pobieranie z wyciszonymi słowami'],
  pitch: ['Zmień tonację', 'Tylko z pełnym dostępem. Tu poprawiasz też rozpoznaną tonację'],
  arrange: ['Własny układ', 'Tylko z pełnym dostępem. Wycinanie i powtarzanie części utworu'],
  stems: ['Wokal i podkład', 'Tylko z pełnym dostępem'],
  lyrics: ['Tekst piosenki', 'Widzi tylko administrator. Tu rozpoznajesz i poprawiasz tekst'],
  content: ['Oznaczenie treści', 'Widzi tylko administrator. Tu poprawiasz pomyłki automatu'],
  versions: ['Inne wersje utworu', 'Ten sam tytuł w innych nagraniach i wykonaniach'],
  artist: ['Więcej od wykonawcy', 'Półka z utworami tego samego wykonawcy'],
  matching: ['Co pasuje do tego utworu', 'Podpowiedzi, co zagrać następne: zgodna tonacja i podobne tempo'],
  similar: ['Podobne utwory', 'Utwory o podobnym brzmieniu albo z tego samego gatunku'],
  collection: ['Z kolekcji', 'Półka z kolekcji, do której należy utwór'],
  comments: ['Komentarze', 'Gdy komentarze są włączone'],
};

/** Widoczne sekcje, po kolei, z pola `sections` utworu. Starszy serwer go nie podaje: wtedy wszystkie. */
export const shownSections = (ids) => (ids || Object.keys(TRACK_SECTIONS)).filter((id) => TRACK_SECTIONS[id]);
