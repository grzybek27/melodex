"""Kopia zapasowa: spójny zrzut, przywracanie w obie strony, złe pliki, awarie w połowie, rotacja, harmonogram i dostęp."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import stat
import threading
import time
import zipfile
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from melodex import accounts, backup, db, main
from test_accounts import ADMIN, OLA, PASSWORD, admin, make_user, me, other, query, sign_in  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_panel import EWA

URL = "/api/settings/backup"


@pytest.fixture()
def boss(admin):  # noqa: F811
    admin.app.state.backup.restart_soon = lambda: None   # ponowny start robi w testach reboot()
    return admin


def reboot(c) -> TestClient:
    """Nowy start usługi na tych samych danych; ciasteczka przeglądarki zostają."""
    x = TestClient(main.create_app(c.app_settings, background=False))
    x.app_settings = c.app_settings
    x.app.state.backup.restart_soon = lambda: None
    x.cookies.update(c.cookies)
    return x


def folder(c):
    return backup.archives(c.app_settings.data_dir)


def make(c) -> str:
    r = c.post(URL)
    assert r.status_code == 201, r.text
    return r.json()["items"][0]["name"]


def restore(c, name, password=PASSWORD):
    return c.post(f"{URL}/{name}/restore", json={"password": password})


def upload(c, data: bytes):
    return c.post(f"{URL}/upload", content=data, headers={"Content-Type": "application/zip"})


def emails(c):
    return [r["email"] for r in query(c, "SELECT email FROM users ORDER BY id")]


def state(c):
    return c.get(URL).json()


def database(data: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("melodex.db")


def forge(raw: bytes, *, manifest=None, names=("manifest.json", "melodex.db"), mode=0o100600, extra=None) -> bytes:
    """Archiwum z podaną bazą i poprawnymi sumami, żeby test dotyczył tylko jednej zmienionej rzeczy."""
    m = {"app": "melodex", "format": 1, "version": "1.3.0", "schema": db.SCHEMA_VERSION, "created_at": "2026-01-02T03:04:05Z",
         "files": {"melodex.db": {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}, **(manifest or {})}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(names[0], json.dumps(m))
        info = zipfile.ZipInfo(names[1])
        info.external_attr = mode << 16
        z.writestr(info, raw)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return out.getvalue()


def altered(tmp_path, raw: bytes, *sql: str) -> bytes:
    path = tmp_path / "zmieniona.db"
    path.unlink(missing_ok=True)
    path.write_bytes(raw)
    with db.closing(sqlite3.connect(path)) as conn:
        for s in sql:
            conn.execute(s)
        conn.commit()
    return path.read_bytes()


# --- dostęp i pobieranie ---------------------------------------------------------------

def test_only_for_admin(boss):
    name = make(boss)
    ola, guest = make_user(boss), other(boss)
    body = {"password": OLA["password"]}
    calls = [("GET", "", None), ("PUT", "", {"enabled": False, "at": "01:00", "keep": 1}), ("POST", "", None), ("POST", "/upload", None),
             ("POST", f"/{name}/link", body), ("GET", "/download/x", None), ("POST", f"/{name}/delete", body), ("POST", f"/{name}/restore", body)]
    for method, path, json_ in calls:
        assert ola.request(method, URL + path, json=json_).status_code == 403, path
        assert guest.request(method, URL + path, json=json_).status_code == 401, path
    s = state(boss)
    assert [x["name"] for x in s["items"]] == [name] and s["enabled"] is True and (s["at"], s["keep"]) == ("03:00", 7)


def test_archive_and_one_time_download(boss):
    name = make(boss)
    path = folder(boss) / name
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(folder(boss).stat().st_mode) == 0o700
    assert [p.name for p in folder(boss).iterdir()] == [name]
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert set(z.namelist()) == {"manifest.json", "melodex.db"} and manifest["schema"] == db.SCHEMA_VERSION
        assert manifest["files"]["melodex.db"]["sha256"] == hashlib.sha256(z.read("melodex.db")).hexdigest()

    assert boss.post(f"{URL}/{name}/link", json={"password": "zle-haslo"}).status_code == 403
    r = boss.post(f"{URL}/{name}/link", json={"password": PASSWORD})
    url = r.json()["url"]
    assert r.headers["cache-control"] == "no-store" and PASSWORD not in url and name not in url
    assert other(boss).get(url).status_code == 401
    r = boss.get(url)
    assert r.status_code == 200 and r.content == path.read_bytes() and name in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    assert boss.get(url).status_code == 404   # drugi raz już nie
    for bad in ("..%2f..%2fmelodex.db", "melodex.db", "melodex-1.3.0-20260101-000000-nocna.zip"):
        assert boss.post(f"{URL}/{bad}/link", json={"password": PASSWORD}).status_code == 404, bad


def test_download_link_expires_and_belongs_to_one_account(boss, monkeypatch):
    name = make(boss)
    link = lambda: boss.post(f"{URL}/{name}/link", json={"password": PASSWORD}).json()["url"]  # noqa: E731
    ola = make_user(boss, role="admin")
    assert ola.get(link()).status_code == 404
    url, real = link(), time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 61)
    assert boss.get(url).status_code == 404


def test_delete_needs_password_and_attempts_are_limited(boss):
    name = make(boss)
    for _ in range(5):
        assert boss.post(f"{URL}/{name}/delete", json={"password": "zle-haslo"}).status_code == 403
    assert boss.post(f"{URL}/{name}/delete", json={"password": PASSWORD}).status_code == 429 and (folder(boss) / name).exists()
    boss.app.state.limiter.reset("testclient")
    assert boss.post(f"{URL}/{name}/delete", json={"password": PASSWORD}).json()["items"] == [] and not (folder(boss) / name).exists()


# --- zrzut -------------------------------------------------------------------------------

def test_snapshot_is_consistent_during_writes(boss, tmp_path):
    stop, errors = threading.Event(), []

    def write():
        try:
            with db.closing(db.connect(boss.app_settings.db_path)) as conn:
                n = 0
                while not stop.is_set():
                    n += 1
                    with db.transaction(conn):   # zawsze równe, więc kopia z różnymi byłaby zrobiona w pół zapisu
                        db.set_setting(conn, "test_a", n)
                        conn.execute("INSERT INTO history(user_id, track_id, kind, at) VALUES(?, 1, 'play', 'x')", (boss.user["id"],))
                        db.set_setting(conn, "test_b", n)
                    time.sleep(0.002)   # inni też muszą móc coś zapisać
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=write)
    t.start()
    try:
        names = [make(boss) for _ in range(4)]
    finally:
        stop.set()
        t.join()
    assert not errors
    seen = []
    for i, name in enumerate(names):
        path = tmp_path / f"{i}.db"
        path.write_bytes(database((folder(boss) / name).read_bytes()))
        with db.closing(sqlite3.connect(path)) as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            a, b = (conn.execute("SELECT value FROM settings WHERE key = ?", (k,)).fetchone() for k in ("test_a", "test_b"))
            rows = conn.execute("SELECT COUNT(*) FROM history WHERE at = 'x'").fetchone()[0]
        assert a == b and (a is None or int(a[0]) == rows)
        seen.append(rows)
    assert seen == sorted(seen) and seen[-1] > 0


# --- przywracanie --------------------------------------------------------------------------

def test_restore_there_and_back(boss):
    ola = make_user(boss)
    with db.closing(db.connect(boss.app_settings.db_path)) as conn:
        accounts.set_avatar(conn, ola.user["id"], b"zdjecie")
        accounts.make_reset(conn, ola.user["id"])
        key = db.get_setting(conn, "secret_key")
    name = make(boss)
    make_user(boss, EWA)
    with db.closing(db.connect(boss.app_settings.db_path)) as conn:
        accounts.set_avatar(conn, ola.user["id"], None)
    assert restore(boss, name, "zle-haslo").status_code == 403
    r = restore(boss, name)
    assert r.status_code == 202, r.text
    # Do ponownego startu działa stara baza, ale nowych operacji na kopiach już nie ma.
    assert state(boss)["restoring"] is True and len(emails(boss)) == 3
    assert boss.post(URL).status_code == 409 and restore(boss, name).status_code == 409 and upload(boss, b"x").status_code == 409
    with db.closing(db.connect(boss.app_settings.db_path)) as conn:
        db.set_setting(conn, "ostatni_zapis", 1)   # tuż przed startem: ma trafić do kopii sprzed przywrócenia

    x = reboot(boss)
    assert emails(x) == [ADMIN["email"], OLA["email"]] and bytes(query(x, "SELECT data FROM avatars")[0][0]) == b"zdjecie"
    assert x.get(URL).status_code == 401 and not query(x, "SELECT 1 FROM sessions") and not query(x, "SELECT 1 FROM password_resets")
    assert not query(x, "SELECT 1 FROM settings WHERE key = ?", backup.MARK)
    with db.closing(db.connect(x.app_settings.db_path)) as conn:
        assert db.get_setting(conn, "secret_key") != key and conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert not (x.app_settings.data_dir / "restore").exists()
    assert sign_in(x, ADMIN).status_code == 200
    s = state(x)
    assert s["restore"]["ok"] is True and s["restoring"] is False and {i["kind"] for i in s["items"]} == {"before_restore", "manual"}

    assert restore(x, next(i["name"] for i in s["items"] if i["kind"] == "before_restore")).status_code == 202
    y = reboot(x)
    assert emails(y) == [ADMIN["email"], OLA["email"], EWA["email"]] and not query(y, "SELECT 1 FROM avatars")
    assert query(y, "SELECT 1 FROM settings WHERE key = 'ostatni_zapis'")
    assert sign_in(other(y), EWA).status_code == 200


def test_restore_from_file(boss):
    data = (folder(boss) / make(boss)).read_bytes()
    make_user(boss)
    r = upload(boss, data)
    assert r.status_code == 200 and r.json()["size"] == len(data), r.text
    assert emails(boss) == [ADMIN["email"], OLA["email"]]   # samo przysłanie niczego nie zmienia
    assert restore(boss, "upload").status_code == 202
    assert emails(reboot(boss)) == [ADMIN["email"]]


def test_uploaded_covers_come_back(boss):
    jpeg = io.BytesIO()
    Image.new("RGB", (40, 40), "red").save(jpeg, "JPEG")
    track = query(boss, "SELECT id FROM tracks ORDER BY id")[0][0]
    covers = boss.app_settings.cover_edits
    assert boss.put(f"/api/tracks/{track}/cover", content=jpeg.getvalue()).status_code == 200
    kept_file = next(covers.iterdir())
    content = kept_file.read_bytes()
    (covers / f"{track}-{'0' * 16}.jpg").write_bytes(b"nieuzywana")
    name = make(boss)
    with zipfile.ZipFile(folder(boss) / name) as z:
        assert set(z.namelist()) == {"manifest.json", "melodex.db", f"covers/{kept_file.name}"}
    assert boss.delete(f"/api/tracks/{track}/cover").status_code == 200 and not kept_file.exists()
    assert restore(boss, name).status_code == 202 and not kept_file.exists()   # do ponownego startu nic się nie zmienia
    x = reboot(boss)
    assert kept_file.read_bytes() == content and sign_in(x, ADMIN).status_code == 200
    assert x.get(f"/api/tracks/{track}/edits").json()["fields"] and x.get(f"/api/tracks/{track}/edits").json()["cover"]["edited"] is True
    assert x.get(f"/api/tracks/{track}/cover").status_code == 200

    # Podmieniona treść okładki i nazwa, która wyprowadza z folderu, są odrzucane.
    raw = database((folder(x) / name).read_bytes())
    good = {"melodex.db": {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}
    entry = f"covers/{track}-{'a' * 16}.jpg"
    assert upload(x, forge(raw, manifest={"files": {**good, entry: {"size": 3, "sha256": "0" * 64}}}, extra={entry: b"abc"})).status_code == 422
    evil = "covers/../../zly.jpg"
    assert upload(x, forge(raw, manifest={"files": {**good, evil: {"size": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}}}, extra={evil: b"abc"})).status_code == 422


def test_older_schema_is_migrated(boss, tmp_path):
    raw = database((folder(boss) / make(boss)).read_bytes())
    old = altered(tmp_path, raw, "ALTER TABLE users DROP COLUMN last_active", "DROP TABLE account_log", "PRAGMA user_version = 12")
    assert upload(boss, forge(old, manifest={"schema": 12})).status_code == 200 and restore(boss, "upload").status_code == 202
    x = reboot(boss)
    assert query(x, "PRAGMA user_version")[0][0] == db.SCHEMA_VERSION and sign_in(x, ADMIN).status_code == 200 and x.get("/api/users/log").status_code == 200


def test_known_trigger_gets_its_body_from_code(boss, tmp_path):
    raw = database((folder(boss) / make(boss)).read_bytes())
    evil = altered(tmp_path, raw, "DROP TRIGGER tr_ratings_insert", "CREATE TRIGGER tr_ratings_insert AFTER INSERT ON ratings BEGIN DELETE FROM users; END")
    assert upload(boss, forge(evil)).status_code == 200 and restore(boss, "upload").status_code == 202
    body = query(reboot(boss), "SELECT sql FROM sqlite_master WHERE name = 'tr_ratings_insert'")[0][0]
    assert "DELETE FROM users" not in body and "rating_avg" in body


BAD = {
    "nie zip": lambda raw, tmp: b"to nie jest archiwum",
    "pusty": lambda raw, tmp: b"",
    "uciety": lambda raw, tmp: forge(raw)[:-4000],
    "wyjscie z folderu": lambda raw, tmp: forge(raw, names=("manifest.json", "../../melodex.db")),
    "dodatkowy plik": lambda raw, tmp: forge(raw, extra={"../../zly.txt": b"x"}),
    "dowiazanie": lambda raw, tmp: forge(raw, mode=0o120777),
    "zla suma": lambda raw, tmp: forge(raw, manifest={"files": {"melodex.db": {"size": len(raw), "sha256": "0" * 64}}}),
    "zly rozmiar": lambda raw, tmp: forge(raw, manifest={"files": {"melodex.db": {"size": 5, "sha256": "0" * 64}}}),
    "nie manifest": lambda raw, tmp: forge(raw, manifest={"app": "inny"}),
    "nie baza": lambda raw, tmp: forge(b"x" * 8192),
    "uszkodzona baza": lambda raw, tmp: forge(raw[:8192] + b"\xff" * 40000 + raw[48192:]),
    "nowszy schemat": lambda raw, tmp: forge(raw, manifest={"schema": 9999}),
    "nowszy schemat w bazie": lambda raw, tmp: forge(altered(tmp, raw, "PRAGMA user_version = 9999")),
    "obcy wyzwalacz": lambda raw, tmp: forge(altered(tmp, raw, "CREATE TRIGGER obcy AFTER UPDATE ON settings BEGIN DELETE FROM users; END")),
    "widok": lambda raw, tmp: forge(altered(tmp, raw, "CREATE VIEW obcy AS SELECT * FROM users")),
    "brak tabeli": lambda raw, tmp: forge(altered(tmp, raw, "DROP TABLE list_items")),
    "brak administratora": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE users SET role = 'user'")),
    "zablokowany administrator": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE users SET blocked = 1")),
    "administrator bez hasla": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE users SET password_hash = ''")),
    "obcy folder": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE settings SET value = '[\"/etc\"]' WHERE key = 'library_dirs'")),
    "okladka spoza folderu": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE tracks SET cover_edit = '../../cache/x' WHERE id = (SELECT MIN(id) FROM tracks)")),
    "zle ustawienie": lambda raw, tmp: forge(altered(tmp, raw, "UPDATE settings SET value = '{' WHERE key = 'scan_interval'")),
}


@pytest.mark.parametrize("case", BAD)
def test_bad_file_changes_nothing(boss, tmp_path, case):
    name = make(boss)
    data = BAD[case](database((folder(boss) / name).read_bytes()), tmp_path)
    before = query(boss, "SELECT * FROM users"), sorted(p for p in tmp_path.rglob("*") if "restore" not in p.parts)
    r = upload(boss, data)
    if r.status_code == 200:
        r = restore(boss, "upload")
    assert r.status_code == 422 and isinstance(r.json()["detail"], str), r.text
    if "nowszy" in case:
        assert "nowszej wersji" in r.json()["detail"]
    s = state(boss)
    assert s["restoring"] is False and s["busy"] is False and len(s["items"]) == 1
    assert not {"job.json", "new.db", "model.db"} & {p.name for p in (boss.app_settings.data_dir / "restore").iterdir()}
    assert (query(boss, "SELECT * FROM users"), sorted(p for p in tmp_path.rglob("*") if "restore" not in p.parts)) == before
    assert me(reboot(boss))["user"]["email"] == ADMIN["email"]
    assert boss.post(URL).status_code == 201   # blokady zwolnione


def test_size_limits(boss, monkeypatch):
    data = (folder(boss) / make(boss)).read_bytes()
    monkeypatch.setattr(backup, "MAX_DATABASE", 1000)
    assert upload(boss, data).status_code == 422
    monkeypatch.setattr(backup, "MAX_ARCHIVE", len(data) - 1)
    assert upload(boss, data).status_code == 413
    assert upload(boss, iter([data[:100], data[100:]])).status_code == 413   # bez Content-Length
    assert not list((boss.app_settings.data_dir / "restore").iterdir())


# --- awarie w połowie ------------------------------------------------------------------------

@pytest.fixture()
def ordered(boss):
    """Kopia z samym administratorem, potem konto Oli i zlecone przywrócenie: porażka ma zostawić konto i sesję."""
    name = make(boss)
    make_user(boss)
    assert restore(boss, name).status_code == 202
    return boss


def kept(x, text=""):
    assert emails(x) == [ADMIN["email"], OLA["email"]] and me(x)["user"]["email"] == ADMIN["email"]
    s = state(x)
    assert s["restore"]["ok"] is False and "takie jak przed" in s["restore"]["error"] and text in s["restore"]["error"], s["restore"]
    assert not query(x, "SELECT 1 FROM settings WHERE key = ?", backup.MARK) and not (x.app_settings.data_dir / "restore").exists()
    assert query(x, "PRAGMA integrity_check")[0][0] == "ok"
    assert me(reboot(x))["user"]   # następny start niczego nie powtarza


@pytest.mark.parametrize("step", ["snapshot", "_pack"])
def test_failure_before_swap(ordered, monkeypatch, step):
    monkeypatch.setattr(backup, step, lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    kept(reboot(ordered), "Brakuje miejsca")


@pytest.mark.parametrize("landed", [False, True])
def test_failure_during_swap(ordered, monkeypatch, landed):
    """Błąd po kilku skopiowanych stronach (SQLite cofa całą transakcję) albo tuż po jej zapisaniu (wraca previous.db)."""
    real = backup._load

    def boom(_status, remaining, _total):
        if remaining:
            raise OSError("test")

    def load(source, live):
        monkeypatch.setattr(backup, "_load", real)
        if landed:
            real(source, live)
            raise OSError("test")
        with db.closing(sqlite3.connect(source)) as src, db.closing(sqlite3.connect(live)) as dst:
            src.backup(dst, pages=3, progress=boom)
        pytest.fail("kopiowanie miało się przerwać")
    monkeypatch.setattr(backup, "_load", load)
    kept(reboot(ordered))


def test_app_that_does_not_start_with_restored_data(ordered, monkeypatch):
    real = main._build

    def build(settings, background):
        with db.closing(db.connect(settings.db_path)) as conn:
            if db.get_setting(conn, backup.MARK):
                raise RuntimeError("nie wstaje")
        return real(settings, background)
    monkeypatch.setattr(main, "_build", build)
    kept(reboot(ordered), "nie uruchomił się")


def test_crash_after_swap_returns_previous_database(ordered):
    result = backup.apply(ordered.app_settings)   # i w tym miejscu gaśnie prąd
    assert result["restored"] is True and emails(ordered) == [ADMIN["email"]]
    kept(reboot(ordered), "przerwane")


def test_crash_after_finish_keeps_restored_database(ordered, monkeypatch):
    monkeypatch.setattr(backup, "_clean", lambda folder: None)
    assert emails(reboot(ordered)) == [ADMIN["email"]]
    monkeypatch.undo()
    x = reboot(ordered)
    assert emails(x) == [ADMIN["email"]] and not (x.app_settings.data_dir / "restore").exists()
    assert sign_in(x, ADMIN).status_code == 200 and state(x)["restore"]["ok"] is True


@pytest.mark.parametrize("change", [{"phase": "copy"}, {"at": 0}, {"sha256": "0" * 64}])
def test_interrupted_old_or_damaged_order_is_dropped(ordered, change):
    path = ordered.app_settings.data_dir / "restore" / "job.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    kept(reboot(ordered))


def test_restart_that_fails(ordered):
    ordered.app.state.backup.cancel("Nie udało się uruchomić usługi od nowa")
    s = state(ordered)
    assert s["restoring"] is False and s["restore"]["ok"] is False and ordered.post(URL).status_code == 201


# --- rotacja i harmonogram -----------------------------------------------------------------------

def fake(c, kind, n):
    folder(c).mkdir(exist_ok=True)
    for i in range(n):
        (folder(c) / f"melodex-1.2.0-202501{i + 1:02}-030000-{kind}.zip").write_bytes(b"x")


def kinds(c):
    found = [x["kind"] for x in state(c)["items"]]
    return {k: found.count(k) for k in ("manual", "nightly", "before_restore")}


def test_rotation(boss):
    for kind, n in (("nocna", 12), ("reczna", 19), ("przed", 9)):
        fake(boss, kind, n)
    (folder(boss) / "moje-notatki.zip").write_bytes(b"x")
    assert boss.put(URL, json={"enabled": True, "at": "03:00", "keep": 3}).status_code == 200
    B = boss.app.state.backup
    newest = B.create("nocna")
    assert kinds(boss) == {"manual": 19, "nightly": 3, "before_restore": 9} and state(boss)["items"][0]["name"] == newest
    assert boss.post(URL).status_code == 201
    r = boss.post(URL)
    assert r.status_code == 409 and "20" in r.json()["detail"] and state(boss)["error"] is None
    assert restore(boss, newest).status_code == 202
    x = reboot(boss)
    assert sign_in(x, ADMIN).status_code == 200 and kinds(x) == {"manual": 20, "nightly": 3, "before_restore": 5}
    assert (folder(x) / "moje-notatki.zip").exists()


def test_failed_nightly_is_visible_and_keeps_old_copies(boss, monkeypatch):
    fake(boss, "nocna", 7)
    B = boss.app.state.backup
    clock = [datetime(2026, 12, 27, 3, 0, 5)]
    B.now = lambda: clock[0]
    with monkeypatch.context() as m:
        m.setattr(backup.shutil, "disk_usage", lambda p: SimpleNamespace(total=1, used=1, free=0))
        B.tick()
    with db.closing(db.connect(boss.app_settings.db_path)) as conn:
        s = backup.status(conn, boss.app_settings.data_dir)
    assert "miejsca" in s["error"]["message"] and s["last"]["kind"] == "nightly" and kinds(boss)["nightly"] == 7
    assert state(boss)["error"] == s["error"]
    B.tick()
    assert state(boss)["error"] is not None   # ponowi dopiero po godzinie
    clock[0] += timedelta(hours=1)
    B.tick()
    assert state(boss)["error"] is None and not state(boss)["last"]["created_at"].startswith("2025")
    names = [x["name"] for x in state(boss)["items"]]
    B.tick()
    assert [x["name"] for x in state(boss)["items"]] == names


@pytest.mark.parametrize("cfg, tried, failed, expected", [
    ({}, None, False, True),                             # pierwsza w życiu
    ({"enabled": False}, None, False, False),
    ({}, "2026-12-27T03:00:10", False, False),
    ({}, "2026-12-26T03:00:10", False, True),            # serwer był w nocy wyłączony
    ({"at": "23:00"}, "2026-12-26T23:00:05", False, False),
    ({"at": "23:00"}, "2026-12-26T22:59:00", False, True),
    ({}, "2026-12-27T11:30:00", True, False),            # nieudana: ponowienie po godzinie
    ({}, "2026-12-27T10:59:00", True, True),
    ({}, "2030-01-01T00:00:00", False, True),            # przestawiony zegar
])
def test_due(cfg, tried, failed, expected):
    state_ = {"failed": failed, **({"tried": tried} if tried else {})}
    assert backup.due({**backup.DEFAULTS, **cfg}, state_, datetime(2026, 12, 27, 12, 0)) is expected


def test_settings_validation(boss):
    good = {"enabled": True, "at": "23:15", "keep": 14}
    for bad in ({"at": "24:00"}, {"at": "3:00"}, {"at": "03:00\n"}, {"keep": 0}, {"keep": 61}, {"keep": "7"}, {"enabled": 1}):
        assert boss.put(URL, json={**good, **bad}).status_code == 422, bad
    s = boss.put(URL, json=good).json()
    assert {k: s[k] for k in good} == good and s["next"].endswith("T23:15")
    B = boss.app.state.backup
    B.tick()
    assert state(boss)["items"] == []   # zmiana godziny na już minioną nie znaczy „teraz”
    assert boss.put(URL, json={**good, "enabled": False}).json()["next"] is None


def test_abandoned_upload_is_removed(boss):
    assert upload(boss, (folder(boss) / make(boss)).read_bytes()).status_code == 200
    path = boss.app_settings.data_dir / "restore" / "upload.zip"
    boss.put(URL, json={"enabled": False, "at": "03:00", "keep": 7})
    boss.app.state.backup.tick()
    assert path.exists()
    os.utime(path, (0, 0))
    boss.app.state.backup.tick()
    assert not path.exists()


def test_cover_shared_by_many_tracks_comes_back(boss):
    """Okładka ustawiona wielu utworom naraz ma inną nazwę; kopia bez niej albo nie do przywrócenia byłaby bezużyteczna."""
    jpeg = io.BytesIO()
    Image.new("RGB", (40, 40), "blue").save(jpeg, "JPEG")
    cover = boss.put("/api/edits/cover", content=jpeg.getvalue()).json()["cover"]
    picked = [r[0] for r in query(boss, "SELECT id FROM tracks ORDER BY id LIMIT 2")]
    assert boss.post("/api/edits", json={"ids": picked, "cover": cover}).status_code == 200
    name = make(boss)
    with zipfile.ZipFile(folder(boss) / name) as z:
        assert f"covers/{cover}.jpg" in z.namelist()
    (boss.app_settings.cover_edits / f"{cover}.jpg").unlink()
    assert restore(boss, name).status_code == 202
    x = reboot(boss)
    assert (x.app_settings.cover_edits / f"{cover}.jpg").is_file() and x.get(f"/api/tracks/{picked[1]}/cover").status_code == 200
