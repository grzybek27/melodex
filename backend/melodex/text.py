"""Normalizacja tekstu: wyszukiwanie bez polskich znaków i czyszczenie nazw plików."""
from __future__ import annotations

import re
import unicodedata

# Znaki bez rozkładu kanonicznego w Unicode (NFKD ich nie „rozbierze”).
_SPECIAL_FOLD = {
    "ł": "l", "Ł": "l", "ø": "o", "Ø": "o", "đ": "d", "Đ": "d",
    "ß": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ı": "i",
}
_LATIN_MARKS = re.compile("[\u0300-\u036f]+")


def fold(text: str | None) -> str:
    """'Życie Nie Rozpieszcza – Słoń' -> 'zycie nie rozpieszcza – slon'."""
    if not text:
        return ""
    if text.isascii():
        return text.lower()
    # replace() i regex zamiast pętli po znakach: fragmenty wyszukiwarki składają tak dziesiątki całych tekstów piosenek naraz.
    for char, plain in _SPECIAL_FOLD.items():
        if char in text:
            text = text.replace(char, plain)
    text = _LATIN_MARKS.sub("", unicodedata.normalize("NFKD", text))
    if not text.isascii():
        text = "".join(c for c in text if not unicodedata.combining(c))
    return text.casefold()


_TRANSLIT = str.maketrans({
    "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ß": "ss", "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE", "ı": "i", "−": "-", "–": "-", "—": "-", "’": "'", "‘": "'", "“": "'", "”": "'",
})


def ascii_translit(text: str) -> str:
    """Nazwa pliku dla starych klientów: 'Słoń (−2 półtony)' -> 'Slon (-2 poltony)' (wielkość liter zachowana)."""
    text = unicodedata.normalize("NFKD", text.translate(_TRANSLIT))
    return "".join(c for c in text if not unicodedata.combining(c))


# --- czyszczenie tytułów zrzucanych z YouTube --------------------------------

_JUNK_WORDS = (
    r"official|oficjalny|oficial|video|wideo|audio|lyrics?|lyric video|tekst|napisy|"
    r"hd|hq|4k|1080p|720p|full hd|clip|klip|teledysk|visuali[sz]er|music video|videoclip|"
    r"premiere|premiera|explicit|free download|download"
)
_BR_OPEN, _BR_CLOSE = r"[\(\[\{]", r"[\)\]\}]"
# Nawias (), [] lub {} zawierający którekolwiek „śmieciowe” słowo, np. "(Official Video)",
# "[HD]", "(Director Cut) HD". Nawiasy z "Remix", "Extended" itd. zostają.
_JUNK_BRACKET = re.compile(
    r"\s*" + _BR_OPEN + r"[^\)\]\}]*\b(?:" + _JUNK_WORDS + r")\b[^\)\]\}]*" + _BR_CLOSE, re.IGNORECASE)
# Niedomknięty nawias na końcu (obcięta nazwa pliku): "Blah Blah Blah (Official Lyric".
_JUNK_UNCLOSED = re.compile(
    r"\s*" + _BR_OPEN + r"[^\)\]\}]*\b(?:" + _JUNK_WORDS + r")\b[^\)\]\}]*$", re.IGNORECASE)
# Śmieci bez nawiasu na końcu: "… Official Video", "…   HQ Videoclip", "| HQ Videoclip", "┇Oficjalny Teledysk┇2019".
_TAIL_WORDS = r"music\s+video(?:clip)?|official|oficjalny|oficial|lyrics?|video|videoclip|teledysk|klip|clip|audio|hq|hd|4k"  # samo „music” nie: „Feel The Music”
_TRAILING_JUNK = re.compile(
    r"(?:[\s|┇·•\-]+(?:" + _TAIL_WORDS + r")\b)+(?:[\s┇]*\d{4})?\s*$", re.IGNORECASE)
