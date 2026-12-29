"""Lista z wklejonego spisu: czytanie wierszy pisanych przez ludzi, propozycje, włącznik, ukryte utwory i zgłaszanie braków."""
from __future__ import annotations

import pytest
from melodex import db, paste, requests
from test_accounts import admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, ola  # noqa: F401 — fixtures


@pytest.mark.parametrize("line,text", [
    ("3. Ed Sheeran – Perfect 4:23", "Ed Sheeran – Perfect"), ("12) ABBA - Waterloo (2:45)", "ABBA - Waterloo"), ("• Boys – Wolność", "Boys – Wolność"), ("- Weekend", "Weekend"),
    ("1.Sanah - Szampan", "Sanah - Szampan"), ("[00:12] Peja – Głucha noc", "Peja – Głucha noc"), ("00:03:15 Akcent - Przez twe oczy zielone", "Akcent - Przez twe oczy zielone"),
    ("1\tABBA\tWaterloo\t2:45", "1 - ABBA - Waterloo"), ("99 Luftballons", "99 Luftballons"), ("50 Cent - In da Club", "50 Cent - In da Club"), ("7 rings", "7 rings"),
    ("2 plus 1 - Windą do nieba", "2 plus 1 - Windą do nieba"), ("   ", ""), ("22:22 Zespół - 11:11", "Zespół"),
])
def test_clean_line(line, text):
    assert paste.clean_line(line) == text


@pytest.fixture()
def shop(tmp_path):
    path = tmp_path / "x.db"
    db.init(path)
    songs = [("Ed Sheeran", "Perfect"), ("ABBA", "Dancing Queen"), ("ABBA", "Waterloo"), ("Dawid Podsiadło", "Małomiasteczkowy"), ("Dawid Podsiadło", "Nie ma fal"),
             ("Kult", "Arahja"), ("Zespół A", "Sto lat"), ("Zespół B", "Sto lat"), ("Akcent", "Przez twe oczy zielone (Radio Edit)"), ("Nena", "99 Luftballons"),
             ("Budka Suflera", "Takie tango"), ("2 plus 1", "Windą do nieba"), ("Boys", "Wolność")] + [(f"Wykonawca {i}", f"Piosenka numer {i}") for i in range(300)]
    with db.closing(db.connect(path)) as conn:
        with db.transaction(conn):
            for n, (artist, title) in enumerate(songs, 1):
                conn.execute("INSERT INTO tracks(id, path, title, artist, sort_title, sort_artist, size, mtime, duration, format, added_at) VALUES(?, ?, ?, ?, ?, ?, 1, 1, 200, 'mp3', '2026')",
                             (n, f"/m/{n}.mp3", title, artist, title, artist))
        yield conn


@pytest.mark.parametrize("line,choice,offered", [
    ("1. Ed Sheeran - Perfect", 1, [1]), ("Perfect – Ed Sheeran", 1, [1]), ("Pierwszy taniec: Perfect - Ed Sheeran", 1, [1]), ("perfect", 1, [1]), ("„Waterloo”", 3, [3]),
    ("Dancing Queen ABBA", 2, [2]), ("abba dancing quen", 2, [2]), ("Dawid Podsiadlo Malomiasteczkowy", 4, [4]), ("Akcent - Przez twe oczy zielone", 9, [9]),
    ("Sto lat", None, [7, 8]), ("Zespół B - Sto lat", 8, [8]), ("99 Luftballons", 10, [10]), ("1\tABBA\tWaterloo\t2:45", 3, [3]),
    ("Dawid Podsiadło - Trofea", None, []), ("Nieznany - Zupełnie obca piosenka", None, []), ("Kult - Baranek", None, []), ("2 plus 1 - Windą do nieba", 12, [12]), ("Budka Suflera - Takie tnago", None, [11]),
])
def test_reading(shop, line, choice, offered):
    [got] = paste.read(shop, [line], lambda r: r["id"])
    assert (got["choice"], got["tracks"]) == (choice, offered), got


def test_headings_and_empty_lines(shop):
    got = paste.read(shop, ["Do tańca:", "", "???", "ABBA - Waterloo", " – "], lambda r: r["id"])
    assert [x["text"] for x in got] == ["ABBA - Waterloo"]


def test_missing_line_is_split_for_the_request(shop):
    [got] = paste.read(shop, ["4. Kult – Baranek 3:10"], lambda r: r["id"])
    assert (got["artist"], got["title"]) == ("Kult", "Baranek")


def test_endpoint(admin, ola, ids):
    r = ola.post("/api/lists/paste", json={"lines": ["1. Basshunter – Boten Anna", "czegoś takiego tu nie ma"]})
    first, second = r.json()["items"]
    assert first["choice"] == first["tracks"][0]["id"] and set(first["tracks"][0]) == {"id", "title", "artist", "duration"} and second["tracks"] == [] and r.headers["cache-control"] == "no-store"
    for bad in ([], ["x"] * 301, None, [1]):
        assert ola.post("/api/lists/paste", json={"lines": bad}).status_code == 422
    assert ola.post("/api/lists/paste", json={"lines": ["(-–;" * 4000] * 5}).status_code == 200
    assert other(admin).post("/api/lists/paste", json={"lines": ["x"]}).status_code == 401


def test_switch(admin, ola):
    assert "paste" in me(ola)["features"] and "paste" not in me(other(admin))["features"] and "gapless" in me(other(admin))["features"]
    assert admin.put("/api/settings/processing", json={"features": {"paste": False, "gapless": False}}).status_code == 200
    assert not {"paste", "gapless"} & set(me(ola)["features"]) and ola.post("/api/lists/paste", json={"lines": ["x"]}).status_code == 404
    assert {"paste", "gapless"} <= set(me(admin)["features"]) and admin.post("/api/lists/paste", json={"lines": ["x"]}).status_code == 200


def test_requests_in_one_go(admin, ola, monkeypatch):
    send = lambda items: ola.post("/api/requests/batch", json={"items": items})  # noqa: E731
    r = send([{"title": f"Brak {i}", "artist": "Kult"} for i in range(12)] + [{"title": "brak 3", "artist": "KULT"}])
    assert r.json() == {"sent": 13, "known": 0, "left": 0} and len(ola.get("/api/me/requests").json()["items"]) == 12       # to samo dwa razy to jedno zgłoszenie
    assert send([{"title": " "}]).status_code == 422 == send([]).status_code == send([{"title": "x"}] * 51).status_code
    monkeypatch.setattr(requests, "MAX_VOTES", 14)
    assert send([{"title": f"Nowy {i}"} for i in range(4)]).json() == {"sent": 2, "known": 0, "left": 2}
    assert send([{"title": "Jeszcze"}]).status_code == 422
    assert admin.put("/api/settings/accounts", json={"requests": False}).status_code < 300 and send([{"title": "x"}]).status_code == 403
