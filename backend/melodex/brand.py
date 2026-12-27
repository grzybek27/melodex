"""Wygląd sklepu: nazwa, logo, kolor przewodni i powitanie. Kontrakt: docs/API.md, „Wygląd sklepu”.

Ustawienia leżą w tabeli `settings` (klucz „brand”), a logo w pliku <katalog danych>/brand/logo-<wersja>.png.
Ten sam plik jest też w bazie (klucz „brand_logo”), dzięki czemu wchodzi do kopii zapasowej; brakujący plik odtwarza load().
Odcienie dla obu motywów liczy wyłącznie ten moduł; strona dostaje gotowe zmienne CSS.
"""
from __future__ import annotations

import base64
import colorsys
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
from functools import lru_cache
from html import escape
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from . import accounts, db

SETTING, LOGO_DATA = "brand", "brand_logo"
DEFAULTS = {"name": "Melodex", "color": None, "welcome_title": "", "welcome_text": "", "logo": None}
NAME_MAX, TITLE_MAX, TEXT_MAX = 40, 80, 500
LOGO_BYTES, LOGO_PIXELS, LOGO_SIDE, LOGO_RATIO = 2 * 1024 * 1024, 16_000_000, 512, 8
WIDE = 2.5  # od tej proporcji logo zwykle zawiera nazwę, więc w pasku ją zastępuje
ICONS = {"tab": (64, 1.0), "192": (192, 1.0), "512": (512, 1.0), "apple": (180, .8), "maskable": (512, .56)}  # bok i część zajęta przez logo
SOLID = ("apple", "maskable")  # telefon wycina z nich własny kształt, więc tło musi być pełne


class BadLogo(ValueError):
    """Powód odrzucenia pliku, do pokazania administratorowi."""


# --- kolory ---------------------------------------------------------------------

# Te same wartości co w web/css/app.css (pilnuje tego test_brand.py).
THEMES = {
    "dark": {
        "base": {"--bg": "#0c0b12", "--surface": "#14121c", "--surface-2": "#1c1927", "--surface-3": "#252133", "--surface-4": "#2f2a40",
                 "--overlay": "#2a2639", "--text": "#f3f1f8", "--text-2": "#b9b3c9", "--on-accent": "#0c0b12"},
        "default": {"--accent-soft": "#a78bfa", "--accent-2-soft": "#2dd4bf", "--grad": "linear-gradient(135deg, #a78bfa 0%, #2dd4bf 100%)"},
        "hover": ((255, 255, 255), .07), "step": 1,
    },
    "light": {
        "base": {"--bg": "#eceaf3", "--surface": "#ffffff", "--surface-2": "#f6f5fa", "--surface-3": "#eceaf3", "--surface-4": "#e2dfec",
                 "--overlay": "#ffffff", "--text": "#1a1726", "--text-2": "#4a445e", "--on-accent": "#ffffff"},
        "default": {"--accent-soft": "#6d28d9", "--accent-2-soft": "#0b625b", "--grad": "linear-gradient(135deg, #7c3aed 0%, #0f766e 100%)"},
        "hover": ((23, 20, 33), .06), "step": -1,
    },
}
SURFACES = ("--bg", "--surface", "--surface-2", "--surface-3", "--surface-4", "--overlay")
CONTRAST, TINT = 4.5, .14  # TINT: tło w kolorze sklepu pod wyróżnionym słowem

_HEX, _VERSION = re.compile(r"#[0-9a-f]{6}"), re.compile(r"[0-9a-f]{12}")
RGB = tuple[int, int, int]


def rgb(color: str) -> RGB:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def luminance(color) -> float:
    r, g, b = ((v / 255) / 12.92 if v / 255 <= .04045 else ((v / 255 + .055) / 1.055) ** 2.4 for v in color)
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a, b) -> float:
    lo, hi = sorted((luminance(a), luminance(b)))
    return (hi + .05) / (lo + .05)


def mix(top, bottom, alpha: float) -> tuple[float, ...]:
    return tuple(t * alpha + b * (1 - alpha) for t, b in zip(top, bottom))


def _readable(color: RGB, theme: dict) -> bool:
    """Czy da się czytać tekst w tym kolorze na każdym tle motywu i napis na przycisku w tym kolorze."""
    plain = [rgb(theme["base"][s]) for s in SURFACES]
    grounds = plain + [mix(theme["hover"][0], g, theme["hover"][1]) for g in plain] + [mix(color, g, TINT) for g in plain] + [rgb(theme["base"]["--on-accent"])]
    return all(contrast(color, g) >= CONTRAST for g in grounds)


