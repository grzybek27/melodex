"""E-mail z nowościami: zapis i wypisanie, terminy, treść, nikt dwa razy, odporność na błędy poczty. Poczta to zawsze atrapa SMTP."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from email import message_from_bytes, policy

import pytest

from melodex import access, digest, mail
from test_accounts import ADMIN, OLA, accounts, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_panel import EWA, add_tracks, run
from test_social import settings, smtp  # noqa: F401 — fixtures

URL, SET, MAIL = "/api/me/digest", "/api/settings/digest", "/api/settings/mail"
FRIDAY = datetime(2027, 1, 1, 17)  # piątek i pierwszy piątek miesiąca


class Clock:
    def __init__(self, c, monkeypatch):
        self.c, self.now, self.mono = c, FRIDAY - timedelta(days=3), 1000.0
        monkeypatch.setattr(access, "now", lambda: self.now)
        monkeypatch.setattr(digest, "monotonic", lambda: self.mono)
        self.restart()

    def restart(self):
        self.service = self.c.app.state.digest = digest.DigestService(self.c.app_settings.db_path)
        self.service.pause = 0

    def at(self, when):
        self.now = when
        self.service.check()

    def later(self, seconds):
        self.mono += seconds
        self.service.check()


@pytest.fixture()
def clock(admin, smtp, monkeypatch):
    run(admin, "DELETE FROM tracks")
    c = Clock(admin, monkeypatch)
    assert admin.put(MAIL, json=settings(smtp)).status_code == 200 and admin.put(SET, json={"enabled": True}).status_code == 200
    return c


def sub(c, every="week", status=200):
    r = c.put(URL, json={"every": every})
    assert r.status_code == status, r.text
    return r.json()


def fresh(c, *songs):
    """Utwory dodane po ostatniej wysyłce."""
    ids = add_tracks(c, [(s, a, g, 0) for s, a, g in songs])
    run(c, "UPDATE tracks SET added_at = ? WHERE id >= ?", accounts.utcnow(), ids[0])
    run(c, "UPDATE digest_subs SET since = '2020-01-01T00:00:00Z'")
    return ids


def got(smtp) -> list:
    return [message_from_bytes(raw, policy=policy.default) for raw in smtp.got]


def to(smtp) -> list[str]:
    return [m["To"].addresses[0].addr_spec for m in got(smtp)]


def text(m, kind="plain") -> str:
    return m.get_body((kind,)).get_content()


# --- zapis --------------------------------------------------------------------------

def test_nobody_by_default_and_subscribing(admin, ola, smtp, clock):
    assert ola.get(URL).json() == {"offered": True, "every": None, "next": None} and "digest" in me(ola)["features"]
    assert sub(ola)["next"] == "2027-01-01T17:00" and sub(ola, "month")["next"] == "2027-01-01T17:00"
    s = admin.get(SET).json()
    assert s["subscribers"] == {"week": 0, "month": 1} and s["state"] is None and OLA["email"] not in admin.get(SET).text
    assert set(s) == {"enabled", "weekday", "hour", "count", "intro", "mail", "subscribers", "state", "next"}
    assert other(admin).get(URL).status_code == 401
    for bad in ({}, {"every": "day"}, {"every": "week", "x": 1}):
        assert ola.put(URL, json=bad).status_code == 422
    assert sub(ola, None)["every"] is None and admin.get(SET).json()["subscribers"] == {"week": 0, "month": 0}


def test_one_click_unsubscribe(admin, ola, smtp, clock):
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    sub(ola)
    run(admin, "UPDATE digest_subs SET since = '2020-01-01T00:00:00Z'")
    clock.at(FRIDAY)
    m = got(smtp)[0]
    link = re.fullmatch(r"<https://muzyka\.example\.com(/api/digest/unsubscribe/([\w-]+))>", m["List-Unsubscribe"])
    assert m["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click" and f"https://muzyka.example.com/#/unsubscribe/{link[2]}" in text(m)
    guest = other(admin)
    r = guest.get(link[1], follow_redirects=False)  # skaner poczty otwiera link: nic się nie zmienia
    assert r.status_code == 303 and r.headers["location"] == f"../../../#/unsubscribe/{link[2]}" and ola.get(URL).json()["every"] == "week"
    assert guest.post(link[1], data={"List-Unsubscribe": "One-Click"}).status_code == 204 and ola.get(URL).json()["every"] is None
    assert guest.post(link[1]).status_code == 204 and guest.post("/api/digest/unsubscribe/zmyslony").status_code == 404
    sub(ola)  # ponowny zapis: link ze starej wiadomości dalej wypisuje
    assert guest.post(link[1]).status_code == 204 and ola.get(URL).json()["every"] is None


def test_off_means_off(admin, ola, smtp, clock):
    sub(ola)
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    admin.put(SET, json={"enabled": False})
    assert "digest" not in me(ola)["features"] and ola.get(URL).json() == {"offered": False, "every": "week", "next": None}
    clock.at(FRIDAY)
    assert smtp.got == []
    sub(ola, "month", 409)
    assert sub(ola, None)["every"] is None  # wypisać się można zawsze
    admin.put(SET, json={"enabled": True})
    sub(ola)
    admin.put(MAIL, json=settings(smtp, enabled=False))
    assert "digest" not in me(ola)["features"] and admin.get(SET).json()["mail"] is False
    clock.at(FRIDAY + timedelta(days=7))
    assert smtp.got == [] and admin.put(SET, json={"enabled": True}).status_code == 409


# --- terminy ------------------------------------------------------------------------

def test_slots():
    cfg = {"weekday": 4, "hour": 17}
    at = lambda *a: datetime(2027, *a)  # noqa: E731
    assert digest.last_slot(cfg, "week", at(1, 1, 16, 59)) == datetime(2026, 12, 25, 17) and digest.last_slot(cfg, "week", at(1, 1, 17)) == at(1, 1, 17)
    assert digest.last_slot(cfg, "month", at(1, 29, 18)) == at(1, 1, 17) and digest.last_slot(cfg, "month", at(2, 5, 17)) == at(2, 5, 17)
    assert digest.next_slot(cfg, "week", at(1, 1, 17)) == at(1, 8, 17) and digest.next_slot(cfg, "month", at(1, 1, 17)) == at(2, 5, 17)
    assert digest.next_slot(cfg, "month", at(1, 1, 9)) == at(1, 1, 17)


def test_once_per_slot_also_after_restart(admin, ola, smtp, clock):
    ewa = make_user(admin, EWA)
    sub(ola), sub(ewa, "month")
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    clock.at(FRIDAY - timedelta(minutes=1))
    assert smtp.got == []
    clock.at(FRIDAY)
    clock.restart()
    clock.at(FRIDAY + timedelta(hours=2))
    assert sorted(to(smtp)) == [EWA["email"], OLA["email"]]
    s = admin.get(SET).json()["state"]
    assert {k: s[k] for k in ("slot", "sent", "empty", "failed", "waiting", "error")} == {"slot": "2027-01-01T17:00", "sent": 2, "empty": 0, "failed": 0, "waiting": 0, "error": None}
    sub(ewa, "week")  # zmiana częstotliwości nie daje drugiej wiadomości w tym samym terminie
    clock.at(FRIDAY + timedelta(hours=3))
    assert len(smtp.got) == 2
    fresh(admin, ("Druga", "Kapela", "Rock"))
    sub(ewa, "month")
    clock.at(FRIDAY + timedelta(days=7))
    assert to(smtp)[2:] == [OLA["email"]]


def test_missed_and_changed_time(admin, ola, smtp, clock):
    sub(ola)
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    clock.at(FRIDAY + timedelta(hours=25))  # serwer stał ponad dobę: termin przepada
    assert smtp.got == []
    clock.now = FRIDAY + timedelta(days=2)
    admin.put(SET, json={"weekday": clock.now.weekday(), "hour": 9})  # dziś o 9 już było
    clock.service.check()
    assert smtp.got == []
    admin.put(SET, json={"count": 5})  # inne pola nie przesuwają terminu
    clock.at(clock.now + timedelta(days=7))
    assert len(smtp.got) == 1


# --- treść --------------------------------------------------------------------------

def test_content(admin, ola, smtp, clock):
    add_tracks(admin, [("Stara", "Kapela", "Rock", 0)])
    ola.put("/api/me/following", params={"artist": "Kapela"})
    sub(ola)
    ids = fresh(admin, ("Nowa & <b>", "Kapela", "Disco"), ("Taniec", "Ktoś", "Disco"), ("Inna", "Ktoś", "Other"))
    assert ola.put("/api/me/prefs", json={"genres": ["Disco"]}).status_code == 200
    admin.put(SET, json={"intro": "Hej!\n\nMiłego   słuchania <3"})
    clock.at(FRIDAY)
    m = got(smtp)[0]
    plain, html = text(m), text(m, "html")
    assert m["Subject"] == "Melodex: 3 nowe utwory" and m["To"].addresses[0].addr_spec == OLA["email"]
    order = [plain.index(x) for x in ("Miłego słuchania <3", "Mamy 3 nowe utwory.", "OD OBSERWOWANYCH", "Nowa & <b>", "GATUNEK: DISCO", "Taniec", "INNE NOWE", "Inna")]
    assert order == sorted(order) and plain.count("Nowa & <b>") == 1 and "Stara" not in plain + html
    assert "Nowa &amp; &lt;b&gt;" in html and "słuchania &lt;3" in html and "<b><b>" not in html
    assert f"https://muzyka.example.com/#/t/{ids[0]}" in plain
    assert "<img" not in html and "http-equiv" not in html and set(re.findall(r'(?:src|href)="(https?://[^/"]+)', html)) == {"https://muzyka.example.com"}


def test_premiere_at_the_hour_of_the_mail(admin, ola, smtp, clock):
    """Wątek premier sprawdza co kilkanaście sekund, więc wysyłka o tej samej godzinie sama otwiera to, czego chwila minęła."""
    sub(ola)
    _, premiere, secret = fresh(admin, ("Dawna", "Kapela", "Disco"), ("Premierowa", "Kapela", "Disco"), ("Tajna", "Kapela", "Disco"))
    run(admin, "INSERT INTO hidden_tracks(track_id, until, at, fresh) VALUES(?, '2026-01-01T17:00:00Z', '2026-01-01T00:00:00Z', 2), (?, NULL, '2026-01-01T00:00:00Z', 2)", premiere, secret)
    clock.at(FRIDAY)
    plain = text(got(smtp)[0])
    assert "Premierowa" in plain and "Dawna" in plain and "Tajna" not in plain


def test_each_gets_news_only_from_own_tracks(admin, ola, smtp, clock):
    """Utwór tylko dla grupy trafia do listu jej członka i do nikogo więcej, bez względu na kolejność wysyłki."""
    ewa = make_user(admin, EWA)
    sub(ola), sub(ewa)
    for member, stranger in ((ola, ewa), (ewa, ola)):
        smtp.got.clear()
        both, only = fresh(admin, ("Dla Wszystkich", "Ala", "Pop"), ("Tylko Dla Grupy", "Bob", "Pop"))
        group = admin.post("/api/settings/groups", json={"name": f"Grupa {member.user['id']}"}).json()["items"][-1]["id"]
        assert admin.patch(f"/api/users/{member.user['id']}", json={"group_id": group}).status_code == 200
        assert admin.post("/api/visibility", json={"ids": [only], "state": "groups", "groups": [group]}).status_code == 200
        clock.at(clock.now + timedelta(days=7) if clock.now >= FRIDAY else FRIDAY)
        letters = {m["To"].addresses[0].addr_spec: text(m) for m in got(smtp)}
        assert len(letters) == 2 and all("Dla Wszystkich" in x for x in letters.values())
        assert {who for who, x in letters.items() if "Tylko Dla Grupy" in x} == {member.user["email"]}
        run(admin, "DELETE FROM tracks")


def test_without_site_address_there_are_no_links():
    news = {"total": 5, "parts": [("Nowe w sklepie", [{"id": 1, "title": "Raz", "artist": None}])]}
    m = digest.message(news, name="Ola", shop="Sklep", color="#ffee00", intro="", site="", token="abc")
    assert "http" not in m["text"] and "<a " not in m["html"] and m["headers"] == {} and "- Raz\n" in m["text"] and "Mamy 5 nowych utworów." in m["text"]
    assert "List-Unsubscribe-Post" not in digest.message(news, name="Ola", shop="Sklep", color=None, intro="", site="http://muzyka.lan", token="abc")["headers"]


def test_nothing_new_blocked_and_deleted(admin, ola, smtp, clock):
    ewa = make_user(admin, EWA)
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    sub(ola), sub(ewa)
    run(admin, "UPDATE tracks SET added_at = '2020-01-01T00:00:00Z'")
    clock.at(FRIDAY)
    assert smtp.got == [] and admin.get(SET).json()["state"]["empty"] == 2
    fresh(admin, ("Druga", "Kapela", "Rock"))
    admin.patch(f"/api/users/{me(ewa)['user']['id']}", json={"blocked": True})
    assert admin.get(SET).json()["subscribers"]["week"] == 1
    clock.at(FRIDAY + timedelta(days=7))
    assert to(smtp) == [OLA["email"]]
    admin.delete(f"/api/users/{me(ola)['user']['id']}")
    assert query(admin, "SELECT COUNT(*) FROM digest_subs")[0][0] == 1


# --- błędy poczty -------------------------------------------------------------------

@pytest.fixture()
def three(admin, ola, clock):
    users = [ola, make_user(admin, EWA), make_user(admin, {**EWA, "email": "jan@example.com"})]
    for u in users:
        sub(u)
    fresh(admin, ("Nowa", "Kapela", "Rock"))
    return users


def test_one_bad_address_does_not_stop_the_rest(admin, three, smtp, clock, monkeypatch):
    real, calls = mail.send, []

    def send(cfg, address, *a, **kw):
        calls.append(address)
        if address == EWA["email"]:
            raise mail.MailError("Serwer poczty odrzucił adres odbiorcy: 550", person=True)
        real(cfg, address, *a, **kw)
    monkeypatch.setattr(digest.mail, "send", send)
    clock.at(FRIDAY)
    assert sorted(to(smtp)) == ["jan@example.com", OLA["email"]] and calls.count(EWA["email"]) == 1
    assert admin.get(SET).json()["state"]["waiting"] == 1
    for _ in range(4):
        clock.later(digest.AGAIN + 1)
    s = admin.get(SET).json()["state"]
    assert calls.count(EWA["email"]) == digest.TRIES and (s["sent"], s["failed"], s["waiting"]) == (2, 1, 0) and "550" in s["error"]


def test_dead_mail_server_waits_and_then_sends(admin, three, smtp, clock):
    smtp.answers = {"AUTH": "535 nie"}
    clock.at(FRIDAY)
    s = admin.get(SET).json()["state"]
    assert smtp.got == [] and s["waiting"] == 3 and s["failed"] == 0 and "hasło" in s["error"]
    smtp.answers = {}
    clock.later(60)
    assert smtp.got == []
    clock.later(digest.RETRY)
    assert len(smtp.got) == 3 and admin.get(SET).json()["state"]["sent"] == 3


def test_unsure_delivery_is_never_repeated(admin, three, smtp, clock, monkeypatch):
    monkeypatch.setattr(digest.mail, "send", lambda *a, **kw: (_ for _ in ()).throw(mail.MailError("zerwane", unsure=True)))
    clock.at(FRIDAY)
    monkeypatch.undo()
    monkeypatch.setattr(access, "now", lambda: FRIDAY + timedelta(hours=1))
    clock.restart()
    clock.service.check()
    assert smtp.got == [] and admin.get(SET).json()["state"]["failed"] == 3


def test_stopping_in_the_middle(admin, three, smtp, clock, monkeypatch):
    real = mail.send

    def send(*a, **kw):
        real(*a, **kw)
        clock.service.stop()
    monkeypatch.setattr(digest.mail, "send", send)
    clock.at(FRIDAY)
    assert len(smtp.got) == 1
    monkeypatch.setattr(digest.mail, "send", real)
    clock.restart()
    clock.at(FRIDAY)
    assert len(smtp.got) == 3 and len(set(to(smtp))) == 3 and admin.get(SET).json()["state"]["sent"] == 3


def test_connection_lost_after_handing_over(smtp):
    import smtplib
    cfg = {**mail.DEFAULTS, "host": "127.0.0.1", "port": smtp.server_address[1], "security": "none", "from_address": "a@example.com"}
    smtp.answers = {"RCPT": "550 nie ma"}
    with pytest.raises(mail.MailError) as e:
        mail.send(cfg, "b@example.com", "x", "y")
    assert (e.value.person, e.value.unsure) == (True, False)
    smtp.answers = {}
    with pytest.MonkeyPatch.context() as mp, pytest.raises(mail.MailError) as e:
        mp.setattr(smtplib.SMTP, "data", lambda self, msg: (_ for _ in ()).throw(smtplib.SMTPServerDisconnected()))
        mail.send(cfg, "b@example.com", "x", "y")
    assert (e.value.person, e.value.unsure) == (False, True)


# --- administrator --------------------------------------------------------------------

def test_admin_settings_preview_and_test(admin, ola, smtp, clock):
    for bad in ({"weekday": 7}, {"hour": 24}, {"count": 2}, {"count": 21}, {"enabled": 1}, {"intro": "x" * 501}, {"intro": "a\u202eb"}, {"since": "x"}, {"hour": True}):
        assert admin.put(SET, json=bad).status_code == 422, bad
    assert admin.get(f"{SET}/preview").json()["empty"] is True and admin.post(f"{SET}/test").status_code == 409
    add_tracks(admin, [("Nowa", "Kapela", "Rock", 0)])
    run(admin, "UPDATE tracks SET added_at = ?", accounts.utcnow())
    p = admin.get(f"{SET}/preview").json()
    assert set(p) == {"subject", "text", "html", "recent", "empty"} and "Nowa" in p["html"] and p["recent"] and not p["empty"]
    run(admin, "UPDATE tracks SET added_at = '2020-01-01T00:00:00Z'")
    assert admin.get(f"{SET}/preview").json()["recent"] is False and "Nowa" in admin.get(f"{SET}/preview").json()["text"]
    assert admin.post(f"{SET}/test").json() == {"to": ADMIN["email"]} and to(smtp) == [ADMIN["email"]] and got(smtp)[0]["List-Unsubscribe"] is None
    assert ola.get(f"{SET}/preview").status_code == ola.post(f"{SET}/test").status_code == 403
    assert query(admin, "SELECT COUNT(*) FROM digest_subs")[0][0] == 0
