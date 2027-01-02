"""Podgląd linku /u/{id}: co widzi komunikator, próby wstrzyknięcia, okładki, adres sklepu, wyłącznik i linki donikąd."""
from __future__ import annotations

import io
import os
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import pytest
from PIL import Image

from melodex import db, link_preview, mail
from melodex.main import get_conn
from test_accounts import ADMIN, admin, me, other  # noqa: F401 — fixtures
from test_api import by_title, client, library  # noqa: F401 — fixtures
from test_brand import EVIL, WEB, needs_web, opened, picture, site  # noqa: F401 — fixtures
from test_lists import ola  # noqa: F401 — fixtures
from test_users import execute

URL = "/api/settings/link-preview"
PUBLIC = {"host": "muzyka.example.com", "x-forwarded-proto": "https"}


class Page(HTMLParser):
    def __init__(self, text: str):
        super().__init__()
        self.tags, self.meta, self.links, self.text = [], {}, [], ""
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append(tag)
        if tag == "meta":
            self.meta[a.get("property") or a.get("name") or a.get("http-equiv") or "charset"] = a.get("content")
        if tag == "a":
            self.links.append(a["href"])

    def handle_data(self, data):
        self.text += data


def opens(c, track_id, headers=PUBLIC) -> Page:
    r = c.get(f"/u/{track_id}", headers=headers, follow_redirects=False)
    assert r.status_code == 200 and r.headers["content-type"] == "text/html; charset=utf-8", r.text
    assert r.headers["cache-control"] == "no-store" and "script-src 'none'" in r.headers["content-security-policy"]
    return Page(r.text)


def leads(c, track_id) -> str:
    """Dokąd prowadzi link bez podglądu."""
    r = c.get(f"/u/{track_id}", headers=PUBLIC, follow_redirects=False)
    assert r.status_code == 303 and r.content == b"" and r.headers["cache-control"] == "no-store", r.text
    return r.headers["location"]


def save(c, key, value):
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        db.set_setting(conn, key, value)


def new_cover(c, track_id, data: bytes):
    """Okładka obok pliku; utwór bez wbudowanej bierze ją przy następnym odczycie."""
    with db.closing(db.connect(c.app_settings.db_path)) as conn:
        path = conn.execute("SELECT path FROM tracks WHERE id = ?", (track_id,)).fetchone()["path"]
        conn.execute("UPDATE tracks SET has_cover = 1 WHERE id = ?", (track_id,))
    (Path(path).parent / "cover.jpg").write_bytes(data)
    for old in c.app_settings.cover_cache.iterdir():
        old.unlink()


def test_messenger_sees_cover_title_and_artist(client):
    t = by_title(client, "Życie Nie Rozpieszcza")
    page, base = opens(other(client), t["id"]), "https://muzyka.example.com"
    image = page.meta["og:image"]
    assert page.meta == {
        "charset": None, "robots": "noindex", "viewport": "width=device-width, initial-scale=1", "color-scheme": "dark light", "refresh": f"0; url=../#/t/{t['id']}",
        "og:type": "music.song", "og:site_name": "Melodex", "og:title": "Peja, Słoń – Życie Nie Rozpieszcza", "og:description": "Melodex: posłuchaj fragmentu tego utworu.",
        "og:locale": "pl_PL", "og:url": f"{base}/u/{t['id']}", "og:image": image, "og:image:width": "360", "og:image:height": "360", "twitter:card": "summary"}
    assert page.links == [f"../#/t/{t['id']}"] and "Peja, Słoń – Życie Nie Rozpieszcza" in page.text
    assert image.startswith(f"{base}/api/tracks/{t['id']}/cover?size=600&v=")
    r = other(client).get(image.removeprefix(base))
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and opened(r.content).size == (360, 360)


def test_person_goes_to_the_track():
    assert urljoin("https://muzyka.example.com/u/5", "../#/t/5") == "https://muzyka.example.com/#/t/5"
    assert urljoin("https://example.com/muzyka/u/5", "../#/t/5") == "https://example.com/muzyka/#/t/5"


@pytest.mark.parametrize("agent, stays", [
    ("facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)", True), ("WhatsApp/2.24.6.77 A", True), ("TelegramBot (like TwitterBot)", True),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_1) AppleWebKit/601.2.4 (KHTML, like Gecko) Version/9.0.1 Safari/601.2.4 facebookexternalhit/1.1 Facebot Twitterbot/1.0", True),  # iMessage
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 [FBAN/MessengerForiOS;FBAV/450.0]", False),  # człowiek w Messengerze
    ("Mozilla/5.0 (Linux; Android 9; CUBOT_X19) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36", False), ("", False)])
def test_robot_stays_on_the_page(client, agent, stays):
    """Robot przeniesiony dalej przeczytałby opis strony głównej zamiast utworu."""
    t = by_title(client, "Życie Nie Rozpieszcza")
    robot, person = opens(client, t["id"], {**PUBLIC, "user-agent": agent}), opens(client, t["id"])
    assert ("refresh" not in robot.meta) is stays and robot.links == person.links
    assert {**robot.meta, "refresh": person.meta["refresh"]} == person.meta


