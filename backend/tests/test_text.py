import pytest

from melodex.text import (clean, clean_tag, fold, fts_query, main_artist, resolve_artist_title, song_key,
                          split_artist_title)


@pytest.mark.parametrize("stem, artist, title", [
    ("Basshunter - Boten Anna (Official Video)", "Basshunter", "Boten Anna"),
    ("Peja ft. Paluch, Słoń - Życie Nie Rozpieszcza (BraKe Blend)", "Peja ft. Paluch, Słoń",
     "Życie Nie Rozpieszcza (BraKe Blend)"),
    ("Grubson - Na Szczycie www.FreeNutka.pl", "Grubson", "Na Szczycie"),
    ("Pitbull Feat. T-Pain - Hey Baby (Drop It To The Floor) (Director Cut) HD", "Pitbull Feat. T-Pain",
     "Hey Baby (Drop It To The Floor) (Director Cut)"),
    ("Alice Deejay - Better Off Alone ( Extended version )", "Alice Deejay", "Better Off Alone ( Extended version )"),
    ("Fisher - Losing It (Dimitri Vegas & Like Mike Remix)", "Fisher", "Losing It (Dimitri Vegas & Like Mike Remix)"),
    ("Tony Igy - Perfect World(Esix Chillout Remix) [Video Edit]", "Tony Igy", "Perfect World(Esix Chillout Remix)"),
    ("DJ Blyatman & длб - Kamaz (Official Music Video)", "DJ Blyatman & длб", "Kamaz"),
    ("Michel Teló - Ai Se Eu Te Pego -  Video Oficial (Assim você me mata)", "Michel Teló", "Ai Se Eu Te Pego"),
    # Przypadki z prawdziwej biblioteki testowej:
    ("Armin van Buuren - Blah Blah Blah (Official Lyric", "Armin van Buuren", "Blah Blah Blah"),
    ("ReTo - Papierosy_rmx (prod. SecretRank) Official Video", "ReTo", "Papierosy rmx (prod. SecretRank)"),
    ("Kit Hype - In My Head (Hardstyle)   HQ Videoclip", "Kit Hype", "In My Head (Hardstyle)"),
    ("Vengaboys - Boom Boom Boom Boom!! (Prezioso x Alyon & Mylian Hardstyle Bootleg)   HQ Videoclip",
     "Vengaboys", "Boom Boom Boom Boom!! (Prezioso x Alyon & Mylian Hardstyle Bootleg)"),
    ("Daj To Głośniej - Mama ostrzegała ┇Oficjalny Teledysk┇2019 128 kbps", "Daj To Głośniej", "Mama ostrzegała"),
    ("Pitbull - Timber ft. Ke$ha (Official Video) 128 kbps", "Pitbull", "Timber ft. Ke$ha"),
    ("Nightcore  - Sweet Dreams (Remix) ✕", "Nightcore", "Sweet Dreams (Remix)"),
    ("Tadek-Żołnierze Wyklęci(Klip)", None, "Tadek-Żołnierze Wyklęci"),  # myślnik bez spacji: niejednoznaczny
    ("Binary Finary- 1999 (Best version released)", "Binary Finary", "1999 (Best version released)"),
    ("y2mate.com - FAST & FURIOUS 6 - We own it, 2 Chainz & Wiz Khalifa", "FAST & FURIOUS 6",
     "We own it, 2 Chainz & Wiz Khalifa"),
    ("01 - Utwór", None, "Utwór"),  # numer ścieżki to nie wykonawca
    ("Radiostar - There Is A Star (Radiostar Videomix)", "Radiostar", "There Is A Star (Radiostar Videomix)"),
    ("Magic Box - Carillon (VAYTO REMIX) 2021", "Magic Box", "Carillon (VAYTO REMIX) 2021"),
    ("Artist - Feel The Music", "Artist", "Feel The Music"),
    ("079. Lost Frequencies - Don't Leave Me Now", "Lost Frequencies", "Don't Leave Me Now"),
    ("03 - Topmodelz - L'Esperanza", "Topmodelz", "L'Esperanza"),
    ("12) Artist - Title", "Artist", "Title"),
    ("Nightcore - Seven Nation Army - (Lyrics) [Female Version]", "Nightcore", "Seven Nation Army [Female Version]"),
    ("2 Unlimited - No Limit", "2 Unlimited", "No Limit"),
    ("50 Cent - In Da Club", "50 Cent", "In Da Club"),
    ("Artist - Song (Official Music Video)", "Artist", "Song"),
    ("Artist - Song Official Music Video", "Artist", "Song"),
    ("Cleo Alfabet Świateł", None, "Cleo Alfabet Świateł"),
    ("Mamy Moc  Cypis", None, "Mamy Moc Cypis"),
    ("artist_name - song_title [HQ]", "artist name", "song title"),
    ("T-Pain - Buy U A Drank", "T-Pain", "Buy U A Drank"),  # myślnik bez spacji to nie separator
])
def test_split_artist_title(stem, artist, title):
    assert split_artist_title(stem) == (artist, title)


