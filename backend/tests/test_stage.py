"""Lista na występ: notatki i tonacje pozycji, komplet danych na scenę, teksty tylko za zgodą administratora, migracja."""
from __future__ import annotations

import sqlite3

import pytest

from melodex import db, keys, lyrics
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ITEM, add, new_list, ola  # noqa: F401 — fixtures
from test_share import EWA, invite, item_ids, share

TEXT = "Pierwsza linijka tajna\nDruga linijka tajna"


@pytest.fixture(autouse=True)
def no_analysis(client, monkeypatch):
    """Bez ffmpeg i sieci neuronowej: zapisujemy tylko, o co proszono."""
    client.asked = []
    monkeypatch.setattr(client.app.state.keys, "request", lambda t: (client.asked.append(t["id"]), "processing")[1])


@pytest.fixture()
def ids(client):
    """Bez dowiązania poza bibliotekę: jego tonacji serwer celowo nie rozpoznaje."""
    return [t["id"] for t in tracks(client, limit=50)["items"] if "zly" not in t["title"].lower()]


def stage(c, lst, **params):
    r = c.get(f"/api/lists/{lst['id']}/stage", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.json()


def put(c, lst, item, **body):
    return c.patch(f"/api/lists/{lst['id']}/items/{item}", json=body)


def saved(c, lst):
    return [(i["track"] and i["track"]["id"], i["note"], i["semitones"]) for i in c.get(f"/api/lists/{lst['id']}").json()["items"]]


def switch(admin, **features):
    assert admin.put("/api/settings/processing", json={"features": features}).status_code == 200


def test_note_and_key(admin, ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:3])
    a, b, c = item_ids(ola, lst)
    assert put(ola, lst, a, note="  wejście po\n 4 taktach ", semitones=-2).json() == {"item_id": a, "note": "wejście po 4 taktach", "semitones": -2}
    assert put(ola, lst, a, semitones=0).json() == {"item_id": a, "note": "wejście po 4 taktach", "semitones": 0}   # reszta zostaje
    assert put(ola, lst, b, note="x" * 200).status_code == 200
    for bad in ({"note": "x" * 201}, {"note": "a\u202eb"}, {"note": 5}, {"semitones": 13}, {"semitones": 1.5}, {"semitones": "2"}, {"semitones": True}):
        assert put(ola, lst, b, **bad).status_code == 422, bad
    assert put(ola, lst, b, note=" ").json()["note"] is None and put(ola, lst, a, semitones=None).json()["semitones"] is None
    put(ola, lst, a, semitones=3)
    assert saved(ola, lst) == [(ids[0], "wejście po 4 taktach", 3), (ids[1], None, None), (ids[2], None, None)]
    # Przestawienie listy nie rusza notatek.
    ola.put(f"/api/lists/{lst['id']}/order", json={"item_ids": [c, a, b]})
    assert saved(ola, lst)[1] == (ids[0], "wejście po 4 taktach", 3)
    second = new_list(ola, "Druga")
    assert put(ola, second, a, note="x").status_code == 404 and put(ola, lst, 9999, note="x").status_code == 404
    assert saved(ola, lst)[1][1] == "wejście po 4 taktach"


def test_stage_keys(admin, ola, ids):
    lst = new_list(ola, "Koncert")
    add(ola, lst, ids)
    admin.put(f"/api/tracks/{ids[0]}/key", json={"key": {"tonic": 9, "mode": "minor"}})
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        for track_id, version, confidence in ((ids[1], keys.ANALYSIS_VERSION, 0.3), (ids[2], keys.ANALYSIS_VERSION - 1, 0.9)):
            conn.execute("INSERT INTO track_keys(track_id, mtime, version, source, tonic, mode, confidence) "
                         "SELECT id, mtime, ?, 'auto', 0, 'major', ? FROM tracks WHERE id = ?", (version, confidence, track_id))
    ola.put(f"/api/me/keys/{ids[0]}", json={"semitones": 2})
    admin.put(f"/api/me/keys/{ids[1]}", json={"semitones": 5})  # cudza „Moja tonacja” się nie liczy
    got = stage(ola, lst)
    assert (got["id"], got["name"], got["text"]) == (lst["id"], "Koncert", False)
    first, second, third = got["items"]
    assert set(first) == {"item_id", "track_id", "title", "artist", "duration", "note", "semitones", "my_semitones", "key", "key_sure", "key_status", "bpm"}
    assert (first["key"]["name"], first["key_sure"], first["my_semitones"], first["semitones"]) == ("a-moll (Am)", True, 2, None)
    assert (second["key"]["tonic"], second["key_sure"], second["my_semitones"]) == (0, False, 0)
    assert (third["key"], third["key_status"]) == (None, "processing") and admin.asked == [ids[2]]  # wynik starszego modelu liczymy od nowa
    switch(admin, pitch=False)  # bez rozpoznawania tonacji nic nie zlecamy, a znane zostają
    assert [x["key_status"] for x in stage(ola, lst)["items"]] == ["ready", "ready", "error"] and len(admin.asked) == 1