# Segment po separatorze zaczynający się od śmieci: "Ai Se Eu Te Pego - Video Oficial (Assim…)".
_JUNK_SEGMENT = re.compile(
    r"\s+[-–|┇]\s+(?:official|oficial|oficjalny|video|videoclip|teledysk|lyrics?|audio|hq|hd)\b.*$",
    re.IGNORECASE)
_KBPS = re.compile(r"\s*\b\d{2,3}\s?kbps\b", re.IGNORECASE)
_URL = re.compile(r"\s*\b(?:https?://)?(?:www\.)?[\w-]+\.(?:pl|com|net|org|eu|info|tv)\b\S*", re.IGNORECASE)
_SPACES = re.compile(r"\s{2,}")
_STRIP = " -–—|·.┇✕×•"
_SEPARATORS = (" - ", " – ", " — ", " -- ")
_ONE_SIDED = re.compile(r"(?<=\S)-\s+|\s+-(?=\S)")  # "Binary Finary- 1999", "Artist -Title"


def clean(text: str) -> str:
    text = text.replace("_", " ")
    text = _URL.sub("", text)
    text = _KBPS.sub("", text)
    prev = None
    while prev != text:  # kilka warstw śmieci pod rząd
        prev = text
        text = _JUNK_BRACKET.sub("", text)
        text = _JUNK_UNCLOSED.sub("", text)
        text = _JUNK_SEGMENT.sub("", text)
        text = _TRAILING_JUNK.sub("", text)
        text = _DANGLING_DASH.sub(" ", text)  # "Song - (Lyrics) [Female]" -> "Song - [Female]" -> "Song [Female]"
        text = text.strip(_STRIP)
    text = _SPACES.sub(" ", text)
    return text.strip(_STRIP)


_DANGLING_DASH = re.compile(r"\s+[-–—]\s+(?=[\(\[\{])")
# Numer ścieżki z przodu: "079. Artist - Title", "03 - Artist - Title", "12) Artist - Title".
_TRACK_PREFIX = re.compile(r"^\d{1,3}\s*(?:\.|\)|-)\s+")


def _plausible_artist(artist: str) -> bool:
    return bool(artist) and not artist.isdigit()  # "01 - Tytuł" to numer ścieżki, nie wykonawca


def split_artist_title(stem: str) -> tuple[str | None, str]:
    """'Basshunter - Boten Anna (Official Video)' -> ('Basshunter', 'Boten Anna')."""
    stem = _URL.sub("", stem).strip(_STRIP + " ")  # "y2mate.com - Artist - Title"
    m = _TRACK_PREFIX.match(stem)
    # Zdejmujemy numer tylko, gdy dalej jest jeszcze separator — "01 - Utwór" zostaje tytułem "Utwór" niżej.
    if m and any(sep in stem[m.end():] for sep in _SEPARATORS):
        stem = stem[m.end():]
    for sep in _SEPARATORS:
        if sep in stem:
            artist, title = stem.split(sep, 1)
            artist, title = clean(artist), clean(title)
            if _plausible_artist(artist) and title:
                return artist, title
            if title and artist.isdigit():
                return None, title
    m = _ONE_SIDED.search(stem)
    if m:
        artist, title = clean(stem[:m.start()]), clean(stem[m.end():])
        if _plausible_artist(artist) and title:
            return artist, title
    return None, clean(stem) or stem.strip()


_FEAT = re.compile(r"\s*[\(\[]?\s*\b(?:ft|feat|featuring)\b\.?\s+.*$", re.IGNORECASE)


def main_artist(artist: str) -> str:
    """'2Pac ft. Ice Cube' -> '2Pac'. NIE dzieli na '&', 'x', ',' — 'Simon & Garfunkel' to jeden zespół."""
    head = _FEAT.sub("", artist).strip(_STRIP + " ")
    return head or artist


# „Rdzeń” utworu do wyszukiwania innych wersji: bez nawiasów, dopisków wersji i featuringu.
_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]?")
_VERSION_SEGMENT = re.compile(r"\s+[-–|]\s+.*\b(?:remix|mix|edit|version|bootleg|rework|cover|live|remaster(?:ed)?)\b.*$",
                              re.IGNORECASE)