@pytest.mark.parametrize("stem, tag_artist, tag_title, expected", [
    # Błędne tagi z automatu — nazwa pliku wygrywa:
    ("Arab - Momenty (prod. Louis Villain)", "Miztura", "Arab", ("Arab", "Momenty (prod. Louis Villain)")),
    ("Kit Hype - In My Head (Hardstyle)   HQ Videoclip", "Juanito Broders", "Videoclip",
     ("Kit Hype", "In My Head (Hardstyle)")),
    ("K-391 _ Alan Walker - Ignite (feat. Julie Bergan _ Seungri)", "K",
     "391 & Alan Walker - Ignite (feat. Julie Bergan & Seungri)",
     ("K-391 Alan Walker", "Ignite (feat. Julie Bergan Seungri)")),
    ("Daj To Głośniej - Mama ostrzegała ┇Oficjalny Teledysk┇2019 128 kbps", "DAJ TO GŁOŚNIEJ",
     "Daj To Głośniej - Mama ostrzegała ┇Oficjalny Teledysk┇2019", ("Daj To Głośniej", "Mama ostrzegała")),
    # Tagi zgodne z nazwą — tagi wygrywają (lepsza pisownia):
    ("Dr.Alban - Feel The Rythm", "Dr Alban", "Feel the rythm", ("Dr Alban", "Feel the rythm")),
    ("Blink 182 - 05 - What's My Age Again", "Blink-182", "What's My Age Again?", ("Blink-182", "What's My Age Again?")),
    # Porządna biblioteka: nazwa bez wykonawcy, tagi poprawne:
    ("01 Bohemian Rhapsody", "Queen", "Bohemian Rhapsody", ("Queen", "Bohemian Rhapsody")),
    ("03 - Bohemian Rhapsody", "Queen", "Bohemian Rhapsody", ("Queen", "Bohemian Rhapsody")),
    # Plik nazwany samym tytułem z myślnikiem, tagi poprawne:
    ("Song - Club Remix", "Real Artist", "Song - Club Remix", ("Real Artist", "Song - Club Remix")),
    # Tylko tytuł w tagu, zawiera wykonawcę:
    ("track01", None, "Kit Hype - In My Head", ("Kit Hype", "In My Head")),
    # Śmieciowy wykonawca w tagu:
    ("KZXV - Prison Song (LOFI Remix)", "[unknown]", "Prison Song", ("KZXV", "Prison Song (LOFI Remix)")),
    # Kanał YouTube/wytwórnia w tagu artist — nazwa pliku wygrywa:
    ("Donatan Cleo - My Słowianie (Official Video)", "UrbanRecTv", "Donatan Cleo - My Słowianie (Official Video)",
     ("Donatan Cleo", "My Słowianie")),
    ("Don&RL9 - KŁY ft. Cleo", "CleoVEVO", "Don&RL9 - KŁY ft. Cleo", ("Don&RL9", "KŁY ft. Cleo")),
    ("Mali ludzie", "SBM Label", "Mali ludzie", (None, "Mali ludzie")),
    ("Za Krokiem Krok", "CleoVEVO", "Za Krokiem Krok", ("Cleo", "Za Krokiem Krok")),  # VEVO -> fallback
    ("Breaking Me", "Topic", "Breaking Me", ("Topic", "Breaking Me")),  # „Topic” to prawdziwy artysta
    # Numer ścieżki w tagu tytułu:
    ("Exploration of Space", "Cosmic Gate", "03 - Exploration of Space", ("Cosmic Gate", "Exploration of Space")),
    ("1999", "Prince", "1999", ("Prince", "1999")),
    ("7 Rings", "Ariana Grande", "7 Rings", ("Ariana Grande", "7 Rings")),
    # Brak wszystkiego:
    ("Cleo Alfabet Świateł", None, None, (None, "Cleo Alfabet Świateł")),
])
def test_resolve_artist_title(stem, tag_artist, tag_title, expected):
    assert resolve_artist_title(stem, tag_artist, tag_title) == expected


