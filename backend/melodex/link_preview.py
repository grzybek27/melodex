"""Podgląd linku do utworu: okładka, tytuł i wykonawca w Messengerze albo WhatsAppie. Kontrakt: docs/API.md, „Podgląd linku”.

Adres utworu to /#/t/5, a tego, co stoi po #, komunikator nie wysyła do serwera. Do wysyłania służy więc /u/5: mała strona z opisem utworu,
która od razu przenosi człowieka dalej. Jest w niej tylko to, co gość i tak widzi w katalogu. Gdy utworu nie ma albo funkcja jest wyłączona,
zostaje samo przeniesienie, w obu przypadkach takie samo.
"""
from __future__ import annotations

import io
import ipaddress
import re
import sqlite3
from html import escape
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, StrictBool

from . import brand, db, mail, media, merges, processing
from .metadata import UNKNOWN_ARTIST

FEATURE, KEY, URL = "link_preview", "link_preview", "/api/settings/link-preview"
# Komunikatory pomijają obrazki poniżej 200 px, a WhatsApp także cięższe niż 600 kB. Okładka 600 × 600 ma mniej niż 400 kB, nawet gdy to sam szum.
COVER_SIDE, SIDE_MIN, LOGO_SIDE = 600, 200, brand.ICONS["maskable"][0]
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "script-src 'none'; object-src 'none'; base-uri 'none'"}
_HOST = re.compile(r"(?:[a-z0-9_.-]{1,253}|\[[0-9a-f:.]{2,45}\])(?::\d{1,5})?", re.I)
# Facebook (także w Messengerze) prosi, żeby jego robota nie przenosić, a Telegram gubi podgląd strony, która to robi.
_ROBOT = re.compile(r"facebookexternalhit|WhatsApp/|TelegramBot|Twitterbot|Discordbot|Slackbot|LinkedInBot", re.I)
_AT_HOME = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost")


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


def enabled(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, KEY, {}).get("enabled", True)


def features(conn: sqlite3.Connection) -> list[str]:
    """Bez niej „Udostępnij” daje zwykły adres /#/t/5."""
    return [FEATURE] if enabled(conn) else []


def reachable(address: str) -> bool:
    """Czy adres w ogóle może działać poza domową siecią."""
    host = urlsplit(address).hostname or ""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith(_AT_HOME)


def site(conn: sqlite3.Connection, request: Request) -> str:
    """Adres sklepu bez końcowego ukośnika: z ustawień poczty albo ten, pod którym ktoś właśnie pyta. Pusty, gdy nagłówek Host jest dziwny."""
    host = request.headers.get("host", "")
    # Pośrednik spoza FORWARDED_ALLOW_IPS też mówi, że strona jest po https. Odpowiedzi nikt nie przechowuje, więc kłamstwo wraca tylko do kłamcy.
    scheme = "https" if "https" in (request.scope["scheme"], request.headers.get("x-forwarded-proto")) else "http"
    known = [a for a in (mail.config(conn)["site_url"], f"{scheme}://{host}" if _HOST.fullmatch(host) else "") if a]
    return next(filter(reachable, known), known[0] if known else "")


def _cover(app: FastAPI, track: sqlite3.Row) -> tuple[str, int] | None:
    """Ścieżka okładki i bok jej kwadratu."""
    S = app.state.settings
    data = media.cover_jpeg(dict(track), COVER_SIDE, S.cover_cache, S.cover_edits) if track["has_cover"] else None
    if data is None:
        return None
    with Image.open(io.BytesIO(data)) as im:
        side = im.width  # małej okładki serwer nie powiększa
    return (f"/api/tracks/{track['id']}/cover?size={COVER_SIDE}&v={media.cover_version(track)}", side) if side >= SIDE_MIN else None


