"""Pobranie swoich danych: komplet, bez cudzych, bez tytułów ukrytych utworów, wyłącznik i limit."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from melodex import data_export, db
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_lists import ids, new_list, ola  # noqa: F401 — fixtures
from test_panel import EWA

URL = "/api/me/export"


def unpack(r) -> dict[str, bytes]:
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.testzip() is None
        return {n: z.read(n) for n in z.namelist()}


def data(c) -> dict:
    return json.loads(unpack(c.get(URL))["dane.json"])


def test_every_table_with_personal_data_is_covered(admin):
    """Nowa tabela z numerem konta musi trafić do pliku albo do SKIPPED z powodem."""
    code = Path(data_export.__file__).read_text(encoding="utf-8")
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            if any(k["table"] == "users" for k in conn.execute(f"PRAGMA foreign_key_list({table})")):
                assert table in data_export.SKIPPED or f"FROM {table} " in code or f'_tracks("{table}"' in code, f"tabela {table}: dopisz ją do data_export.py"


def test_the_whole_account_in_one_file(admin, ola, ids):
    lid = new_list(ola, "Na wesele")["id"]
    ola.post(f"/api/lists/{lid}/items", json={"track_ids": ids[:2]})
    gone = new_list(ola, "Stara lista")["id"]
    ola.post(f"/api/lists/{gone}/items", json={"track_ids": ids[:1]})
    ola.delete(f"/api/lists/{gone}")
    ola.put(f"/api/me/favorites/{ids[0]}")
    assert ola.post(f"/api/me/arrangements/{ids[0]}", json={"name": "Krótko", "parts": [[0, 1]]}).status_code == 201
    ola.post(f"/api/me/loops/{ids[0]}", json={"name": "Refren", "start": 1, "end": 2.5, "tempo": 80})
    ola.post(f"/api/tracks/{ids[0]}/comments", json={"text": "=1+1 żółw"})
    ola.post("/api/me/listened", json={"track_id": ids[0], "seconds": 31})
    ola.post("/api/requests", json={"title": "Brakujący utwór", "note": "na sobotę"})
    r = ola.get(URL)
    assert r.headers["content-type"] == "application/zip" and r.headers["cache-control"] == "no-store" and r.headers["content-disposition"].startswith('attachment; filename="moje-dane-ola-')
    files = unpack(r)
    got = json.loads(files["dane.json"])
    assert got["konto"]["email"] == "ola@example.com" and len(got["ulubione"]) == 1 and got["komentarze"][0]["tresc"] == "=1+1 żółw" and got["komentarze"][0]["utwor"]
    assert got["listy"][0]["nazwa"] == "Na wesele" and len(got["listy"][0]["utwory"]) == 2 and got["kosz_list"][0]["nazwa"] == "Stara lista" and len(got["kosz_list"][0]["utwory"]) == 1
    assert [(x["nazwa"], x["czesci"]) for x in got["uklady"]] == [("Krótko", [[0.0, 1.0]])]
    assert [(x["nazwa"], x["od_sekundy"], x["do_sekundy"], x["tempo_procent"]) for x in got["fragmenty"]] == [("Refren", 1, 2.5, 80)] and got["fragmenty"][0]["tytul"]
    assert got["zgloszenia_utworow"][0]["dopisek"] == "na sobotę" and got["zalogowane_urzadzenia"] and got["sklep"]
    assert files["komentarze.csv"].startswith(b"\xef\xbb\xbf") and "\"'=1+1 żółw\"" in files["komentarze.csv"].decode("utf-8-sig") and "czytaj.txt" in files and "zgody.csv" not in files
    assert "password" not in files["dane.json"].decode() and "token" not in files["dane.json"].decode()


def test_nothing_about_other_people(admin, ola, ids):
    ewa = make_user(admin, EWA)
    ewa.post(f"/api/tracks/{ids[0]}/comments", json={"text": "komentarz Ewy"})
    new_list(ewa, "Lista Ewy", visibility="public")
    text = unpack(ola.get(URL))["dane.json"].decode()
    assert "Ewy" not in text and EWA["email"] not in text and "szef@example.com" not in text
    assert other(admin).get(URL).status_code == 401


def test_hidden_track_keeps_its_secret(admin, ola, ids):
    ola.put(f"/api/me/favorites/{ids[0]}")
    title = data(ola)["ulubione"][0]["tytul"]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("INSERT INTO hidden_tracks(track_id, at) VALUES(?, '2026-01-01T00:00:00Z')", (ids[0],))
    got = data(ola)["ulubione"][0]
    assert got["tytul"] == data_export.HIDDEN != title and got["wykonawca"] is None


def test_switch_and_limit(admin, ola):
    assert "my-data" in me(ola)["features"] and "my-data" not in me(other(admin))["features"]
    assert admin.put("/api/settings/accounts", json={"data_export": False}).json()["data_export"] is False
    assert ola.get(URL).status_code == 403 and "my-data" not in me(ola)["features"]
    admin.put("/api/settings/accounts", json={"data_export": True})
    codes = [ola.get(URL).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429] and admin.get(URL).status_code == 200