def test_track_data_is_only_text(admin):
    t = by_title(admin, "Boten Anna")
    clean = opens(admin, t["id"]).tags
    execute(admin, "UPDATE tracks SET title = ?, artist = ? WHERE id = ?", EVIL, f"</title></head>{EVIL}", t["id"])
    assert admin.put("/api/settings/brand", json={"name": '"><img src=x>&lt;'}).status_code == 200
    page = opens(admin, t["id"])
    assert page.tags == clean and page.meta["og:title"] == f"</title></head>{EVIL} – {EVIL}" and page.meta["og:site_name"] == '"><img src=x>&lt;'
    assert page.meta["og:description"] == '"><img src=x>&lt;: posłuchaj fragmentu tego utworu.' and page.text.count(EVIL) == 4


def test_unknown_artist_and_no_demo(client):
    t = by_title(client, "01 Utwór bezimienny")
    page = opens(client, t["id"])
    assert page.meta["og:title"] == "01 Utwór bezimienny" and page.meta["og:image:width"] == "500"
    save(client, "features", {"demo": False})  # gość niczego nie usłyszy, więc nie ma do czego zachęcać
    assert opens(client, t["id"]).meta["og:description"] == "Melodex: zobacz ten utwór w katalogu."


def test_logo_instead_of_a_missing_or_tiny_cover(admin):
    t, guest = by_title(admin, "Boten Anna"), other(admin)

    def image():
        page = opens(guest, t["id"])
        return page.meta["og:image"].removeprefix("https://muzyka.example.com"), page.meta["og:image:width"], page.meta["og:image:height"]

    assert image() == ("/icons/maskable-512.png", "512", "512")
    for data in (picture((199, 300), fmt="JPEG"), b"to nie jest obraz"):
        new_cover(admin, t["id"], data)
        assert image()[0] == "/icons/maskable-512.png"
    new_cover(admin, t["id"], picture((200, 300), fmt="JPEG"))
    assert image()[0].startswith(f"/api/tracks/{t['id']}/cover?") and image()[1:] == ("200", "200")

    execute(admin, "UPDATE tracks SET has_cover = 0 WHERE id = ?", t["id"])
    assert admin.put("/api/settings/brand/logo", content=picture()).status_code == 200
    path, *size = image()
    logo = guest.get(path)
    assert path.startswith("/api/brand/icon/maskable?v=") and size == ["512", "512"] and opened(logo.content).size == (512, 512)


@needs_web
def test_default_mark_is_a_real_file():
    data = (WEB / "icons" / "maskable-512.png").read_bytes()
    assert opened(data).size == (512, 512) and len(data) < 300_000


@pytest.mark.parametrize("mode", ["L", "RGB"])
def test_heaviest_cover_is_light_enough(client, mode):
    """Sam szum z czerni i bieli albo z pełnych kolorów: gorszego obrazu dla JPEG nie ma. WhatsApp przyjmuje do 600 kB."""
    t, out = by_title(client, "Boten Anna"), io.BytesIO()
    Image.frombytes(mode, (600, 600), bytes(255 * (b & 1) for b in os.urandom(600 * 600 * len(mode)))).save(out, "PNG")
    new_cover(client, t["id"], out.getvalue())
    page = opens(client, t["id"])
    assert page.meta["og:image:width"] == "600" and 100_000 < len(client.get(page.meta["og:image"].removeprefix("https://muzyka.example.com")).content) < 400_000


@pytest.mark.parametrize("track_id, number", [("99999", 99999), ("0", 0), ("-1", 0), ("abc", 0), ("5'--", 0), ("9" * 30, 0), ("٣", 0)])
def test_link_to_nowhere(client, track_id, number):
    assert leads(client, track_id) == f"../#/t/{number}"


def test_switched_off_link_still_leads_to_the_track(admin, ola):
    t, guest = by_title(admin, "Boten Anna"), other(admin)
    assert "link_preview" in me(guest)["features"]
    for x, code in ((guest, 401), (ola, 403)):
        assert x.get(URL).status_code == code and x.put(URL, json={"enabled": False}).status_code == code
    for body in ({}, {"enabled": 1}, {"enabled": None}, {"enabled": False, "x": 1}):
        assert admin.put(URL, json=body).status_code == 422, body
    r = admin.put(URL, json={"enabled": False})
    assert r.json()["enabled"] is False and r.json() == admin.get(URL).json() and r.headers["cache-control"] == "no-store"
    assert "link_preview" not in me(guest)["features"] and "link_preview" not in me(admin)["features"]
    for x in (guest, ola, admin):
        assert leads(x, t["id"]) == f"../#/t/{t['id']}"  # tak samo jak dla utworu, którego nie ma
    assert admin.put(URL, json={"enabled": True}).json()["enabled"] is True and opens(guest, t["id"]).meta["og:title"] == "Basshunter – Boten Anna"


