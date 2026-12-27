"""Społeczność i poczta (etap 4): oceny, komentarze, zgłoszenia, SMTP, „Nie pamiętam hasła”."""
from __future__ import annotations

import re
import socketserver
import threading
import time

import pytest

from melodex import db, mail
from test_accounts import ADMIN, OLA, admin, make_user, me, other, query, sign_in  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_lists import add, ids, new_list, ola  # noqa: F401 — fixtures
from test_panel import EWA, run
from test_share import block, share


@pytest.fixture()
def ewa(admin):
    return make_user(admin, EWA)


# --- oceny -----------------------------------------------------------------------------

def test_ratings(admin, ola, ewa, ids):
    url = f"/api/tracks/{ids[0]}/rating"
    rating = lambda i=ids[0]: admin.get(f"/api/tracks/{i}").json()["rating"]  # noqa: E731
    assert rating() is None
    assert ola.put(url, json={"value": 5}).json() == {"average": 5.0, "count": 1}
    assert ola.put(url, json={"value": 4}).json() == {"average": 4.0, "count": 1}  # jedna na użytkownika
    ewa.put(url, json={"value": 5})
    assert admin.put(url, json={"value": 5}).json() == {"average": 4.67, "count": 3} == rating()
    assert ola.get("/api/me/library").json()["ratings"] == {str(ids[0]): 4}
    assert ola.delete(url).json() == {"average": 5.0, "count": 2} == ola.delete(url).json()
    for bad in (0, 6, None, "x", 2.5):
        assert ola.put(url, json={"value": bad}).status_code == 422
    assert ola.put("/api/tracks/99999/rating", json={"value": 3}).status_code == 404 and other(admin).put(url, json={"value": 3}).status_code == 401
    assert admin.delete(f"/api/users/{ewa.user['id']}").status_code == 204 and rating() == {"average": 5.0, "count": 1}  # kaskada też przelicza
    assert admin.delete(url).json() == {"average": None, "count": 0} and rating() is None


def test_sort_by_rating(admin, ola, ewa, ids):
    a, b, c, d = ids[:4]
    ola.put(f"/api/tracks/{a}/rating", json={"value": 5})
    for who in (admin, ola, ewa):
        who.put(f"/api/tracks/{b}/rating", json={"value": 5})
    ola.put(f"/api/tracks/{c}/rating", json={"value": 1})
    order = lambda o: [t["id"] for t in tracks(admin, sort="rating", order=o)["items"]]  # noqa: E731
    assert order("desc") == [b, a, c, d] and order("asc") == [c, a, b, d]


def test_rating_returns_with_the_file(admin, ola, ids):
    ola.put(f"/api/tracks/{ids[0]}/rating", json={"value": 4})
    path = query(admin, "SELECT path FROM tracks WHERE id = ?", ids[0])[0][0]
    with open(path, "rb") as f:
        data = f.read()
    import os
    os.remove(path)
    admin.app.state.scanner.scan_blocking()
    assert admin.get(f"/api/tracks/{ids[0]}").status_code == 404
    with open(path, "wb") as f:
        f.write(data)
    admin.app.state.scanner.scan_blocking()
    assert admin.get(f"/api/tracks/{ids[0]}").json()["rating"] == {"average": 4.0, "count": 1}


# --- komentarze -------------------------------------------------------------------------

def say(c, url, text="fajne"):
    r = c.post(url, json={"text": text})
    assert r.status_code == 201, r.text
    return r.json()