def test_text_needs_switch_and_full_access(admin, ola, ids):
    full, listener = make_user(admin, EWA, can_download=True), ola
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        lyrics.save(conn, ids[0], TEXT, source="manual")
        lyrics.save(conn, ids[1], "a\nb\nc", source="manual", lines=[{"start": 0, "end": 1, "text": "a"}, {"start": 1.5, "end": 3, "text": "b"}, {"start": 9, "end": 10, "text": "c"}])
        assert conn.execute("SELECT COUNT(*) FROM lyrics WHERE track_id IN (?, ?)", ids[:2]).fetchone()[0] == 2
    shows = {}
    for c in (admin, full, listener):
        lst = new_list(c)
        add(c, lst, ids[:3])
        shows[c] = lst
    has = lambda c: (stage(c, shows[c])["text"], "tajna" in c.get(f"/api/lists/{shows[c]['id']}/stage").text)  # noqa: E731
    feature = lambda c: {"stage", "stage_text"} & set(me(c)["features"])  # noqa: E731
    assert [has(c) for c in (admin, full, listener)] == [(True, True), (False, False), (False, False)]   # domyślnie tylko administrator
    assert [i["text"] for i in stage(admin, shows[admin])["items"]] == [TEXT, "a\nb\n\nc", None]
    switch(admin, karaoke=True)  # zgoda na karaoke nie włącza po cichu tekstów na występie
    assert has(full) == (False, False) and feature(full) == {"stage"}
    switch(admin, karaoke=False, stage_text=True)
    assert has(full) == (True, True) and feature(full) == {"stage", "stage_text"}
    assert has(listener) == (False, False) and feature(listener) == {"stage"}
    assert "text" not in stage(full, shows[full], text=False)["items"][0]
    token = share(full, shows[full], "public")["share_token"]
    for c in (other(admin), listener, full):
        assert "tajna" not in c.get(f"/api/shared/{token}").text
    switch(admin, stage=False)
    assert full.get(f"/api/lists/{shows[full]['id']}/stage").status_code == 403 and feature(full) == {"stage_text"}
    assert has(admin) == (True, True) and feature(admin) == {"stage", "stage_text"}
    assert not {"stage", "stage_text"} & set(me(other(admin))["features"])


def test_who_sees_and_edits(admin, ola, ids):
    """Notatki są dla właściciela i współtwórców. Link publiczny ich nie pokazuje, a obcy nie wie nawet, że lista istnieje."""
    ewa, guest = make_user(admin, EWA), other(admin)
    lst = new_list(ola)
    add(ola, lst, ids[:2])
    item = item_ids(ola, lst)[0]
    put(ola, lst, item, note="tajna uwaga", semitones=4)
    token = share(ola, lst, "public")["share_token"]
    for c, code in ((ewa, 404), (admin, 404), (guest, 401)):
        assert c.get(f"/api/lists/{lst['id']}/stage").status_code == code and put(c, lst, item, note="x").status_code == code
    for c in (guest, ewa, ola):
        r = c.get(f"/api/shared/{token}")
        assert "tajna" not in r.text and all(set(i) == ITEM for i in r.json()["items"])
        assert "tajna" not in c.get("/api/shared").text
    ewa.post(f"/api/invites/{invite(ola, lst)}")
    assert stage(ewa, lst)["items"][0]["note"] == "tajna uwaga" and put(ewa, lst, item, note="zmiana Ewy").status_code == 200
    ola.put(f"/api/me/keys/{ids[1]}", json={"semitones": 1})
    assert [i["my_semitones"] for i in stage(ewa, lst)["items"]] == [0, 0]  # domyślna tonacja jest każdego własna
    assert saved(ola, lst)[0] == (ids[0], "zmiana Ewy", 4)
    ewa.delete(f"/api/lists/{lst['id']}/membership")
    assert ewa.get(f"/api/lists/{lst['id']}/stage").status_code == 404 and put(ewa, lst, item, note="x").status_code == 404