_FEAT_IN_TITLE = re.compile(r"\s+\b(?:ft|feat|featuring)\b\.?\s+.*$", re.IGNORECASE)
_VERSION_WORDS = re.compile(
    r"\b(?:remix|rmx|extended|original|radio|club|dub|mix|edit|version|bootleg|vip|rework|remaster(?:ed)?|"
    r"nightcore|bass boosted|sped up|slowed|reverb|cover|live|acoustic|instrumental|hardstyle|refresh)\b",
    re.IGNORECASE)


def song_key(title: str) -> str | None:
    """'Moonlight Shadow (Hands Up Mix)' i 'Moonlight Shadow - Extended' -> 'moonlightshadow'.

    None, gdy rdzeń jest za krótki (np. „Intro”, „Go”), bo łączyłby niepowiązane utwory.
    """
    t = _BRACKETS.sub(" ", title)
    t = _VERSION_SEGMENT.sub("", t)
    t = _FEAT_IN_TITLE.sub("", t)
    t = _VERSION_WORDS.sub(" ", t)
    key = _key(t)
    return key if len(key) >= 5 and key not in _GENERIC_TITLES else None


# Tytuły-szablony: ta sama nazwa nie oznacza tego samego utworu.
_GENERIC_TITLES = frozenset({
    "intro", "outro", "interlude", "skit", "untitled", "bonus", "bonustrack", "hiddentrack",
    "prologue", "epilogue", "reprise", "instrumental", "track", "utwor", "unknown",
})


# To samo nagranie (nie: inna wersja) mimo różnego zapisu. Dopisek „Original Mix” niczego nie zmienia, a gości porównujemy osobno.
_SAME_MIX = re.compile(r"\b(?:original\s+(?:mix|version)|album\s+version)\b", re.IGNORECASE)
_GUESTS = re.compile(r"[\(\[\{]\s*(?:ft|feat|featuring)\b\.?([^\)\]\}]*)[\)\]\}]?"
                     r"|\s\b(?:ft|feat|featuring)\b\.?\s+(.*?)(?=\s*[\(\[\{]|\s+[-–—|]\s|$)", re.IGNORECASE)
# Wersja opisana tylko w nazwie pliku: „(Live Video)” znika z tytułu razem ze „śmieciem” Video.
_OTHER_VERSION = re.compile(r"\b(remix|rmx|live|na żywo|acoustic|akustyczn|instrumental|karaoke|cover|nightcore|sped up|slowed|reverb|"
                            r"extended|radio edit|bootleg|remaster|demo)", re.IGNORECASE)


def same_mix(title: str) -> str:
    """Bez dopisku „Original Mix” albo „Album Version”, który nie oznacza innej wersji."""
    return _SAME_MIX.sub("", title)


def recording_key(artist: str, title: str, stem: str = "") -> tuple[str, str, str, str] | None:
    """(wykonawca, tytuł z wersją, wersje z nazwy pliku, goście). „Song (Remix)” ma inny klucz niż „Song”; por. song_key()."""
    guests = [a or b for part in (artist, title) for a, b in _GUESTS.findall(part)]
    who, name = _key(main_artist(artist)), _key(_SAME_MIX.sub("", _GUESTS.sub(" ", title)))
    if not who or not name:
        return None
    versions = {v.lower() for part in (title, *_BRACKETS.findall(stem)) for v in _OTHER_VERSION.findall(part)}
    return who, name, " ".join(sorted(versions)), " ".join(sorted({_key(g) for g in guests} - {""}))


def clean_tag(text: str | None) -> str | None:
    """Album/gatunek: usuń spam typu 'www.Cmp3.eu'; pusty wynik -> None."""
    if not text:
        return None
    return clean(text) or None


_NOT_ARTIST = frozenset({"unknown", "[unknown]", "<unknown>", "unknown artist", "nieznany", "various artists", "va"})


