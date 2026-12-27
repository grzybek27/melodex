"""Wygląd sklepu: odcienie z kontrastem, logo, strona i manifest z serwera, uprawnienia i próby wstrzyknięcia HTML."""
from __future__ import annotations

import html
import io
import json
import re
import shutil
from itertools import product
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from melodex import brand
from melodex.main import create_app
from test_accounts import admin, make_user, other, sign_in, ADMIN, OLA, query  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_social import drained, settings as mail_settings, smtp, text_of  # noqa: F401 — fixtures

WEB = Path(__file__).parents[2] / "web"
URL, LOGO = "/api/settings/brand", "/api/settings/brand/logo"
EVIL = '"><script>alert(1)</script>\'&amp;'
DEFAULT = {"name": "Melodex", "color": None, "welcome_title": "", "welcome_text": "", "logo": None, "icon": None, "touch_icon": None, "style": None}
needs_web = pytest.mark.skipif(not WEB.is_dir(), reason="bez katalogu web")


def picture(size=(300, 200), color=(200, 30, 90, 255), fmt="PNG", **kw) -> bytes:
    out = io.BytesIO()
    im = Image.new("RGBA", size, color)
    (im if fmt == "PNG" else im.convert("RGB")).save(out, fmt, **kw)
    return out.getvalue()


