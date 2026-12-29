"""Strona główna sklepu: kolejność sekcji, półka wybrana przez sklep i ogłoszenie (ustawienie `home`), oraz układ strony utworu (`track_page`, `track_page_hidden`)."""
from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import date

from . import db, groups, lists, live_rules

SETTING = "home"
# Domyślna kolejność; False = sekcja istnieje, ale administrator musi ją włączyć.
SECTIONS = {"featured": True, "picked": False, "packs": True, "new": True, "popular": False, "recent": True, "foryou": True,
            "mygenres": False, "followed": False, "label": True, "collection": True, "genre": True, "decade": True}
TRACK_SETTING, TRACK_HIDDEN = "track_page", "track_page_hidden"      # nazwy sekcji po kolei i te, których sklep nie pokazuje
# Sekcje strony utworu w domyślnej kolejności; nagłówek z okładką i przyciskami zawsze jest pierwszy.
TRACK_SECTIONS = ("listen", "demo_versions", "clean", "pitch", "arrange", "stems", "lyrics", "content", "versions", "artist", "matching", "similar", "collection", "comments")
SHELF = 12
TITLE, TITLE_MAX = "Wybrane przez nas", 60
TEXT_MAX, LABEL_MAX, LINK_MAX = 300, 30, 500
KINDS, AUDIENCES = ("info", "important"), ("all", "guests", "users", "limited", "group")
LINK = re.compile(r"(#/|https?://[^\s/?#]+)[^\s]*", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def clean_text(value: str, name: str, limit: int) -> str:
    value = _CONTROL.sub("", value.replace("\r\n", "\n")).strip()
    if len(value) > limit:
        raise ValueError(f"{name} może mieć najwyżej {limit} znaków")
    return value


def load(conn: sqlite3.Connection) -> dict:
    """Sekcje, których w chwili zapisu jeszcze nie było, stają na końcu."""
    saved = db.get_setting(conn, SETTING, {})
    sections = [s for s in saved.get("sections", []) if s["id"] in SECTIONS]
    known = {s["id"] for s in sections}
    sections += [{"id": key, "on": on} for key, on in SECTIONS.items() if key not in known]
    return {"sections": sections, "list_id": saved.get("list_id"), "title": saved.get("title") or TITLE, "notice": saved.get("notice")}


def _save(conn: sqlite3.Connection, changes: dict) -> None:
    with db.transaction(conn):
        db.set_setting(conn, SETTING, {**db.get_setting(conn, SETTING, {}), **changes})


def _complete(sections: list[dict], known) -> list[dict]:
    """Każda znana sekcja dokładnie raz, inaczej ValueError."""
    if sorted(s["id"] for s in sections) != sorted(known):
        raise ValueError("Lista sekcji jest niepełna. Odśwież stronę i spróbuj ponownie")
    return [{"id": s["id"], "on": s["on"]} for s in sections]


def save_sections(conn: sqlite3.Connection, user_id: int, sections: list[dict], list_id: int | None, title: str) -> None:
    sections = _complete(sections, SECTIONS)
    picked = next(s["on"] for s in sections if s["id"] == "picked")
    # Lista innego administratora może zostać, jeśli już jest wybrana, ale nie da się wskazać cudzej.
    if list_id is not None and list_id != load(conn)["list_id"] and lists.role(conn, user_id, list_id) != "owner":
        raise ValueError("Wybierz jedną ze swoich list")
    if picked and list_id is None:
        raise ValueError("Wybierz listę, z której mają być utwory")
    _save(conn, {"sections": sections, "list_id": list_id, "title": clean_text(title, "Tytuł półki", TITLE_MAX)})


def track_layout(conn: sqlite3.Connection) -> list[dict]:
    """Wszystkie sekcje strony utworu, po kolei. Sekcja, której w chwili zapisu jeszcze nie było, jest widoczna i staje za tą, po której jest domyślnie."""
    order = [key for key in dict.fromkeys(db.get_setting(conn, TRACK_SETTING, [])) if key in TRACK_SECTIONS]
    for i, key in enumerate(TRACK_SECTIONS):
        if key not in order:
            order.insert(order.index(TRACK_SECTIONS[i - 1]) + 1 if i else 0, key)
    hidden = db.get_setting(conn, TRACK_HIDDEN, [])
    return [{"id": key, "on": key not in hidden} for key in order]


def track_sections(conn: sqlite3.Connection) -> list[str]:
    """Widoczne sekcje strony utworu, po kolei."""
    return [s["id"] for s in track_layout(conn) if s["on"]]


def save_track_layout(conn: sqlite3.Connection, sections: list[dict]) -> None:
    sections = _complete(sections, TRACK_SECTIONS)
    with db.transaction(conn):
        db.set_setting(conn, TRACK_SETTING, [s["id"] for s in sections])
        db.set_setting(conn, TRACK_HIDDEN, [s["id"] for s in sections if not s["on"]])


def save_notice(conn: sqlite3.Connection, notice: dict | None) -> None:
    if notice is None:
        _save(conn, {"notice": None})
        return
    out = {"text": clean_text(notice["text"], "Treść", TEXT_MAX), "kind": notice["kind"], "audience": notice["audience"], "until": None,
           "link": clean_text(notice["link"], "Adres", LINK_MAX), "label": clean_text(notice["label"], "Napis na przycisku", LABEL_MAX)}
    if not out["text"]:
        raise ValueError("Wpisz treść ogłoszenia")
    if out["link"] and not LINK.fullmatch(out["link"]):
        raise ValueError("Adres musi zaczynać się od https:// albo od #/ (strona w sklepie)")
    if notice["until"]:
        try:
            until = date.fromisoformat(notice["until"])
        except ValueError:
            raise ValueError("Wybierz poprawną datę")
        if until < date.today():
            raise ValueError("Ta data już minęła")
        out["until"] = until.isoformat()
    if out["audience"] == "group":
        if not notice["group_id"] or groups.get(conn, notice["group_id"]) is None:
            raise ValueError("Wybierz grupę, która ma zobaczyć ogłoszenie")
        out["group_id"] = notice["group_id"]
    _save(conn, {"notice": out})


def active(notice: dict | None) -> bool:
    return bool(notice) and (not notice["until"] or date.today().isoformat() <= notice["until"])


def notice_for(notice: dict | None, *, signed_in: bool, full: bool, group_id: int | None = None) -> dict | None:
    """Ogłoszenie dla tej osoby. `id` zmienia się z treścią, więc zamknięte wraca dopiero po zmianie."""
    if not active(notice):
        return None
    fits = {"all": True, "guests": not signed_in, "users": signed_in, "limited": signed_in and not full,
            "group": group_id is not None and group_id == notice.get("group_id")}[notice["audience"]]
    if not fits:
        return None
    key = "\n".join((notice["kind"], notice["text"], notice["link"], notice["label"]))
    return {"id": hashlib.sha256(key.encode()).hexdigest()[:12], **{k: notice[k] for k in ("text", "kind", "link", "label")}}


def picked(conn: sqlite3.Connection, list_id: int) -> tuple[list[int], str | None]:
    """Utwory z listy, które są jeszcze w bibliotece, i adres całej listy, gdy jest publiczna."""
    rule = live_rules.of_list(conn, list_id)
    ids = live_rules.track_ids(conn, rule, SHELF) if rule else [r[0] for r in conn.execute("SELECT t.id FROM list_items i JOIN tracks t ON t.id = i.track_id WHERE i.list_id = ? ORDER BY i.position, i.id LIMIT ?", (list_id, SHELF))]
    row = conn.execute("SELECT share_token FROM lists WHERE id = ? AND visibility = 'public'", (list_id,)).fetchone()
    return ids, f"#/shared/{row[0]}" if row and row[0] else None