def describe(app: FastAPI, conn: sqlite3.Connection, track: sqlite3.Row) -> dict:
    """To, co pokaże komunikator. `image` to ścieżka w sklepie: okładka, a bez niej logo sklepu albo znak Melodexa."""
    shop = brand.load(conn, app.state.settings.data_dir)
    logo = f"/api/brand/icon/maskable?v={shop['logo']['version']}" if shop["logo"] else "/icons/maskable-512.png"
    image, side = _cover(app, track) or (logo, LOGO_SIDE)
    # Gość słyszy najwyżej demo, więc więcej obiecywać nie można.
    invite = "posłuchaj fragmentu tego utworu." if processing.features(conn)["demo"] else "zobacz ten utwór w katalogu."
    return {"id": track["id"], "shop": shop["name"], "title": track["title"] if track["artist"] == UNKNOWN_ARTIST else f"{track['artist']} – {track['title']}",
            "text": f"{shop['name']}: {invite}", "image": image, "side": side}


def page(look: dict, address: str, robot: bool = False) -> str:
    """Każdy tekst przechodzi przez escape(). Bez skryptów i stylów, więc strona działa też z ostrym CSP pośrednika. Robota nie przenosi."""
    there, title = f"../#/t/{look['id']}", escape(look["title"])
    tags = {"og:type": "music.song", "og:site_name": look["shop"], "og:title": look["title"], "og:description": look["text"], "og:locale": "pl_PL"}
    if address:  # komunikatory przyjmują tylko pełne adresy
        tags |= {"og:url": f"{address}/u/{look['id']}", "og:image": address + look["image"], "og:image:width": look["side"], "og:image:height": look["side"]}
    return "\n".join([
        "<!DOCTYPE html>", '<html lang="pl">', "<head>", '<meta charset="utf-8">', f"<title>{title}</title>", '<meta name="robots" content="noindex">',
        *(f'<meta property="{name}" content="{escape(str(value))}">' for name, value in tags.items()), '<meta name="twitter:card" content="summary">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">', '<meta name="color-scheme" content="dark light">',
        *([] if robot else [f'<meta http-equiv="refresh" content="0; url={there}">']), "</head>", f'<body><p><a href="{there}">Otwórz utwór: {title}</a></p></body>', "</html>", ""])


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    # Dowolny tekst zamiast liczby: ucięty albo zepsuty link ma otworzyć stronę „Nie ma takiego utworu”, a nie opis błędu.
    @app.api_route("/u/{track_id}", methods=["GET", "HEAD"])
    def open_link(track_id: str, request: Request, conn=Depends(get_conn)):
        number = int(track_id) if re.fullmatch(r"[0-9]{1,18}", track_id) else 0
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (merges.current(conn, number),)).fetchone() if enabled(conn) else None
        if track is None:
            return RedirectResponse(f"../#/t/{number}", 303, headers=HEADERS)
        robot = bool(_ROBOT.search(request.headers.get("user-agent", "")))
        return HTMLResponse(page(describe(app, conn, track), site(conn, request), robot), headers=HEADERS)

    def out(conn, request: Request) -> JSONResponse:
        address = site(conn, request)
        track = conn.execute("SELECT * FROM tracks WHERE id NOT IN (SELECT track_id FROM hidden_tracks UNION SELECT track_id FROM track_groups) ORDER BY has_cover DESC, added_at DESC, id DESC LIMIT 1").fetchone()
        return JSONResponse({"enabled": enabled(conn), "site": address, "reachable": reachable(address), "example": describe(app, conn, track) if track else None},
                            headers={"Cache-Control": "no-store"})

    @app.get(URL, dependencies=[Depends(require_admin)])
    def get_link_preview(request: Request, conn=Depends(get_conn)):
        return out(conn, request)

    @app.put(URL, dependencies=[Depends(require_admin)])
    def put_link_preview(body: Switch, request: Request, conn=Depends(get_conn)):
        db.set_setting(conn, KEY, {"enabled": body.enabled})
        return out(conn, request)