def test_switched_off(admin, ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:1])
    item = item_ids(ola, lst)[0]
    put(ola, lst, item, note="zostaje")
    switch(admin, stage=False)
    assert "stage" not in me(ola)["features"]
    assert put(ola, lst, item, note="x").status_code == 403 and ola.get(f"/api/lists/{lst['id']}/stage").status_code == 403
    assert saved(ola, lst) == [(ids[0], "zostaje", None)]
    switch(admin, stage=True)
    assert stage(ola, lst)["items"][0]["note"] == "zostaje"


def test_remove_undo_and_add(ola, ids):
    lst = new_list(ola)
    url = f"/api/lists/{lst['id']}/items"
    add(ola, lst, ids[:2])
    a, b = item_ids(ola, lst)
    put(ola, lst, a, note="intro", semitones=0)
    ola.request("DELETE", url, json={"item_ids": [a]})
    add(ola, lst, [ids[0]])
    assert saved(ola, lst)[-1] == (ids[0], None, None)           # dodany od nowa zaczyna bez notatki
    ola.request("DELETE", url, json={"item_ids": [item_ids(ola, lst)[-1]]})
    back = [{"track_id": ids[0], "note": "intro", "semitones": 0}]
    assert ola.post(url, json={"track_ids": [ids[0], ids[2]], "stage": back}).json() == {"added": 2, "skipped": 0}
    assert saved(ola, lst) == [(ids[1], None, None), (ids[0], "intro", 0), (ids[2], None, None)]   # „Cofnij” oddaje notatkę
    add(ola, lst, ids[:3])
    ola.post(url, json={"track_ids": [ids[0]], "stage": [{"track_id": ids[0], "note": "inna"}]})
    assert saved(ola, lst)[1] == (ids[0], "intro", 0)             # ponowne dodanie nie rusza obecnej pozycji
    assert ola.post(url, json={"track_ids": [ids[0]], "stage": [{"track_id": ids[0], "note": "x" * 201}]}).status_code == 422


def test_gone_track_stays_on_stage(admin, ola):
    folder = admin.app_settings.default_music_dir
    t = next(x for x in tracks(admin, limit=50)["items"] if x["main_artist"].startswith("Peja"))
    lst = new_list(ola)
    add(ola, lst, [t["id"]])
    put(ola, lst, item_ids(ola, lst)[0], note="bez perkusji", semitones=2)
    (folder / "peja.mp3").rename(folder.parent / "schowany.mp3")
    admin.app.state.scanner.scan_blocking()
    got = stage(ola, lst)["items"][0]
    assert (got["title"], got["artist"], got["note"], got["semitones"], got["key"], got["key_status"]) == (t["title"], t["artist"], "bez perkusji", 2, None, "error")
    (folder.parent / "schowany.mp3").rename(folder / "peja.mp3")
    admin.app.state.scanner.scan_blocking()
    assert saved(ola, lst) == [(t["id"], "bez perkusji", 2)]


def test_migration_from_v14(admin, ola, ids):
    lst = new_list(ola)
    add(ola, lst, ids[:3])
    path = admin.app_settings.db_path
    with db.closing(sqlite3.connect(path)) as conn:
        conn.executescript("ALTER TABLE list_items DROP COLUMN note; ALTER TABLE list_items DROP COLUMN semitones; PRAGMA user_version = 14;")
        before = conn.execute("SELECT * FROM list_items ORDER BY id").fetchall()
    db.init(path)
    db.init(path)
    with db.closing(sqlite3.connect(path)) as conn:
        assert [r[:-2] for r in conn.execute("SELECT * FROM list_items ORDER BY id")] == before
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION >= 18
    put(ola, lst, item_ids(ola, lst)[1], note="po migracji")
    assert saved(ola, lst)[1] == (ids[1], "po migracji", None)