def test_fold_polish():
    assert fold("Życie Nie Rozpieszcza – Słoń ĄĆĘŁŃÓŚŹŻ") == "zycie nie rozpieszcza – slon acelnoszz"
    assert fold(None) == ""


def test_fts_query_is_safe():
    assert fts_query('Słoń OR "x" NEAR(*)') == '"slon"* "or"* "x"* "near"*'
    assert fts_query("  -- !!") is None


def test_clean_keeps_meaningful_brackets():
    assert clean("Song (Radio Edit)") == "Song (Radio Edit)"
    assert clean("Song (Lyrics)") == "Song"


@pytest.mark.parametrize("artist, main", [
    ("2Pac ft. Ice Cube", "2Pac"),
    ("Alex C feat. Yass", "Alex C"),
    ("Don Diablo featuring Emeli Sandé", "Don Diablo"),
    ("Artist (feat. Someone)", "Artist"),
    ("Simon & Garfunkel", "Simon & Garfunkel"),
    ("ATB x Topic x A7S", "ATB x Topic x A7S"),
    ("Peja, Słoń", "Peja, Słoń"),
    ("Daft Punk", "Daft Punk"),
    ("Left Boy", "Left Boy"),
    ("ft. Ktoś", "ft. Ktoś"),
])
def test_main_artist(artist, main):
    assert main_artist(artist) == main


def test_clean_tag():
    assert clean_tag("www.Cmp3.eu") is None
    assert clean_tag("Greatest Hits") == "Greatest Hits"
    assert clean_tag(None) is None


@pytest.mark.parametrize("a, b", [
    ("Moonlight Shadow", "Moonlight Shadow (Hands Up Mix)"),
    ("Moonlight Shadow", "Moonlight Shadow - Extended Version"),
    ("Seven Nation Army", "Seven Nation Army [Female Version]"),
    ("Timber", "Timber ft. Ke$ha"),
    ("Losing It", "Losing It (Dimitri Vegas & Like Mike Remix)"),
    ("Życie Nie Rozpieszcza", "Zycie nie rozpieszcza (BraKe Blend)"),
    ("Sweet Dreams", "Sweet Dreams (Remix)"),
])
def test_song_key_matches_versions(a, b):
    assert song_key(a) is not None and song_key(a) == song_key(b)


def test_song_key_separates_and_ignores_short():
    assert song_key("Moonlight Shadow") != song_key("Moonlight Sonata")
    assert song_key("Intro") is None and song_key("Go (Remix)") is None  # za krótkie — łączyłyby przypadkowe utwory


@pytest.mark.parametrize("n, text", [(1, "+1 półton"), (2, "+2 półtony"), (4, "+4 półtony"), (5, "+5 półtonów"),
                                     (-1, "−1 półton"), (-3, "−3 półtony"), (12, "+12 półtonów")])
def test_pitch_label(n, text):
    from melodex.pitch import label
    assert label(n) == text