def test_track_comments(admin, ola, ewa, ids):
    url, guest = f"/api/tracks/{ids[0]}/comments", other(admin)
    assert guest.get(url).json() == {"total": 0, "items": []}
    first = say(ola, url, "  <b>Super</b>\r\n\r\n\r\n\r\nutwór 👩‍🎤  ")
    assert set(first) == {"id", "author", "text", "created_at", "can_delete", "reported"} and first["text"] == "<b>Super</b>\n\nutwór 👩‍🎤"
    assert first["author"] == {"id": ola.user["id"], "name": "Ola", "avatar_url": None} and first["can_delete"] is True
    second = say(ewa, url)
    got = guest.get(url).json()
    assert got["total"] == 2 and [c["id"] for c in got["items"]] == [second["id"], first["id"]]
    assert "@" not in str(got) and not any(c["can_delete"] for c in got["items"])
    assert [c["can_delete"] for c in ola.get(url).json()["items"]] == [False, True]
    assert all(c["can_delete"] for c in admin.get(url).json()["items"])
    assert [c["id"] for c in guest.get(url, params={"limit": 1, "offset": 1}).json()["items"]] == [first["id"]]
    for bad in ("", " \n ", "x" * 1001, "a\u202eb", "a\x00b"):
        assert ola.post(url, json={"text": bad}).status_code == 422
    assert guest.post(url, json={"text": "x"}).status_code == 401 and ola.post("/api/tracks/99999/comments", json={"text": "x"}).status_code == 404
    drop = lambda c, i: c.delete(f"/api/comments/{i}").status_code  # noqa: E731
    assert drop(ewa, first["id"]) == 403 and drop(ola, first["id"]) == 204 and drop(ola, first["id"]) == 404 and drop(admin, second["id"]) == 204


def test_comment_limits(ola, ewa, ids, monkeypatch):
    url = f"/api/tracks/{ids[0]}/comments"
    for n in range(5):
        say(ola, url, str(n))
    assert ola.post(url, json={"text": "x"}).status_code == 429
    say(ewa, url)  # limit jest na konto
    monkeypatch.setattr("melodex.social.MAX_COMMENTS", 1)
    assert ewa.post(url, json={"text": "x"}).status_code == 422


def test_list_comments(admin, ola, ewa, ids):
    lst = new_list(ola)
    token = share(ola, lst, "public")["share_token"]
    assert ola.get(f"/api/lists/{lst['id']}").json()["share_token"] == token
    url = f"/api/shared/{token}/comments"
    c = say(ewa, url)
    assert ola.get(url).json()["items"][0]["can_delete"] is True  # właściciel listy moderuje swoją listę
    share(ola, lst, "link")
    assert ola.get(f"/api/lists/{lst['id']}").json()["share_token"] is None
    assert ola.get(url).status_code == 404 and ewa.post(url, json={"text": "x"}).status_code == 404
    assert admin.post(f"/api/comments/{c['id']}/report").status_code == 404
    assert ola.delete(f"/api/comments/{c['id']}").status_code == 204
    share(ola, lst, "public")
    say(ewa, url)
    ola.delete(f"/api/lists/{lst['id']}")
    assert not query(admin, "SELECT 1 FROM comments")


def test_reports(admin, ola, ewa, ids):
    lst = new_list(ola, "Imprezowa")
    token = share(ola, lst, "public")["share_token"]
    a, b = say(ola, f"/api/tracks/{ids[0]}/comments", "a"), say(ola, f"/api/shared/{token}/comments", "b")
    report = lambda c, x: c.post(f"/api/comments/{x['id']}/report").status_code  # noqa: E731
    assert report(ewa, a) == report(ewa, a) == report(ewa, b) == report(admin, b) == 204 and report(other(admin), a) == 401
    assert ewa.get(f"/api/tracks/{ids[0]}/comments").json()["items"][0]["reported"] is True  # nadal widoczny
    assert ola.get(f"/api/tracks/{ids[0]}/comments").json()["items"][0]["reported"] is False
    got = admin.get("/api/comments/reported").json()
    title = admin.get(f"/api/tracks/{ids[0]}").json()["title"]
    assert got["total"] == 2 and [(c["id"], c["reports"], c["target"]) for c in got["items"]] == [
        (b["id"], 2, {"kind": "list", "id": lst["id"], "name": "Imprezowa", "share_token": token}),
        (a["id"], 1, {"kind": "track", "id": ids[0], "name": title})]
    assert admin.post(f"/api/comments/{b['id']}/dismiss").status_code == 204 and admin.get("/api/comments/reported").json()["total"] == 1
    block(admin, ola)
    assert admin.get(f"/api/tracks/{ids[0]}/comments").json() == {"total": 0, "items": []}
    assert admin.get("/api/comments/reported").json() == {"total": 0, "items": []}
    block(admin, ola, False)
    assert admin.get(f"/api/tracks/{ids[0]}/comments").json()["total"] == 1