def _tone(color: str, theme: dict, shift: float = 0) -> str:
    """Ten sam odcień, rozjaśniony (motyw ciemny) albo przyciemniony (jasny) tylko tyle, ile trzeba. Biel i czerń zawsze wystarczają."""
    channels = [v / 255 for v in rgb(color)]
    hue, light, saturation = colorsys.rgb_to_hls(*channels)
    saturation *= min(1, (max(channels) - min(channels)) / .1)  # prawie szary zostaje szary, zamiast nabrać barwy
    for i in range(101):
        level = min(1, max(0, light + theme["step"] * (shift + i / 100)))
        found = tuple(round(v * 255) for v in colorsys.hls_to_rgb(hue, level, saturation))
        if _readable(found, theme):
            break
    return "#%02x%02x%02x" % found


def variables(color: str | None) -> dict[str, dict[str, str]]:
    """Zmienne CSS zależne od koloru sklepu, osobno dla ciemnego i jasnego motywu."""
    if color is None:
        return {name: dict(theme["default"]) for name, theme in THEMES.items()}
    main = {name: _tone(color, theme) for name, theme in THEMES.items()}
    out = {}
    for name, theme in THEMES.items():
        tone, second = main[name], _tone(color, theme, .1)
        veil = lambda alpha, t=tone: "rgba(%d, %d, %d, %s)" % (*rgb(t), alpha)  # noqa: E731
        out[name] = {
            "--accent": tone, "--accent-2": second, "--accent-soft": tone, "--accent-2-soft": tone,
            "--grad": f"linear-gradient(135deg, {tone} 0%, {second} 100%)", "--series": tone, "--wave-1": tone, "--wave-2": second,
            "--glow": veil(.25), "--selection": veil(.3), "--play-shadow": veil(.35), "--note-bg": veil(.08), "--mark-bg": veil(TINT),
            "--hifi-line": veil(.5), "--wave-range": veil(.16),
            "--toast-spin": main["light" if name == "dark" else "dark"],  # powiadomienie ma tło z drugiego motywu
            "--art-accent": main["dark"],  # na okładkach zawsze ciemne tło
        }
    return out


def preview(color: str | None) -> dict[str, dict[str, str]]:
    """Komplet zmiennych do podglądu obu motywów obok siebie."""
    return {name: {**THEMES[name]["base"], **found} for name, found in variables(color).items()}


@lru_cache(maxsize=16)
def stylesheet(color: str) -> str:
    """Arkusz z kolorem sklepu. Duży kontrast go pomija, więc zostaje przy swoich kolorach."""
    rules = {':root:not([data-contrast="high"])': "dark", ':root[data-theme="light"]:not([data-contrast="high"])': "light"}
    found = variables(color)
    return "".join(f"{selector} {{ {' '.join(f'{k}: {v};' for k, v in found[name].items())} }}\n" for selector, name in rules.items())


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def style_version(color: str) -> str:
    return _digest(stylesheet(color).encode())


# --- zapis i odczyt -------------------------------------------------------------

_writing = threading.Lock()  # plik logo i jego wersja w bazie zmieniają się razem


def folder(data_dir: Path) -> Path:
    return data_dir / "brand"


def logo_path(data_dir: Path, version: str) -> Path:
    return folder(data_dir) / f"logo-{version}.png"


def load(conn: sqlite3.Connection, data_dir: Path) -> dict:
    shop = {**DEFAULTS, **(db.get_setting(conn, SETTING) or {})}
    if shop["color"] is not None and not _HEX.fullmatch(str(shop["color"])):  # z obcej kopii; trafia do arkusza CSS
        shop["color"] = None
    if shop["logo"] and not (_VERSION.fullmatch(str(shop["logo"].get("version"))) and _present(conn, data_dir, shop["logo"]["version"])):
        shop["logo"] = None
    return shop


def _present(conn: sqlite3.Connection, data_dir: Path, version: str) -> bool:
    """Czy plik logo jest na miejscu; po przywróceniu kopii zapasowej odtwarza go z bazy."""
    path = logo_path(data_dir, version)
    if path.is_file():
        return True
    with _writing:
        try:
            data = base64.b64decode(db.get_setting(conn, LOGO_DATA) or "")
            if _digest(data) != version:
                return False
            _write(path, data)
            _sweep(data_dir, path)
        except (OSError, TypeError, ValueError):
            return path.is_file()
    return True


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    with open(part, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, path)


def read(settings) -> dict:
    with db.closing(db.connect(settings.db_path)) as conn:
        return load(conn, settings.data_dir)