def test_hidden_track_gives_nothing_away(client):
    """Utwór może ukryć gościom inny moduł, zawężając połączenie z get_conn."""
    t, seen = by_title(client, "Boten Anna"), by_title(client, "Życie Nie Rozpieszcza")

    def narrowed():
        with db.closing(db.connect(client.app_settings.db_path)) as conn:
            conn.execute(f"CREATE TEMP VIEW tracks AS SELECT * FROM main.tracks WHERE id <> {t['id']}")
            yield conn

    client.app.dependency_overrides[get_conn] = narrowed
    assert leads(client, t["id"]) == f"../#/t/{t['id']}"
    assert opens(client, seen["id"]).meta["og:title"] == "Peja, Słoń – Życie Nie Rozpieszcza"


def test_head(client):
    t = by_title(client, "Boten Anna")
    get, head = (client.request(m, f"/u/{t['id']}", headers=PUBLIC) for m in ("GET", "HEAD"))
    assert head.status_code == 200 and {k: v for k, v in head.headers.items() if k != "date"} == {k: v for k, v in get.headers.items() if k != "date"}
    assert client.head("/u/99999", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("headers, saved, expected", [
    ({"host": "muzyka.example.com"}, "", "http://muzyka.example.com"),
    ({"host": "muzyka.example.com", "x-forwarded-proto": "https"}, "", "https://muzyka.example.com"),
    ({"host": "muzyka.example.com:8443", "x-forwarded-proto": "javascript"}, "", "http://muzyka.example.com:8443"),
    ({"host": "192.168.1.50:8080"}, "", "http://192.168.1.50:8080"),
    ({"host": "[2001:db8::1]:8080"}, "", "http://[2001:db8::1]:8080"),
    ({"host": "zly.example.com"}, "https://muzyka.example.com/sklep", "https://muzyka.example.com/sklep"),
    ({"host": "192.168.1.50:8080"}, "https://muzyka.example.com", "https://muzyka.example.com"),
    ({"host": "muzyka.example.com"}, "http://192.168.1.50:8080", "http://muzyka.example.com"),  # adres do e-maili wpisany w domu
    ({"host": "192.168.1.9"}, "http://192.168.1.50:8080", "http://192.168.1.50:8080"),
    *(({"host": bad}, "", None) for bad in ("", "a b", "[zly", "x@zly.example.com", "zly.example.com/x?", '"><script>alert(1)</script>', "zly.example.com:99x", "zly.example.com, muzyka.example.com")),
])
def test_shop_address(client, headers, saved, expected):
    t = by_title(client, "Boten Anna")
    save(client, mail.SETTING, {"site_url": saved})
    page = opens(client, t["id"], headers)
    if expected:
        assert page.meta["og:url"] == f"{expected}/u/{t['id']}" and page.meta["og:image"] == f"{expected}/icons/maskable-512.png"
    else:  # bez zaufanego adresu zostaje sam tekst
        assert not {"og:url", "og:image"} & set(page.meta) and page.meta["og:title"] == "Basshunter – Boten Anna" and "zly" not in str(page.meta)


@pytest.mark.parametrize("address, expected", [
    ("https://muzyka.example.com", True), ("http://8.8.8.8:8080", True), ("http://192.168.1.50:8080", False), ("http://10.0.0.5", False), ("http://100.64.1.2", False),
    ("http://localhost:8080", False), ("http://melodex:8080", False), ("http://melodex.local", False), ("http://melodex.lan:8080", False), ("http://[::1]", False), ("", False)])
def test_address_from_home_network(address, expected):
    assert link_preview.reachable(address) is expected


def test_settings_show_what_will_be_sent(admin):
    t = by_title(admin, "01 Utwór bezimienny")
    execute(admin, "UPDATE tracks SET added_at = '2099-01-01T00:00:00Z' WHERE id = ?", t["id"])  # najnowszy z okładką
    execute(admin, "UPDATE tracks SET added_at = '2099-01-02T00:00:00Z' WHERE has_cover = 0")
    d = admin.get(URL, headers=PUBLIC).json()
    page = opens(admin, t["id"])
    assert d == {"enabled": True, "site": "https://muzyka.example.com", "reachable": True, "example": {
        "id": t["id"], "shop": "Melodex", "title": page.meta["og:title"], "text": page.meta["og:description"], "image": page.meta["og:image"].removeprefix(d["site"]), "side": 500}}
    assert admin.get(URL, headers={"host": "192.168.1.50:8080"}).json()["reachable"] is False
    execute(admin, "DELETE FROM tracks")
    assert admin.get(URL).json()["example"] is None


def test_next_to_the_web_page(site):
    """Pliki strony są zamontowane pod „/”, więc trasa musi być przed nimi."""
    t = by_title(site, "Boten Anna")
    assert opens(site, t["id"]).meta["og:title"] == "Basshunter – Boten Anna"
    r = site.get("/u/99999")
    assert r.status_code == 200 and r.url.path == "/" and "<title>Melodex</title>" in r.text
    assert site.get("/icons/maskable-512.png").status_code == 200