def mark(color, size=(400, 200)) -> bytes:
    """Przezroczyste logo: ramka w jednym kolorze, z pustym marginesem."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((20, 20, size[0] - 21, size[1] - 21), outline=color, width=20)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def files(c) -> list[str]:
    folder = c.app_settings.data_dir / "brand"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


# --- kolory ---------------------------------------------------------------------

def lum(c):
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (x / 255 for x in c)]
    return sum(k * v for k, v in zip((.2126, .7152, .0722), linear))


def ratio(a, b):
    a, b = (lum([int(x[i:i + 2], 16) for i in (1, 3, 5)]) for x in (a, b))
    return (max(a, b) + .05) / (min(a, b) + .05)


COLORS = ["#ffff00", "#ffffff", "#000000", "#fffffe", "#010000", "#808080", "#8b5cf6", "#1a1a2e"] + ["#%02x%02x%02x" % c for c in product((0, 64, 128, 192, 255), repeat=3)]


def test_every_color_is_readable_in_both_themes():
    for color in COLORS:
        for name, v in brand.preview(color).items():
            tones = [v["--accent-soft"], v["--accent-2-soft"], *re.findall(r"#\w{6}", v["--grad"])]
            assert len(tones) == 4
            for tone in tones:
                for ground in (*brand.SURFACES, "--on-accent"):
                    assert ratio(tone, v[ground]) >= 4.5, (color, name, tone, ground)


def test_color_keeps_its_hue():
    dark, light = (brand.preview("#ffff00")[t]["--accent-soft"] for t in ("dark", "light"))
    assert dark == "#ffff00" and light[1:3] == light[3:5] and light[5:] == "00" and light != dark
    for gray in ("#ffffff", "#000000", "#808080"):
        for v in brand.variables(gray).values():
            tone = v["--accent-soft"]
            assert tone[1:3] == tone[3:5] == tone[5:]


@needs_web
def test_same_tokens_as_in_css():
    css = re.sub(r"/\*.*?\*/", "", (WEB / "css" / "app.css").read_text("utf-8"), flags=re.S)
    dark, light = (re.search(re.escape(start) + r" \{(.*?)\n\}", css, re.S)[1] for start in ("\n:root", ':root[data-theme="light"]'))
    for name, block in (("dark", dark), ("light", light)):
        found = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block))
        theme = brand.THEMES[name]
        for key, value in {**theme["base"], **theme["default"]}.items():
            assert found[key] == value, (name, key)
        hover, alpha = theme["hover"]
        assert [float(x) for x in re.findall(r"[\d.]+", found["--hover"])] == [*hover, alpha]


def test_high_contrast_keeps_its_colors():
    selectors = re.findall(r"^(.*?) \{", brand.stylesheet("#ff0000"), re.M)
    assert len(selectors) == 2 and all(':not([data-contrast="high"])' in s for s in selectors)


# --- ustawienia -----------------------------------------------------------------

def test_settings(admin):
    guest = other(admin)
    assert guest.get("/api/brand").json() == DEFAULT and guest.get("/api/brand/style.css").text == ""
    r = admin.put(URL, json={"name": "  Sklep   Żółw ", "color": "#FF8800", "welcome_title": "Cześć", "welcome_text": "Raz\r\n\r\nDwa  "})
    assert r.status_code == 200, r.text
    got = guest.get("/api/brand").json()
    assert got == r.json() and got["name"] == "Sklep Żółw" and got["color"] == "#ff8800" and got["welcome_text"] == "Raz\n\nDwa"
    css = guest.get(got["style"])
    assert "--accent-soft" in css.text and css.headers["content-type"].startswith("text/css")
    assert "immutable" in css.headers["cache-control"] and css.headers["x-content-type-options"] == "nosniff"
    assert admin.put(URL, json={"welcome_title": ""}).json() == {**got, "welcome_title": ""}  # reszta bez zmian
    changed = admin.put(URL, json={"color": "#0000ff"}).json()["style"]
    assert changed != got["style"] and guest.get(got["style"]).headers["cache-control"] == "no-cache"
    assert admin.put(URL, json={"color": None}).json()["style"] is None
    for bad in ({"name": ""}, {"name": "   "}, {"name": "x" * 41}, {"name": "a\u202eb"}, {"name": "a\x00b"}, {"name": None}, {"color": "red"},
                {"color": "#fff"}, {"color": "#ffffff;}"}, {"color": "#ffffff\n"}, {"welcome_title": "x" * 81}, {"welcome_text": "x" * 501}, {"logo": None}, {"inne": 1}):
        r = admin.put(URL, content=json.dumps(bad), headers={"Content-Type": "application/json"})
        assert r.status_code == 422, bad
    assert guest.get("/api/brand").json()["name"] == "Sklep Żółw"
    assert admin.delete(URL).json() == DEFAULT == guest.get("/api/brand").json()


def test_palette(admin):
    got = admin.get(f"{URL}/palette", params={"color": "#FFFF00"}).json()
    assert got == brand.preview("#ffff00") and admin.get(f"{URL}/palette").json() == brand.preview(None)
    assert admin.get(f"{URL}/palette", params={"color": "zly"}).status_code == 422


def test_only_admin_changes(admin):
    ola = make_user(admin)
    for method, path in (("PUT", URL), ("DELETE", URL), ("GET", f"{URL}/palette"), ("PUT", LOGO), ("POST", LOGO), ("DELETE", LOGO)):
        body = {"json": {"name": "Cudzy"}} if path == URL else {"content": picture()}
        assert other(admin).request(method, path, **body).status_code == 401
        assert ola.request(method, path, **body).status_code == 403
    assert admin.get("/api/brand").json() == DEFAULT and not files(admin)


# --- logo -----------------------------------------------------------------------

def test_logo(admin):
    guest = other(admin)
    assert guest.get("/api/brand/logo").status_code == 404 and guest.get("/api/brand/icon/tab").status_code == 404
    exif = Image.Exif()
    exif[0x010E] = "tajny opis zdjecia"
    seen = []
    for raw in (picture(), picture((310, 200), fmt="JPEG", exif=exif), picture((900, 300), fmt="WEBP")):
        r = admin.put(LOGO, content=raw, headers={"Content-Type": "text/html"})
        assert r.status_code == 200, r.text
        logo = r.json()["logo"]
        got = guest.get(logo["url"])
        assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.headers["x-content-type-options"] == "nosniff"
        assert "immutable" in got.headers["cache-control"] and guest.get("/api/brand/logo").headers["cache-control"] == "no-cache"
        assert opened(got.content).size == (logo["width"], logo["height"]) and max(opened(got.content).size) <= brand.LOGO_SIDE
        assert b"tajny opis" not in got.content and len(files(admin)) == 1  # stary plik znika, nie zostają też robocze
        seen.append(logo["url"])
    assert len(set(seen)) == 3 and r.json()["logo"]["wide"] is True
    for kind, (side, _) in brand.ICONS.items():
        got = guest.get(f"/api/brand/icon/{kind}")
        im = opened(got.content)
        assert im.size == (side, side) and got.headers["x-content-type-options"] == "nosniff" and (im.mode == "RGB") is (kind in brand.SOLID)
    assert guest.get("/api/brand/icon/inna").status_code == 422
    assert admin.put(LOGO, content=raw).json()["logo"]["url"] == seen[-1] and len(files(admin)) == 1  # ten sam plik jeszcze raz
    assert admin.delete(LOGO).json()["logo"] is None and not files(admin) and guest.get(seen[-1]).status_code == 404


def test_bad_logo_changes_nothing(admin):
    before = admin.put(LOGO, content=picture()).json()
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
    bad = [b"", svg, b'<?xml version="1.0"?>' + svg, b"\x89PNG\r\n\x1a\n" + svg, picture(fmt="GIF"), picture()[:60], picture((5000, 4000)),
           picture((900, 100)), picture((100, 900)), picture(color=(0, 0, 0, 0))]
    for raw, method in product(bad, ("PUT", "POST")):
        r = admin.request(method, LOGO, content=raw, headers={"Content-Type": "image/png"})
        assert r.status_code == 422 and isinstance(r.json()["detail"], str), raw[:40]
    assert admin.put(LOGO, content=b"x" * (brand.LOGO_BYTES + 1)).status_code == 413
    assert admin.get("/api/brand").json() == before and len(files(admin)) == 1


def test_logo_check_saves_nothing(admin):
    r = admin.post(LOGO, content=mark((0, 0, 0)))
    assert r.json()["url"].startswith("data:image/png;base64,") and (r.json()["width"], r.json()["height"]) == (360, 160)  # bez pustych brzegów
    assert admin.get("/api/brand").json() == DEFAULT and not files(admin)


@pytest.mark.parametrize("color,plate", [((0, 0, 0), "light"), ((255, 255, 255), "dark"), ((255, 235, 59), "dark"), ((220, 40, 60), None)])
def test_plate_under_transparent_logo(color, plate):
    assert brand.make_logo(mark(color))[1]["plate"] == plate
    assert brand.make_logo(picture(color=(*color, 255)))[1]["plate"] is None  # własne tło nie potrzebuje podkładki


def test_logo_returns_from_database(admin):
    """Kopia zapasowa zawiera samą bazę: po jej przywróceniu plik logo odtwarza się z wpisu."""
    admin.put(LOGO, content=picture())
    before, (name,) = admin.get("/api/brand").json(), files(admin)
    folder = admin.app_settings.data_dir / "brand"
    data = (folder / name).read_bytes()
    (folder / name).rename(folder / "logo-000000000000.png")   # inne logo, sprzed przywrócenia
    assert admin.get("/api/brand").json() == before and files(admin) == [name] and (folder / name).read_bytes() == data


@pytest.mark.parametrize("stored", ['"abc"', '"####"', "null", "5"])
def test_damaged_logo_means_default_mark(admin, stored):
    admin.put(LOGO, content=picture())
    query(admin, "UPDATE settings SET value=? WHERE key='brand_logo'", stored)
    for name in files(admin):
        (admin.app_settings.data_dir / "brand" / name).unlink()
    got = admin.get("/api/brand").json()
    assert got["logo"] is None and got["icon"] is None and admin.get("/api/brand/logo").status_code == 404


def test_foreign_backup_cannot_inject_paths_or_css(admin):
    query(admin, "INSERT INTO settings(key, value) VALUES('brand', ?)",
          json.dumps({"color": "red;}body{display:none", "logo": {"version": "../../melodex", "width": 1, "height": 1, "wide": False, "plate": None}}))
    assert admin.get("/api/brand").json() == DEFAULT


# --- strona i manifest ------------------------------------------------------------

@pytest.fixture()
def site(admin):
    """Ta sama baza, ale z prawdziwym katalogiem web/."""
    from dataclasses import replace
    if not WEB.is_dir():
        pytest.skip("bez katalogu web")
    web = admin.app_settings.data_dir.parent / "web"
    shutil.copytree(WEB, web)
    s = replace(admin.app_settings, web_dir=web)
    with TestClient(create_app(s, background=False)) as c:
        c.app_settings = s
        assert sign_in(c, ADMIN).status_code == 200
        yield c


def meta(page: str) -> dict:
    return json.loads(html.unescape(re.search(r'<meta name="melodex-brand" content="([^"]*)">', page)[1]))


def test_default_page(site):
    page = site.get("/").text
    assert "<title>Melodex</title>" in page and meta(page) == DEFAULT and "brand-style" not in page and '<svg class="brand-mark"' in page
    assert site.get("/manifest.webmanifest").json() == json.loads((WEB / "manifest.webmanifest").read_text("utf-8"))


def test_page_and_manifest_have_the_shop_look(site):
    site.put(LOGO, content=mark((0, 0, 0)))
    shop = site.put(URL, json={"name": "Żółty Sklep", "color": "#ffcc00", "welcome_title": "Witaj", "welcome_text": "Opis"}).json()
    r = site.get("/")
    page = r.text
    assert "Melodex" not in page and "<title>Żółty Sklep</title>" in page and '<span class="brand-name">Żółty Sklep</span>' in page and meta(page) == shop
    assert f'href="{shop["icon"]}"' in page and f'href="{shop["touch_icon"]}"' in page and 'data-plate="light"' in page and '<svg class="brand-mark"' not in page
    sheets = re.findall(r'<link rel="stylesheet" href="([^"]+)"', page)
    assert sheets[-2] == shop["style"] and sheets[-1].endswith("css/contrast.css")
    assert "<style" not in page and " style=" not in re.sub(r"<noscript>.*?</noscript>", "", page) and not re.search(r"<script(?![^>]*\bsrc=)", page)  # nic, co wymagałoby słabszego CSP
    r = site.get("/manifest.webmanifest")
    m = r.json()
    assert m["name"] == m["short_name"] == "Żółty Sklep" and m["start_url"] == "./" and r.headers["content-type"].startswith("application/manifest+json")
    for icon in m["icons"]:
        assert "x".join(map(str, opened(site.get(icon["src"]).content).size)) == icon["sizes"]


def test_etag_follows_settings(site):
    for path in ("/", "/manifest.webmanifest"):
        first = site.get(path)
        tag = first.headers["etag"]
        assert first.headers["cache-control"] == "no-cache" and site.get(path).headers["etag"] == tag
        for value in (tag, f"W/{tag}"):
            again = site.get(path, headers={"If-None-Match": value})
            assert again.status_code == 304 and not again.content
        site.put(URL, json={"name": f"Nowa {len(path)}"})
        r = site.get(path, headers={"If-None-Match": tag})
        assert r.status_code == 200 and r.headers["etag"] != tag


def test_html_in_texts_stays_text(site):
    r = site.put(URL, json={"name": EVIL, "welcome_title": EVIL, "welcome_text": f"{EVIL}\n</title><img src=x onerror=alert(1)>"})
    assert r.status_code == 200, r.text
    page = site.get("/").text
    assert "<script>alert" not in page and "<img src=x" not in page and page.count("<script") == 2
    assert html.unescape(re.search(r"<title>(.*?)</title>", page)[1]) == EVIL and meta(page)["welcome_text"] == r.json()["welcome_text"]
    assert site.get("/manifest.webmanifest").json()["name"] == EVIL


def test_name_that_looks_like_a_slot(site):
    name = 'Melodex <link rel="icon">'
    site.put(URL, json={"name": name})
    page = site.get("/").text
    assert html.unescape(re.search(r"<title>(.*?)</title>", page)[1]) == name and page.count("<link rel=\"icon\"") == 1


# --- pozostałe miejsca --------------------------------------------------------------

def test_mail_has_the_shop_name(admin, smtp):
    make_user(admin)
    admin.put(URL, json={"name": 'Żółty, "Sklep"'})
    admin.put("/api/settings/mail", json=mail_settings(smtp))
    assert admin.post("/api/settings/mail/test").status_code == 200
    other(admin).post("/api/auth/forgot", json={"email": OLA["email"]})
    drained(admin.app)
    from email import message_from_bytes, policy
    assert len(smtp.got) == 2 and 'Żółty, "Sklep"' in text_of(smtp.got[1]).replace("\n", " ")
    for raw in smtp.got:
        msg = message_from_bytes(raw, policy=policy.default)
        assert msg["From"].addresses[0].display_name == "Żółty Sklep" and msg["Subject"].startswith("Żółty") and "Melodex" not in str(msg["Subject"])


def test_zip_name(admin):
    admin.put(URL, json={"name": "Sklep/Żółw"})
    r = admin.post("/api/download/zip", json={"ids": [next(t["id"] for t in tracks(admin)["items"] if t["has_cover"])]})
    assert r.status_code == 200 and 'filename="Sklep_Zolw-1-utworow.zip"' in r.headers["content-disposition"]