def _key(text: str | None) -> str:
    """Tylko litery i cyfry po fold — do porównań „czy to to samo”."""
    return "".join(c for c in fold(text) if c.isalnum())


def _overlap(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (a in b or b in a)


def _artist_in_title(t_artist: str, t_title_raw: str) -> bool:
    """Tag title = „Wykonawca - Tytuł” (wykonawca wpisany w tytuł) albo szczątkowy tag artist („K”)."""
    for sep in _SEPARATORS:
        if sep in t_title_raw:
            head = t_title_raw.split(sep, 1)[0]
            return len(_key(t_artist)) < 3 or _overlap(_key(head), _key(t_artist))
    return False


# Tag „artist” bywa nazwą kanału YouTube/wytwórni: „CleoVEVO”, „UrbanRecTv”, „SBM Label”.
_CHANNEL = re.compile(r"(?:vevo|tv|official|records?|recordings|label|channel)$", re.IGNORECASE)
_VEVO = re.compile(r"\s*vevo$", re.IGNORECASE)


def _is_channel(artist: str) -> bool:
    return bool(_CHANNEL.search(artist.replace(" ", "")))


def _strip_track_no(title: str) -> str:
    """'03 - Exploration of Space' -> 'Exploration of Space' (numer ścieżki w tagu tytułu)."""
    m = _TRACK_PREFIX.match(title)
    rest = title[m.end():].strip() if m else ""
    return rest if m and any(c.isalpha() for c in rest) else title


def resolve_artist_title(stem: str, tag_artist: str | None, tag_title: str | None) -> tuple[str | None, str]:
    artist, title = _resolve(stem, tag_artist, tag_title)
    return artist, _strip_track_no(title)


def _resolve(stem: str, tag_artist: str | None, tag_title: str | None) -> tuple[str | None, str]:
    """Wybiera wykonawcę i tytuł z tagów albo z nazwy pliku. Decyzja D15 w docs/DECYZJE.md.

    Zrzuty z YouTube mają często BŁĘDNE tagi (np. plik „Arab - Momenty” z tagami
    artist=„Miztura”, title=„Arab”), a biblioteki z płyt — poprawne tagi i nazwy „01 Tytuł”.
    Dlatego: gdy nazwa pliku ma wzór „Wykonawca - Tytuł”, tagom ufamy tylko, jeśli się z nią zgadzają.
    """
    t_artist = clean(tag_artist) if tag_artist else ""
    if t_artist.casefold() in _NOT_ARTIST:
        t_artist = ""
    channel_fallback = None
    if t_artist and _is_channel(t_artist):
        # Kanał to nie wykonawca: traktujemy tag jak brak. „CleoVEVO” -> „Cleo” tylko jako ostatnia deska ratunku.
        channel_fallback = _VEVO.sub("", t_artist) if _VEVO.search(t_artist) else None
        t_artist = ""
    t_title_raw = tag_title or ""
    t_title = clean(t_title_raw) if t_title_raw else ""
    f_artist, f_title = split_artist_title(stem)

    if t_artist and t_title:
        tags_suspicious = _artist_in_title(t_artist, t_title_raw)
        if f_artist is None:
            if tags_suspicious:
                a, t = split_artist_title(t_title_raw)
                return (a or t_artist), t
            return t_artist, t_title
        if tags_suspicious:
            return f_artist, f_title
        agrees = _overlap(_key(t_artist), _key(f_artist)) and _overlap(_key(t_title), _key(f_title))
        whole_stem_is_title = _key(t_title) == _key(clean(stem))  # plik nazwany samym tytułem
        if agrees or whole_stem_is_title:
            return t_artist, t_title
        return f_artist, f_title

    if f_artist:  # niepełne tagi, ale nazwa pliku ma wzór — nazwa wygrywa
        return f_artist, f_title
    if t_title:
        a, t = split_artist_title(t_title_raw)  # sam tytuł w tagu bywa „Wykonawca - Tytuł”
        if a:
            return a, t
        return (t_artist or channel_fallback), t_title
    return (t_artist or channel_fallback), f_title
