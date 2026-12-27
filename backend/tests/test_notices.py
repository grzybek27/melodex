"""Powiadomienia e-mail o problemach z serwerem: raz przy problemie, raz po nim, bez powtórek przy miganiu i po restarcie."""
from __future__ import annotations

import json
import shutil

import pytest

from melodex import notices, status, update_api
from test_accounts import OLA, accounts, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_social import settings, smtp, text_of  # noqa: F401 — fixtures
from test_status import GB, MB, Usage, quiet  # noqa: F401 — fixtures

URL, MAIL = "/api/settings/notices", "/api/settings/mail"
MIN, HOUR = 60, 3600


class Clock:
    """Powiadomienia wołane tak jak przez wątek, co CHECK, ale bez czekania."""

    def __init__(self, c, monkeypatch):
        self.c, self.t = c, 1000.0
        self.service = c.app.state.notices
        self.service.server.stems.read = lambda: {"state": "not_installed"}
        monkeypatch.setattr(notices.time, "time", lambda: 1_800_000_000 + self.t)

    def go(self, seconds):
        for _ in range(int(seconds // notices.CHECK)):
            for p in (*self.service.server._folders.values(), self.service.server.stems):
                p._at = None
            self.service.check(self.t)
            self.t += notices.CHECK

    def restart(self):
        self.service = self.c.app.state.notices = notices.NoticeService(self.c.app_settings.db_path, self.service.server)


@pytest.fixture()
def clock(admin, smtp, monkeypatch):
    assert admin.put(MAIL, json=settings(smtp)).status_code == 200 and admin.put(URL, json={"enabled": True}).status_code == 200
    return Clock(admin, monkeypatch)


@pytest.fixture()
def disk(monkeypatch):
    def free(n):
        monkeypatch.setattr(status.shutil, "disk_usage", lambda p: Usage(100 * GB, 100 * GB - n, n))
    return free


def subjects(smtp):
    from email import message_from_bytes, policy
    return [message_from_bytes(raw, policy=policy.default)["Subject"] for raw in smtp.got]


BAD, GOOD = "Melodex: problem z serwerem", "Melodex: problem rozwiązany"


# --- ustawienia -----------------------------------------------------------------------

def test_settings(admin, smtp):
    ola = make_user(admin)
    for method, path in (("GET", URL), ("PUT", URL), ("POST", f"{URL}/test")):
        assert ola.request(method, path, json={}).status_code == 403 and other(admin).request(method, path, json={}).status_code == 401
    assert admin.get(URL).json() == {"enabled": False, "recipients": [], "admins": ["szef@example.com"], "mail": False}
    assert admin.put(URL, json={"enabled": True}).status_code == 409 and admin.post(f"{URL}/test").status_code == 409
    admin.put(MAIL, json=settings(smtp))
    assert admin.put(URL, json={"enabled": True}).json()["enabled"] is True
    r = admin.put(URL, json={"recipients": [" Serwis@Example.com", "serwis@example.com", "dom@example.com"]}).json()
    assert (r["enabled"], r["recipients"], r["mail"]) == (True, ["serwis@example.com", "dom@example.com"], True)
    for bad in ({"recipients": ["bez-malpy"]}, {"recipients": ["a@example.com\nBcc: b@example.com"]}, {"recipients": "a@example.com"}, {"recipients": [f"a{i}@example.com" for i in range(11)]}, {"enabled": 1}):
        assert admin.put(URL, json=bad).status_code == 422, bad
    assert admin.post(f"{URL}/test").json() == {"to": ["serwis@example.com", "dom@example.com"]} and len(smtp.got) == 2
    assert "tajne-smtp" not in admin.get(URL).text + text_of(smtp.got[0])
    smtp.answers = {"RCPT": "550 nie ma takiej skrzynki"}
    r = admin.post(f"{URL}/test")
    assert r.status_code == 422 and "dom@example.com" in r.json()["detail"] and "tajne-smtp" not in r.text
    smtp.answers = {}
    assert admin.put(URL, json={"recipients": []}).json()["recipients"] == [] and admin.post(f"{URL}/test").json() == {"to": ["szef@example.com"]}


# --- kiedy wychodzi wiadomość ------------------------------------------------------------

def test_disk_problem_is_sent_once_and_called_off_once(clock, smtp, disk):
    clock.go(HOUR)
    assert smtp.got == []
    disk(100 * MB)
    clock.go(10 * MIN)
    assert smtp.got == []  # musi trwać
    clock.go(3 * HOUR)
    assert subjects(smtp) == [BAD]
    text = text_of(smtp.got[0])
    assert "Kończy się miejsce na dysku: wolne 100 MB" in text and "https://muzyka.example.com/#/settings/system" in text and "tajne-smtp" not in text
    disk(60 * GB)
    clock.go(25 * MIN)
    assert len(smtp.got) == 1
    clock.go(5 * HOUR)
    assert subjects(smtp) == [BAD, GOOD] and "Kończy się miejsce" in text_of(smtp.got[1])


def test_blinking_problem_does_not_flood(clock, smtp, disk):
    for i in range(48):  # doba: co kwadrans raz źle, raz dobrze
        disk(100 * MB if i % 2 else 60 * GB)
        clock.go(5 * MIN if i % 2 else 15 * MIN)
    assert smtp.got == []
    for _ in range(12):  # doba: godzina źle, godzina dobrze
        disk(100 * MB), clock.go(HOUR), disk(60 * GB), clock.go(HOUR)
    assert 2 <= len(smtp.got) <= 8 and subjects(smtp) == [BAD, GOOD] * (len(smtp.got) // 2)


def test_restart_repeats_nothing(clock, smtp, disk):
    disk(100 * MB)
    clock.go(HOUR)
    for _ in range(3):
        clock.restart()
        clock.go(HOUR)
    assert subjects(smtp) == [BAD]
    disk(60 * GB)
    clock.restart()
    clock.go(HOUR), clock.restart(), clock.go(HOUR)
    assert subjects(smtp) == [BAD, GOOD]


def test_missing_folder(clock, smtp, admin):
    music = admin.app_settings.default_music_dir
    clock.go(HOUR)
    shutil.move(music, music.with_name("gdzie-indziej"))
    clock.go(HOUR)
    assert subjects(smtp) == [BAD] and str(music) in " ".join(text_of(smtp.got[0]).split())
    shutil.move(music.with_name("gdzie-indziej"), music)
    clock.go(HOUR)
    assert subjects(smtp) == [BAD, GOOD]


def test_unknown_state_is_not_a_solution(clock, smtp, disk, monkeypatch):
    disk(100 * MB)
    clock.go(HOUR)
    monkeypatch.setattr(clock.service.server, "disk", lambda: None)
    clock.go(3 * HOUR)
    assert subjects(smtp) == [BAD]


def test_failed_update(clock, smtp):
    def result(state, message, at="2026-12-27T04:00:00Z"):
        update_api.APP.mkdir(exist_ok=True)
        (update_api.APP / "update-status.json").write_text(json.dumps({"state": state, "at": at, "message": message}), "utf-8")

    result("error", "Brak sieci, token=abc123tajny")
    clock.go(HOUR)
    assert subjects(smtp) == [BAD] and "aktualizacja Melodexa się nie udała" in text_of(smtp.got[0]) and "Brak sieci" in text_of(smtp.got[0])
    assert "abc123tajny" not in text_of(smtp.got[0])
    result("error", "Brak sieci", "2026-12-28T04:00:00Z")  # następna noc, ten sam problem
    clock.go(24 * HOUR)
    assert len(smtp.got) == 1
    result("ok", "Zaktualizowano")
    clock.go(HOUR)
    assert subjects(smtp) == [BAD, GOOD]


def test_mail_failure_is_retried_calmly(clock, smtp, disk):
    smtp.answers = {"DATA": "451 sprobuj pozniej"}
    disk(100 * MB)
    clock.go(2 * HOUR)
    tries = sum(c.startswith("DATA") for c in smtp.commands)
    assert 3 <= tries <= 5 and smtp.got == []
    smtp.answers = {}
    clock.go(HOUR)
    assert subjects(smtp) == [BAD]


def test_every_admin_gets_it_and_one_bad_address_does_not_repeat_the_rest(clock, smtp, admin, disk):
    make_user(admin, role="admin")
    make_user(admin, {**OLA, "email": "zwykla@example.com"})
    disk(100 * MB)
    clock.go(HOUR)
    to = [c for c in smtp.commands if c.startswith("RCPT")]
    assert to == ["RCPT TO:<szef@example.com>", "RCPT TO:<ola@example.com>"]
    admin.put(URL, json={"recipients": ["zle@", "dobry@example.com"]})  # odrzucone, zostają administratorzy
    assert len(smtp.got) == 2


def test_switched_off_does_nothing(clock, smtp, admin, disk, monkeypatch):
    asked = []
    real = clock.service.server.serious
    monkeypatch.setattr(clock.service.server, "serious", lambda conn: (asked.append(1), real(conn))[1])
    admin.put(URL, json={"enabled": False})
    disk(100 * MB)
    clock.go(3 * HOUR)
    assert not asked and smtp.got == []
    admin.put(URL, json={"enabled": True}), admin.delete(MAIL)
    clock.go(3 * HOUR)
    assert not asked and smtp.got == [] and me(admin)["server_alert"] is True
    admin.put(MAIL, json=settings(smtp))
    clock.go(HOUR)
    assert subjects(smtp) == [BAD]


def test_full_disk_that_refuses_the_database_does_not_repeat(clock, smtp, disk, monkeypatch):
    import sqlite3
    real = notices.db.set_setting

    def refuse(conn, key, value):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(notices.db, "set_setting", refuse)
    disk(100 * MB)
    for _ in range(12):
        try:
            clock.go(5 * MIN)
        except sqlite3.OperationalError:
            clock.t += notices.CHECK
    monkeypatch.setattr(notices.db, "set_setting", real)
    clock.go(HOUR)
    assert subjects(smtp) == [BAD] and query(clock.c, "SELECT 1 FROM settings WHERE key = 'notices_state'")