def test_comments_switch(admin, ola, ids):
    url, settings = f"/api/tracks/{ids[0]}/comments", "/api/settings/accounts"
    c = say(ola, url)
    assert admin.get(settings).json().items() >= {"registration": True, "comments": True, "requests": True}.items()
    assert admin.put(settings, json={"comments": False}).json().items() >= {"registration": True, "comments": False, "requests": True}.items()
    assert admin.put(settings, json={"registration": False}).json().items() >= {"registration": False, "comments": False, "requests": True}.items()
    assert "comments" not in me(ola)["features"] and ola.get(url).status_code == ola.post(url, json={"text": "x"}).status_code == 403
    assert admin.delete(f"/api/comments/{c['id']}").status_code == 204  # sprzątać można nadal
    assert admin.put(settings, json={"comments": "nie"}).status_code == 422


# --- poczta -----------------------------------------------------------------------------

class Smtp(socketserver.ThreadingTCPServer):
    """Mały serwer SMTP: zapisuje, co dostał. `answers` podmienia odpowiedź na polecenie."""
    allow_reuse_address = daemon_threads = True

    def __init__(self):
        self.got, self.commands, self.answers = [], [], {}
        super().__init__(("127.0.0.1", 0), SmtpHandler)


class SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self):
        S, put = self.server, lambda s: self.wfile.write(s.encode() + b"\r\n")
        put("220 test")
        while line := self.rfile.readline().decode().strip():
            word, _, rest = line.partition(" ")
            word = word.upper()
            S.commands.append(f"{word} {rest}".replace(" to:", " TO:").replace(" from:", " FROM:"))
            if word in S.answers:
                put(S.answers[word])
            elif word == "EHLO":
                put("250-test\r\n250 AUTH PLAIN")
            elif word == "AUTH":
                put("235 ok")
            elif word == "DATA":
                put("354 dawaj")
                body = b""
                while not body.endswith(b"\r\n.\r\n"):
                    body += self.rfile.readline()
                S.got.append(body)
                put("250 ok")
            elif word == "QUIT":
                put("221 pa")
                return
            else:
                put("250 ok")


@pytest.fixture()
def smtp():
    with Smtp() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


def settings(smtp, **changes):
    return {"enabled": True, "host": "127.0.0.1", "port": smtp.server_address[1], "security": "none", "username": "poczta", "password": "tajne-smtp",
            "from_address": "melodex@example.com", "site_url": "https://muzyka.example.com/", **changes}


def text_of(raw: bytes) -> str:
    from email import message_from_bytes, policy
    return message_from_bytes(raw, policy=policy.default).get_content()


def drained(app):
    """Czeka, aż wątek poczty zrobi wszystko, co było w kolejce."""
    app.state.mail._pool.submit(lambda: None).result(30)


URL = "/api/settings/mail"


def test_mail_settings(admin, ola, smtp):
    empty = {"enabled": False, "host": "", "port": 587, "security": "starttls", "username": "", "from_address": "", "site_url": "", "has_password": False}
    assert admin.get(URL).json() == empty and ola.get(URL).status_code == 403
    assert admin.post(f"{URL}/test").status_code == 422
    r = admin.put(URL, json=settings(smtp))
    assert r.status_code == 200 and r.json()["has_password"] is True and r.json()["site_url"] == "https://muzyka.example.com"
    assert set(r.json()) == set(empty) and "tajne" not in r.text + admin.get(URL).text
    keep = {k: v for k, v in settings(smtp).items() if k != "password"}
    assert admin.put(URL, json={**keep, "from_address": "inny@example.com"}).json()["has_password"] is True
    for change in ({"host": "zly.example.com"}, {"port": 25}, {"username": "ktos"}):
        assert admin.put(URL, json={**keep, **change}).status_code == 422, change
    for bad in ({"host": ""}, {"host": "a b"}, {"host": "http://x"}, {"port": 0}, {"port": "25"}, {"port": True}, {"security": "ssl"}, {"enabled": 1},
                {"from_address": "x"}, {"from_address": "a@b.pl\r\nBcc: c@d.pl"}, {"site_url": "javascript:alert(1)"}, {"site_url": "https://a:b@c.pl"},
                {"site_url": "https://c.pl/?x=1"}, {"site_url": "https://c.pl/#x"}, {"site_url": ""}, {"password": 5}, {"password": "p" * 513}):
        r = admin.put(URL, json={**settings(smtp), **bad})
        assert r.status_code == 422 and isinstance(r.json()["detail"], str) and "tajne-smtp" not in r.text, bad
    assert admin.put(URL, json=None).status_code == 422
    assert me(ola)["mail"] is True
    assert admin.put(URL, json={**keep, "enabled": False}).status_code == 200 and me(ola)["mail"] is False
    assert admin.delete(URL).json() == empty and "tajne-smtp" not in str([tuple(r) for r in query(admin, "SELECT * FROM settings")])