def checked(changes: dict) -> dict:
    """Zmiany po sprawdzeniu; ValueError z opisem po polsku."""
    out = dict(changes)
    if "name" in out:
        out["name"] = accounts.clean(out["name"])
        if not out["name"] or len(out["name"]) > NAME_MAX:
            raise ValueError(f"Nazwa sklepu musi mieć od 1 do {NAME_MAX} znaków")
    if out.get("color") is not None:
        out["color"] = out["color"].lower()
        if not _HEX.fullmatch(out["color"]):
            raise ValueError("Kolor musi mieć postać #rrggbb")
    if "welcome_title" in out:
        out["welcome_title"] = accounts.clean(out["welcome_title"])
        if out["welcome_title"] is None or len(out["welcome_title"]) > TITLE_MAX:
            raise ValueError(f"Tytuł powitania może mieć najwyżej {TITLE_MAX} znaków")
    if "welcome_text" in out:
        lines = [accounts.clean(line) for line in out["welcome_text"].splitlines()]
        out["welcome_text"] = None if None in lines else "\n".join(lines).strip()
        if out["welcome_text"] is None or len(out["welcome_text"]) > TEXT_MAX:
            raise ValueError(f"Opis powitania może mieć najwyżej {TEXT_MAX} znaków")
    return out


def update(conn: sqlite3.Connection, changes: dict) -> None:
    with db.transaction(conn):
        _merge(conn, changes)


def _merge(conn: sqlite3.Connection, changes: dict) -> None:
    db.set_setting(conn, SETTING, {**DEFAULTS, **(db.get_setting(conn, SETTING) or {}), **changes})


def save_logo(conn: sqlite3.Connection, data_dir: Path, data: bytes, info: dict) -> None:
    """Najpierw cały plik pod nową nazwą, potem wpis w bazie, na końcu usunięcie starego."""
    with _writing:
        path = logo_path(data_dir, _digest(data))
        _write(path, data)
        with db.transaction(conn):
            db.set_setting(conn, LOGO_DATA, base64.b64encode(data).decode())
            _merge(conn, {"logo": {"version": _digest(data), **info}})
        _sweep(data_dir, path)


def delete_logo(conn: sqlite3.Connection, data_dir: Path) -> None:
    with _writing:
        with db.transaction(conn):
            conn.execute("DELETE FROM settings WHERE key = ?", (LOGO_DATA,))
            _merge(conn, {"logo": None})
        _sweep(data_dir)


def reset(conn: sqlite3.Connection, data_dir: Path) -> None:
    with _writing:
        conn.execute("DELETE FROM settings WHERE key IN (?, ?)", (SETTING, LOGO_DATA))
        _sweep(data_dir)


def _sweep(data_dir: Path, keep: Path | None = None) -> None:
    for old in folder(data_dir).glob("logo-*"):
        if old != keep:
            old.unlink(missing_ok=True)


# --- logo -----------------------------------------------------------------------

def make_logo(raw: bytes) -> tuple[bytes, dict]:
    """PNG zapisany od nowa (bez metadanych i bez niczego, co udaje obraz), bez pustych brzegów i pomniejszony. BadLogo dla innego pliku."""
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > LOGO_PIXELS:  # mały plik może rozwinąć się w ogromny obraz
                raise BadLogo("Obraz jest za duży. Zmniejsz go do najwyżej 4000 × 4000 pikseli.")
            im = ImageOps.exif_transpose(im).convert("RGBA")
        box = im.getchannel("A").getbbox()
        if box is None:
            raise BadLogo("Ten obraz jest całkiem przezroczysty")
        im = im.crop(box)
        if max(im.size) > LOGO_RATIO * min(im.size):
            raise BadLogo(f"Logo jest zbyt wydłużone: dłuższy bok może być najwyżej {LOGO_RATIO} razy większy od krótszego")
        im.thumbnail((LOGO_SIDE, LOGO_SIDE), Image.LANCZOS)
        im.info.clear()
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
        return out.getvalue(), {"width": im.width, "height": im.height, "plate": _plate(im)}
    except BadLogo:
        raise
    except Exception as exc:  # Pillow zgłasza przy uszkodzonych plikach bardzo różne wyjątki
        raise BadLogo("Wybierz obraz PNG, JPEG albo WebP") from exc


def _plate(im: Image.Image) -> str | None:
    """Podkładka pod przezroczyste logo, które zlewa się z tłem: „light” w ciemnym motywie, „dark” w jasnym."""
    small = im.copy()
    small.thumbnail((64, 64))
    px = np.asarray(small, dtype=float) / 255
    alpha = px[..., 3]
    if (alpha < .5).mean() < .03:  # zdjęcie albo logo z własnym tłem
        return None
    linear = np.where(px[..., :3] <= .04045, px[..., :3] / 12.92, ((px[..., :3] + .055) / 1.055) ** 2.4)
    light = linear @ np.array([.2126, .7152, .0722])

    def lost(theme: str) -> float:
        ground = luminance(rgb(THEMES[theme]["base"]["--surface"]))
        ratio = (np.maximum(light, ground) + .05) / (np.minimum(light, ground) + .05)
        return float((alpha * (ratio < 2)).sum() / alpha.sum())

    on_dark, on_light = lost("dark"), lost("light")
    if max(on_dark, on_light) < .15 or on_dark == on_light:
        return None
    return "light" if on_dark > on_light else "dark"


