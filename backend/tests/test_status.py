"""„Stan serwera”: odczyty z kontenera, ostrzeżenia, dziennik bez danych prywatnych i koszt odpowiedzi."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from collections import namedtuple
from pathlib import Path

import pytest

from melodex import backup, db, demo, status, stems, update_api
from test_accounts import accounts, admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, login  # noqa: F401 — fixtures

URL = "/api/settings/status"
Usage = namedtuple("Usage", "total used free")
GB, MB = status.GB, status.MB


@pytest.fixture(autouse=True)
def quiet(tmp_path, monkeypatch):
    """Zdrowy serwer: bez wpisów z innych testów, bez aktualizacji i z zapasem miejsca, niezależnie od komputera z testami."""
    status.LOG.clear()
    monkeypatch.setattr(update_api, "APP", tmp_path / "app")
    monkeypatch.setattr(status, "PROC", tmp_path / "proc")
    monkeypatch.setattr(status, "CGROUP", tmp_path / "cgroup")
    monkeypatch.setattr(status.shutil, "disk_usage", lambda p: Usage(100 * GB, 40 * GB, 60 * GB))
    yield
    status.LOG.clear()


def fresh(c):
    """Pełny odczyt: czeka na wątki i pomija wyniki sprzed zmiany w teście."""
    s = c.app.state.status
    for p in (*s.sizes.values(), *s._folders.values(), s.stems):
        p._at = None
    c.get(URL)
    for p in (*s.sizes.values(), *s._folders.values(), s.stems):
        assert p._done.wait(5)
    r = c.get(URL)
    assert r.status_code == 200, r.text
    return r.json()


def ids(d):
    return [p["id"] for p in d["problems"]]


def test_healthy_server(admin):
    d = fresh(admin)
    assert d["ok"] is True and d["problems"] == []
    assert d["version"] == status.VERSION and d["uptime"] >= 0 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", d["started_at"])
    assert d["disk"] == {"total": 100 * GB, "used": 40 * GB, "free": 60 * GB} and d["database"]["bytes"] > 0
    assert d["memory"] is None and d["cpu"] is None  # brak /proc i cgroup, np. Windows
    assert [f["state"] for f in d["folders"]] == ["ok"]
    assert d["stems"]["state"] in ("not_installed", None) and d["update"] is None
    assert d["queues"] == {"pitch": 0, "demo": 0, "lyrics": 0} and d["processing"]["run"] is None
    assert d["scan"]["last_scan"] and d["log"] == {"errors": 0, "warnings": 0, "last": []}
    assert admin.get(URL).headers["cache-control"] == "no-store"


def test_only_admin_and_menu_mark(admin, monkeypatch):
    user, guest = make_user(admin), other(admin)
    assert user.get(URL).status_code == 403 and guest.get(URL).status_code == 401
    fresh(admin)
    assert me(admin)["server_alert"] is False
    monkeypatch.setattr(status.shutil, "disk_usage", lambda p: Usage(8 * GB, 8 * GB - 100 * MB, 100 * MB))
    assert me(admin)["server_alert"] is True
    assert "server_alert" not in me(user) and "server_alert" not in me(guest)


def test_sizes_and_backups(admin):
    s = admin.app.state
    before = fresh(admin)
    assert before["database"] == {**before["database"], "backups": 0, "last_backup": None}
    folder = s.settings.data_dir / "backups"
    folder.mkdir()
    for name, size, at in (("melodex-1.2.0-20260101-040000.db", 100, 1_700_000_000), ("melodex-1.3.0-20260201-040000.db", 200, 1_700_100_000), ("obcy.db", 999, 1_800_000_000)):
        (folder / name).write_bytes(b"x" * size)
        os.utime(folder / name, (at, at))
    archives = s.settings.data_dir / "archives"
    archives.mkdir()
    (archives / "melodex-1.3.0-20261227-030012-nocna.zip").write_bytes(b"x" * 50)
    (s.demo.cache_dir / "1_1_0_30000_+0.mp3").write_bytes(b"x" * 1000)
    (s.pitch.cache_dir / "1_1_+2.mp3").write_bytes(b"x" * 2000)
    (s.settings.cover_cache / "nowa.jpg").write_bytes(b"x" * 3000)
    d = fresh(admin)
    assert (d["sizes"]["demo"], d["sizes"]["pitch"], d["sizes"]["backups"]) == (1000, 2000, 350)
    assert d["sizes"]["covers"] == before["sizes"]["covers"] + 3000 and d["pitch_own_disk"] is False
    at = backup.items(s.settings.data_dir)[0]["created_at"]
    assert d["database"]["backups"] == 3 and d["database"]["last_backup"] == at and at.startswith("2026-12-2")


def test_disk_thresholds(admin, monkeypatch):
    s = admin.app.state.status

    def level(total, free):
        found = s.vital({"total": total, "used": total - free, "free": free}, None, [{"path": "/m", "state": "ok", "lost": False}], {"demo": 900 * MB, "pitch": None})
        return found[0]["level"] if found else None

    assert [level(8 * GB, f) for f in (2 * GB, 900 * MB, 400 * MB)] == [None, "warn", "error"]
    assert [level(4000 * GB, f) for f in (6 * GB, 4 * GB)] == [None, "warn"]  # duży dysk: nie 10%, lecz 5 GB
    monkeypatch.setattr(s, "database", lambda: 3 * GB)
    assert level(100 * GB, 3 * GB) == "error"  # nie zmieści się kopia bazy przed aktualizacją
    hint = s.vital({"total": 8 * GB, "used": 0, "free": 0}, None, [], {"demo": 900 * MB, "pitch": 300 * MB})
    disk = next(p for p in hint if p["id"] == "disk")
    assert disk["target"] == "demo-limit" and "900 MB" in disk["hint"]


def write(root: Path, files: dict[str, str]):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def test_memory_sources(tmp_path):
    assert status.memory() is None
    write(status.PROC, {"meminfo": "MemTotal:        1048576 kB\nMemFree: 1 kB\nMemAvailable:     524288 kB\n"})
    assert status.memory() == {"total": GB, "available": GB // 2, "source": "meminfo"}
    # LXC na Proxmoxie: limit jest w grupie nadrzędnej, więc widać „max”, a liczy lxcfs.
    write(status.CGROUP, {"memory.max": "max\n", "memory.current": "900000000\n", "memory.stat": "anon 1\ninactive_file 1000\n"})
    assert status.memory()["source"] == "meminfo"
    # Bez lxcfs meminfo opisuje hosta: wygrywa niższy limit, a bufory plików są wolne.
    write(status.CGROUP, {"memory.max": str(512 * MB), "memory.current": str(400 * MB), "memory.stat": f"anon 1\ninactive_file {100 * MB}\n"})
    assert status.memory() == {"total": 512 * MB, "available": 212 * MB, "source": "cgroup"}
    shutil.rmtree(status.CGROUP)
    write(status.CGROUP, {"memory/memory.limit_in_bytes": "9223372036854771712", "memory/memory.usage_in_bytes": "5"})
    assert status.memory()["source"] == "meminfo"
    write(status.CGROUP, {"memory/memory.limit_in_bytes": str(256 * MB), "memory/memory.usage_in_bytes": str(56 * MB)})
    assert status.memory()["available"] == 200 * MB


def test_memory_problem(admin):
    for available, level in ((200, None), (90, "warn"), (30, "error")):
        write(status.PROC, {"meminfo": f"MemTotal: {1024 * 1024} kB\nMemAvailable: {available * 1024} kB\n"})
        assert [p["level"] for p in fresh(admin)["problems"]] == ([level] if level else [])


def test_cpu(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(status.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(status.os, "sched_getaffinity", lambda pid: {0, 1}, raising=False)
    assert status.CpuMeter().read() is None
    write(status.CGROUP, {"cpu.stat": "usage_usec 1000000\nuser_usec 5\n"})
    cpu = status.CpuMeter()
    assert cpu.read() == {"cpus": 2, "percent": None}
    now[0] += 10
    write(status.CGROUP, {"cpu.stat": "usage_usec 11000000\n"})
    assert cpu.read()["percent"] == 50 and cpu.read()["percent"] == 50  # zaraz po odczycie zostaje poprzedni wynik
    now[0] += 3600
    assert cpu.read()["percent"] is None  # średnia z godziny nie mówi o tym, co teraz


def test_folders(admin, tmp_path):
    music = admin.app_settings.default_music_dir
    away = music.with_name("odlaczony")
    fresh(admin)
    music.rename(away)
    d = fresh(admin)
    assert ids(d) == ["folder"] and d["problems"][0]["level"] == "error" and d["problems"][0]["target"] == "add-folder"
    assert me(admin)["server_alert"] is True
    music.mkdir()
    d = fresh(admin)  # pusty punkt montowania, a w bibliotece są stamtąd utwory
    assert d["folders"][0]["state"] == "empty" and ids(d) == ["folder"] and "pusty" in d["problems"][0]["title"]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        conn.execute("DELETE FROM tracks")
    assert ids(fresh(admin)) == []  # nowy, pusty folder to nie problem
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        db.set_setting(conn, "library_dirs", [])
    assert ids(fresh(admin)) == ["no_folder"]


def test_hanging_folder_does_not_block(admin, monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(status, "folder_state", lambda p: stop.wait(20) and "ok")
    monkeypatch.setattr(status, "STUCK", 0.2)
    s = admin.app.state.status
    s._folders.clear()
    try:
        t = time.monotonic()
        assert admin.get(URL).json()["folders"][0]["state"] is None and time.monotonic() - t < 1
        time.sleep(0.3)
        d = admin.get(URL).json()
        assert d["folders"][0]["state"] == "timeout" and "folder" in ids(d)
        assert sum(x.name == "melodex-status" for x in threading.enumerate()) <= 1  # kolejne odczyty nie mnożą wątków
    finally:
        stop.set()


def test_stems(admin, monkeypatch):
    c = admin.app.state.stems
    monkeypatch.setattr(type(c), "installed", property(lambda self: True))

    def offline():
        raise stems.Offline()

    monkeypatch.setattr(c, "status", offline)
    d = fresh(admin)
    assert d["stems"]["state"] == "offline" and ids(d) == ["stems"] and me(admin)["server_alert"] is False
    admin.put("/api/settings/processing", json={"features": {"stems": False, "lyrics": False}})
    assert ids(fresh(admin)) == []  # wyłączona funkcja to nie problem
    admin.put("/api/settings/processing", json={"features": {"stems": True}})
    monkeypatch.setattr(c, "status", lambda: {"version": "1.2", "jobs": {"active": "1_1", "queued": 3}, "model": {"ready": False},
                                              "update": {"last": {"state": "error", "at": "x", "message": "Brak sieci"}}})
    d = fresh(admin)
    assert d["stems"] == {"enabled": True, "state": "online", "version": "1.2", "active": True, "queued": 3}
    assert ids(d) == ["stems_model", "update"] and "Brak sieci" in d["problems"][1]["hint"]
    monkeypatch.setattr(c, "status", lambda: {})  # starsza wersja kontenera
    assert ids(fresh(admin)) == []


def test_update_scan_and_order(admin, monkeypatch):
    update_api.APP.mkdir()
    (update_api.APP / "update-status.json").write_text(json.dumps({"state": "error", "at": "2026-12-26T04:00:00Z", "message": "Nie udało się"}), "utf-8")
    admin.app.state.scanner.state.last_error = "database is locked"
    logging.getLogger("melodex.scanner").error("Coś padło")
    monkeypatch.setattr(status.shutil, "disk_usage", lambda p: Usage(8 * GB, 8 * GB, 0))
    d = fresh(admin)
    assert ids(d) == ["disk", "update", "scan", "errors"] and d["ok"] is False  # najpoważniejszy pierwszy
    assert [p["level"] for p in d["problems"]] == ["error", "warn", "warn", "warn"]


def test_log_counts_and_repeats(admin):
    log = logging.getLogger("melodex.demo")
    log.info("nic ważnego")
    for _ in range(3):
        log.warning("Demo utworu %s nieudane", 7)
    try:
        raise RuntimeError("zły plik")
    except RuntimeError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    d = fresh(admin)["log"]
    assert (d["errors"], d["warnings"]) == (1, 3)
    assert [(e["level"], e["count"], e["message"]) for e in d["last"]] == [
        ("error", 1, "Exception in ASGI application: RuntimeError: zły plik"), ("warning", 3, "Demo utworu 7 nieudane")]
    for i in range(500):
        log.error("Błąd numer %s", i)
    d = fresh(admin)["log"]
    assert d["errors"] == 501 and len(d["last"]) == 10 and len(status.LOG._entries) == status.LogBuffer.KEEP


def test_log_forgets_after_a_day(monkeypatch):
    now = time.time()
    for age in (30 * 3600, 3600):
        r = logging.LogRecord("melodex", logging.ERROR, "", 0, f"sprzed {age}", None, None)
        r.created = now - age
        status.LOG.handle(r)
    s = status.LOG.snapshot()
    assert s["errors"] == 1 and [e["message"] for e in s["last"]] == ["sprzed 3600"]


@pytest.mark.parametrize("text, hidden", [
    ("Nie wysłano do ola.nowak+x@example.com", "ola.nowak"),
    ("(535, b'5.7.8 <szef@example.com> rejected')", "szef"),
    ("błąd http://uzytkownik:tajne@nas:4533/rest?t=abc&s=def", "tajne"),
    ("połączenie z 192.0.2.17:4533 zerwane", "192.0.2.17"),
    ("połączenie z [2001:db8::17]:80 i fe80::1%eth0", "2001:db8::17"),
    ("password=Kot Ala", "Kot"), ("{'admin_password': 'ala ma kota'}", "ala ma"), ("hasło: Zażółć1", "Zażółć1"),
    ("Authorization: Bearer abc.def-ghi", "abc.def"), ("token Bearer abcdefghijkl", "abcdefghijkl"),
    ("sesja 0123456789abcdef0123456789abcdef0123", "0123456789abcdef"),
])
def test_log_hides_private_data(text, hidden):
    out = status.redact(text)
    assert hidden not in out and "[" in out


def test_redact_keeps_the_rest_and_is_quick():
    same = "Demo utworu 12 nieudane o 12:30:05: /music/ABBA - Waterloo (1974).mp3, wersja 1.3.0"
    assert status.redact(same) == same
    assert "ola@" not in status.redact("x " * 145 + "ola@example.com") and len(status.redact("słowo " * 200)) <= 300
    t = time.monotonic()
    for junk in ("a" * 100_000, "a:" * 50_000, "pass" * 25_000, "1." * 50_000, "a-1" * 30_000):
        status.redact(junk)
    assert time.monotonic() - t < 2


def test_warnings_still_reach_the_journal(monkeypatch):
    """Własna obsługa wyłącza zapasowe wypisywanie Pythona, więc bufor musi przekazać wpis dalej."""
    seen = []
    monkeypatch.setattr(logging.lastResort, "handle", lambda r: seen.append(r.getMessage()))
    status.LOG.install()
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    logging.getLogger("melodex.keys").warning("do dziennika")
    assert seen == ["do dziennika"]
    monkeypatch.setattr(root, "handlers", [logging.NullHandler()])
    logging.getLogger("melodex.keys").warning("ma już swoją obsługę")
    assert seen == ["do dziennika"]


def test_quick_and_sizes_once_a_minute(admin, monkeypatch):
    calls = []

    def slow(folder):
        calls.append(folder)
        time.sleep(1.5)
        return 5

    monkeypatch.setattr(status, "_size", slow)
    s = admin.app.state.status
    s.sizes["covers"]._at = None
    s.sizes["covers"].value = None
    times = []
    for _ in range(5):
        t = time.monotonic()
        d = admin.get(URL).json()
        times.append(time.monotonic() - t)
    assert max(times) < 1 and sorted(times)[2] < 0.2, times  # limit z zapasem na wolny komputer
    assert d["sizes"]["covers"] is None and sorted(f.name for f in calls) == ["cofanie", "covers"]
    assert s.sizes["covers"]._done.wait(5)
    assert admin.get(URL).json()["sizes"]["covers"] == 5
    admin.get(URL)
    assert sorted(f.name for f in calls) == ["cofanie", "covers"]


def test_targets_exist_in_the_settings_index():
    root = Path(__file__).resolve().parents[2]
    known = set(re.findall(r"target: '([\w-]+)'", (root / "web/js/views/settings-index.js").read_text("utf-8")))
    source = (root / "backend/melodex/status.py").read_text("utf-8")
    used = {t for t in re.findall(r'"([a-z]+(?:-[a-z]+)+)"', source) if t not in ("melodex-status", "cache-control")}
    assert {"demo-limit", "pitch-limit", "add-folder", "stems-enabled", "update-log-toggle", "scan-now"} <= used
    assert used <= known, used - known


def test_demo_limit_matches():
    assert demo.MIN_FREE == 512 * MB  # próg „kończy się miejsce” idzie za progiem, przy którym przestają powstawać dema