def test_test_message(admin, smtp):
    admin.put(URL, json=settings(smtp, enabled=False))  # próba przed włączeniem
    assert admin.post(f"{URL}/test").json() == {"to": ADMIN["email"]}
    assert "https://muzyka.example.com" in text_of(smtp.got[0]) and "RCPT TO:<szef@example.com>" in smtp.commands
    for word, answer, expected in (("AUTH", "535 nie", "hasło"), ("RCPT", "550 nie ma takiego", "550 nie ma takiego"), ("MAIL", "553 nie wolno", "553")):
        smtp.answers = {word: answer}
        r = admin.post(f"{URL}/test")
        assert r.status_code == 422 and expected in r.json()["detail"] and "tajne-smtp" not in r.text
    smtp.answers = {}
    admin.put(URL, json=settings(smtp, security="starttls"))  # serwer nie zna STARTTLS: hasło nie może wyjść jawnie
    before = len([c for c in smtp.commands if c.startswith("AUTH")])
    assert admin.post(f"{URL}/test").status_code == 422 and len([c for c in smtp.commands if c.startswith("AUTH")]) == before
    smtp.shutdown()
    smtp.server_close()
    admin.put(URL, json=settings(smtp, port=1))
    assert admin.post(f"{URL}/test").status_code == 422


def test_forgot_password(admin, ola, smtp):
    ask = lambda email, c=None: (c or other(admin)).post("/api/auth/forgot", json={"email": email})  # noqa: E731
    assert ask(OLA["email"]).status_code == 409
    admin.put(URL, json=settings(smtp))
    r = other(admin).post("/api/auth/forgot", json={"email": OLA["email"]}, headers={"Host": "zly.example.com"})
    unknown = ask("nikt@example.com")
    assert (r.status_code, r.content) == (unknown.status_code, unknown.content) == (202, b"")
    drained(admin.app)
    assert len(smtp.got) == 1 and [c for c in smtp.commands if c.startswith("RCPT")] == ["RCPT TO:<ola@example.com>"]
    text = text_of(smtp.got[0])
    token = re.search(r"https://muzyka\.example\.com/#/reset/(\S+)", text)[1]
    assert "zly.example.com" not in text
    left = query(admin, "SELECT expires_at FROM password_resets")[0][0] - time.time()
    assert 3500 < left <= 3600
    assert other(admin).post("/api/auth/reset", json={"token": token, "new_password": "calkiem-nowe"}).status_code == 204
    assert sign_in(other(admin), {**OLA, "password": "calkiem-nowe"}).status_code == 200


def test_forgot_limits(admin, ola, smtp):
    admin.put(URL, json=settings(smtp))
    limiter = admin.app.state.forgot_limiter
    codes = [ola.post("/api/auth/forgot", json={"email": OLA["email"]}).status_code for _ in range(6)]
    drained(admin.app)
    assert codes == [202] * 5 + [429] and len(smtp.got) == 3  # jedna skrzynka dostaje najwyżej 3 na godzinę
    limiter.reset("testclient")
    ewa = make_user(admin, EWA)
    block(admin, ewa)
    ola.post("/api/auth/forgot", json={"email": EWA["email"]})
    drained(admin.app)
    assert len(smtp.got) == 3


def test_forgot_never_waits_for_the_mail_server(admin, ola, smtp, monkeypatch):
    admin.put(URL, json=settings(smtp))
    gate = threading.Event()
    monkeypatch.setattr(mail, "send", lambda *a: gate.wait(30))
    started = time.monotonic()
    assert ola.post("/api/auth/forgot", json={"email": OLA["email"]}).status_code == 202 and time.monotonic() - started < 5
    gate.set()
    drained(admin.app)


def test_one_recipient_only(smtp):
    cfg = settings(smtp)
    with pytest.raises(mail.MailError):
        mail.send(cfg, "a@example.com,b@example.com", "x", "x")
    assert not smtp.got