@lru_cache(maxsize=16)
def icon(path: Path, kind: str, plate: str | None) -> bytes:
    """Kwadratowa ikona z logo: karta przeglądarki i aplikacja na telefonie. Nazwa pliku zawiera wersję, więc pamięć się nie starzeje."""
    side, part = ICONS[kind]
    with Image.open(path) as im:
        logo = im.convert("RGBA")
    ground = THEMES["dark"]["base"]["--surface"] if plate == "dark" else "#ffffff"
    canvas = Image.new("RGBA", (side, side), ground if kind in SOLID else (0, 0, 0, 0))
    if plate and kind not in SOLID:
        ImageDraw.Draw(canvas).rounded_rectangle((0, 0, side - 1, side - 1), side // 5, fill=ground)
        part = .8
    logo = ImageOps.contain(logo, (round(side * part),) * 2, Image.LANCZOS)
    canvas.alpha_composite(logo, ((side - logo.width) // 2, (side - logo.height) // 2))
    out = io.BytesIO()
    (canvas.convert("RGB") if kind in SOLID else canvas).save(out, "PNG", optimize=True)
    return out.getvalue()


# --- to, co widzi klient --------------------------------------------------------

def logo_out(info: dict, url: str) -> dict:
    return {"url": url, "width": info["width"], "height": info["height"], "plate": info["plate"], "wide": info["width"] >= WIDE * info["height"]}


def public(shop: dict) -> dict:
    logo, color = shop["logo"], shop["color"]
    icon_url = lambda kind: f"/api/brand/icon/{kind}?v={logo['version']}" if logo else None  # noqa: E731
    return {
        **{k: shop[k] for k in ("name", "color", "welcome_title", "welcome_text")},
        "logo": logo_out(logo, f"/api/brand/logo?v={logo['version']}") if logo else None,
        "icon": icon_url("tab"), "touch_icon": icon_url("apple"),
        "style": f"/api/brand/style.css?v={style_version(color)}" if color else None,
    }


_SLOTS = re.compile(r'Melodex|<meta name="melodex-brand"[^>]*>|<svg class="brand-mark".*?</svg>|<link rel="icon"[^>]*>'
                    r'|<link rel="apple-touch-icon"[^>]*>|<link rel="stylesheet" href="[^"]*css/contrast\.css">', re.S)


def page(html: str, shop: dict) -> str:
    """index.html z nazwą, logo i kolorem sklepu. Jeden przebieg: wstawiony tekst nie jest już przeszukiwany."""
    out = public(shop)
    logo = out["logo"]

    def fill(match: re.Match) -> str:
        slot = match[0]
        if slot == "Melodex":
            return escape(out["name"])
        if slot.startswith("<meta"):
            return f'<meta name="melodex-brand" content="{escape(json.dumps(out))}">'
        if "contrast.css" in slot:
            return f'<link rel="stylesheet" href="{out["style"]}" id="brand-style">\n  {slot}' if out["style"] else slot
        if not logo:
            return slot
        if slot.startswith("<svg"):
            return (f'<img class="brand-logo{" wide" if logo["wide"] else ""}" src="{logo["url"]}" alt="" width="{logo["width"]}" height="{logo["height"]}"'
                    + (f' data-plate="{logo["plate"]}">' if logo["plate"] else ">"))
        if "apple" in slot:
            return f'<link rel="apple-touch-icon" href="{out["touch_icon"]}">'
        return f'<link rel="icon" href="{out["icon"]}" type="image/png">'

    return _SLOTS.sub(fill, html)


def manifest(source: dict, shop: dict) -> str:
    """Opis aplikacji (PWA) z nazwą i ikonami sklepu."""
    out = {**source, "name": shop["name"], "short_name": shop["name"]}
    if shop["logo"]:
        url = lambda kind: f"/api/brand/icon/{kind}?v={shop['logo']['version']}"  # noqa: E731
        out["icons"] = [{"src": url(kind), "sizes": f"{ICONS[kind][0]}x{ICONS[kind][0]}", "type": "image/png",
                         **({"purpose": "maskable"} if kind == "maskable" else {})} for kind in ("192", "512", "maskable")]
    return json.dumps(out, ensure_ascii=False)
