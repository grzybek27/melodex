"""E-mail z nowościami: raz w tygodniu albo w miesiącu, tylko do osób, które same się zapisały. Kontrakt: docs/KONTA.md, „E-mail z nowościami”.

Wysyła jeden wątek w tle, po jednej wiadomości. Przed oddaniem wiadomości serwerowi poczty osoba dostaje w bazie termin wysyłki (`slot`),
więc po restarcie nikt nie dostanie jej drugi raz. Cofa się go tylko wtedy, gdy serwer na pewno jej nie przyjął.
Bez obrazków i śledzenia: nie wiadomo, kto otworzył wiadomość.
"""
from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote

from . import access, accounts, brand, db, mail, panel, prefs, visibility

log = logging.getLogger(__name__)
monotonic = time.monotonic   # osobna nazwa, żeby testy mogły przesuwać tylko ten zegar

SETTING, STATE = "digest", "digest_state"
DEFAULTS = {"enabled": False, "weekday": 4, "hour": 17, "count": 8, "intro": "", "since": ""}   # 4 = piątek; since: od kiedy obowiązuje ten termin
COUNT_MIN, COUNT_MAX, INTRO_MAX = 3, 20, 500
EVERY = ("week", "month")
CHECK = 60
PAUSE = 1.0                    # między wiadomościami, żeby serwer poczty nie uznał tego za zalew
LATE = timedelta(hours=24)     # po tylu godzinach przerwy termin przepada
TRIES, AGAIN = 3, 15 * 60      # odrzucony adres: tyle prób w jednym terminie, z taką przerwą (część serwerów odrzuca pierwszą)
RETRY = 30 * 60                # nie działa sama poczta: czekają wszyscy
OLDEST_DAYS = 62


class Off(Exception):
    """Wyłączone przez administratora."""


# --- ustawienia i terminy -----------------------------------------------------------

def config(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **db.get_setting(conn, SETTING, {})}


def offered(conn: sqlite3.Connection) -> bool:
    return config(conn)["enabled"] and mail.enabled(conn)


def save_config(conn: sqlite3.Connection, changes: dict) -> None:
    with db.transaction(conn):
        old = config(conn)
        new = {**old, **changes}
        if new["enabled"] and any(new[k] != old[k] for k in ("enabled", "weekday", "hour")):
            new["since"] = _text(access.now())  # termin, który dziś już minął, zacznie obowiązywać za tydzień
        db.set_setting(conn, SETTING, new)


def _text(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M")


def last_slot(cfg: dict, every: str, now: datetime) -> datetime:
    """Ostatni termin, który już minął: wybrany dzień tygodnia, a co miesiąc pierwszy taki dzień miesiąca."""
    at = now.replace(hour=cfg["hour"], minute=0, second=0, microsecond=0) - timedelta(days=(now.weekday() - cfg["weekday"]) % 7)
    if at > now:
        at -= timedelta(days=7)
    while every == "month" and at.day > 7:
        at -= timedelta(days=7)
    return at


def next_slot(cfg: dict, every: str, now: datetime) -> datetime:
    at = last_slot(cfg, "week", now) + timedelta(days=7)
    while every == "month" and at.day > 7:
        at += timedelta(days=7)
    return at


# --- zapisy -------------------------------------------------------------------------

def every_of(conn: sqlite3.Connection, user_id: int) -> str | None:
    row = conn.execute("SELECT every FROM digest_subs WHERE user_id = ?", (user_id,)).fetchone()
    return row["every"] if row else None


def subscribe(conn: sqlite3.Connection, user_id: int, every: str | None) -> None:
    """None = wypisz; to działa także wtedy, gdy administrator wyłączył wysyłkę."""
    with db.transaction(conn):
        if every is not None and not offered(conn):
            raise Off()
        before = every_of(conn, user_id)
        if every is None or before is not None:
            conn.execute("UPDATE digest_subs SET every = ? WHERE user_id = ?", (every, user_id))
        else:  # nowy zapis: liczą się utwory dodane od teraz, a token zostaje, żeby stare linki dalej wypisywały
            conn.execute("INSERT INTO digest_subs(user_id, every, token, slot, since) VALUES(?, ?, ?, ?, ?) "
                         "ON CONFLICT(user_id) DO UPDATE SET every = excluded.every, slot = excluded.slot, since = excluded.since",
                         (user_id, every, secrets.token_urlsafe(24), _text(access.now()), accounts.utcnow()))


def unsubscribe(conn: sqlite3.Connection, token: str) -> bool:
    return conn.execute("UPDATE digest_subs SET every = NULL WHERE token = ?", (token,)).rowcount > 0


def subscribers(conn: sqlite3.Connection) -> dict[str, int]:
    rows = dict(conn.execute("SELECT s.every, COUNT(*) FROM digest_subs s JOIN users u ON u.id = s.user_id AND NOT u.blocked WHERE s.every IS NOT NULL GROUP BY s.every").fetchall())
    return {k: rows.get(k, 0) for k in EVERY}


# --- treść ----------------------------------------------------------------------------

def content(conn: sqlite3.Connection, user_id: int, since: str, count: int) -> dict:
    """{total, parts: [(nagłówek, [utwór])]}. Utwór jest w liście raz, w najbardziej osobistej części."""
    total = conn.execute("SELECT COUNT(*) FROM tracks WHERE added_at > ?", (since,)).fetchone()[0]
    parts, used = [], []

    def part(title: str, source: str, *params) -> None:
        rows = conn.execute(f"SELECT t.id, t.title, t.artist FROM tracks t {source} t.added_at > ? AND t.id NOT IN (SELECT value FROM json_each(?)) "
                            "ORDER BY t.added_at DESC, t.id DESC LIMIT ?", (*params, since, str(used), count)).fetchall()
        if rows:
            parts.append((title, rows))
            used.extend(r["id"] for r in rows)

    if total:
        part("Od obserwowanych wykonawców", f"CROSS JOIN follows f ON f.user_id = ? AND f.artist = {panel.ARTIST} WHERE", user_id)
        for name in prefs.genres(conn, user_id):
            if sum(len(rows) for title, rows in parts if title.startswith("Gatunek")) < count:
                part(f"Gatunek: {name}", "WHERE t.genre = ? AND", name)
        part("Nowe w sklepie" if not parts else "Inne nowe utwory", "WHERE")
    return {"total": total, "parts": parts}


def _songs(n: int) -> str:
    if n == 1:
        return "1 nowy utwór"
    return f"{n} {'nowe utwory' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 'nowych utworów'}"


def _line(value: str) -> str:
    return " ".join(value.split())


def message(news: dict, *, name: str, shop: str, color: str | None, intro: str, site: str, token: str) -> dict:
    """{subject, text, html, headers}. Bez adresu strony nie ma linków."""
    count = f"Mamy {_songs(news['total'])}."
    page = f"{site}/#/unsubscribe/{token}" if site else ""
    why = "Dostajesz tę wiadomość, bo na Twoim koncie włączono e-mail z nowościami."
    stop = "Częstotliwość zmienisz na stronie, w: Moja muzyka, Konto, Powiadomienia."

    text = [f"Cześć {name},", *([intro] if intro else []), count]
    for title, rows in news["parts"]:
        text.append("\n".join([_line(title).upper(), *(f"- {_line(r['title'])}, {_line(r['artist'] or '')}".rstrip(", ") + (f"\n  {site}/#/t/{r['id']}" if site else "") for r in rows)]))
    if site:
        text.append(f"Zobacz wszystkie nowości: {site}/#/c/new")
    text.append(f"--\n{why}\n{stop}" + (f"\nWypisz się: {page}" if page else ""))

    accent = brand.variables(color)["light"]["--accent-soft"]
    link = lambda url, label, style: f'<a href="{escape(url)}" style="{style}">{label}</a>' if site else label  # noqa: E731
    rows_html = "".join(
        f'<h2 style="margin:28px 0 6px;font-size:16px;line-height:1.3;color:#17171a">{escape(title)}</h2>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">'
        + "".join('<tr><td style="padding:10px 0;border-bottom:1px solid #e6e6ea;font-size:15px;line-height:1.4">'
                  + link(f"{site}/#/t/{r['id']}", f"<b>{escape(r['title'])}</b>", f"color:{accent};text-decoration:none")
                  + f'<br><span style="color:#5c5c66;font-size:14px">{escape(r["artist"] or "")}</span></td></tr>' for r in rows) + "</table>"
        for title, rows in news["parts"])
    html = (
        f'<!doctype html><html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{escape(shop)}</title></head>'
        '<body style="margin:0;padding:24px 12px;background:#f3f3f6;font-family:Arial,Helvetica,sans-serif;color:#17171a">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:12px"><tr><td style="padding:28px 24px">'
        f'<h1 style="margin:0 0 16px;font-size:22px;line-height:1.25">{escape(shop)}</h1><p style="margin:0 0 12px;font-size:15px;line-height:1.5">Cześć {escape(name)},</p>'
        + (f'<p style="margin:0 0 12px;font-size:15px;line-height:1.5">{escape(intro).replace(chr(10), "<br>")}</p>' if intro else "")
        + f'<p style="margin:0;font-size:15px;line-height:1.5">{escape(count)}</p>{rows_html}'
        + (f'<p style="margin:28px 0 0">{link(site + "/#/c/new", "Zobacz wszystkie nowości", f"display:inline-block;padding:12px 20px;border-radius:8px;background:{accent};color:{_on(accent)};text-decoration:none;font-weight:bold;font-size:15px")}</p>' if site else "")
        + f'</td></tr></table><p style="max-width:560px;margin:16px auto 0;font-size:13px;line-height:1.5;color:#5c5c66">{escape(why)} {escape(stop)}'
        + (f' {link(page, "Wypisz się", "color:#3c3c46")}' if page else "") + "</p></td></tr></table></body></html>")

    headers = {}
    if site:
        headers["List-Unsubscribe"] = f"<{site}/api/digest/unsubscribe/{quote(token)}>"
        if site.startswith("https://"):
            headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    return {"subject": f"{shop}: {_songs(news['total'])}", "text": "\n\n".join(text) + "\n", "html": html, "headers": headers}


def _on(accent: str) -> str:
    return "#ffffff" if brand.contrast(brand.rgb(accent), (255, 255, 255)) >= 4.5 else "#17171a"


def _dress(conn: sqlite3.Connection, news: dict, user: sqlite3.Row, token: str) -> dict:
    shop = {**brand.DEFAULTS, **(db.get_setting(conn, brand.SETTING) or {})}
    return message(news, name=user["name"], shop=shop["name"], color=shop["color"], intro=config(conn)["intro"], site=mail.config(conn)["site_url"], token=token)


def sample(conn: sqlite3.Connection, user: sqlite3.Row) -> dict:
    """Wiadomość na pokaz dla administratora: nowości z ostatniego tygodnia, a gdy ich nie ma, ostatnio dodane utwory."""
    visibility.only_visible(conn, None)   # pokaz ma być taki, jak wiadomość u klienta bez grupy
    count, since = config(conn)["count"], accounts.iso(time.time() - 7 * 86400)
    news = content(conn, user["id"], since, count)
    if fallback := not news["total"]:
        last = conn.execute("SELECT added_at FROM tracks ORDER BY added_at DESC, id DESC LIMIT 1 OFFSET ?", (count - 1,)).fetchone()
        news = content(conn, user["id"], accounts.iso(_epoch(last["added_at"]) - 1) if last else "", count)
    return {**_dress(conn, news, user, "podglad"), "recent": not fallback, "empty": not news["total"]}


def _epoch(text: str) -> float:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 1.0


# --- wysyłka ----------------------------------------------------------------------------

def state(conn: sqlite3.Connection) -> dict | None:
    """Ostatnia wysyłka: {slot, at, sent, empty, failed, waiting, error}."""
    return db.get_setting(conn, STATE)


class DigestService:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._stop = threading.Event()
        self._tries: dict[tuple[str, int], tuple[int, float]] = {}   # (termin, konto) -> (ile prób, kiedy następna)
        self._retry = 0.0
        self.pause = PAUSE

    def start(self) -> None:
        threading.Thread(target=self._run, name="melodex-digest", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(CHECK):
            try:
                self.check()
            except Exception:
                log.exception("Nie udało się wysłać e-maili z nowościami")

    def check(self) -> None:
        """Wysyła wszystko, czego termin minął. Między osobami sprawdza od nowa ustawienia, zapis i konto."""
        if monotonic() < self._retry:
            return
        while not self._stop.is_set():
            with db.closing(db.connect(self.db_path)) as conn:
                visibility.publish_due(conn)      # premiera o godzinie wysyłki trafia do tego samego listu u wszystkich
                job = self._claim(conn)
                if job is None:
                    break
            if job.get("gone"):
                continue
            result, error = "empty", None
            if job["mail"]:
                result, error = self._deliver(job)
            with db.closing(db.connect(self.db_path)) as conn:
                self._note(conn, job, result, error)
            if result == "down":
                self._retry = monotonic() + RETRY
                log.warning("E-maile z nowościami: poczta nie działa, następna próba za %s min", RETRY // 60)
                break
            if job["mail"] and self._stop.wait(self.pause):
                break

    def _claim(self, conn: sqlite3.Connection) -> dict | None:
        """Następna osoba, już z zapisanym terminem, albo None."""
        cfg, smtp, now = config(conn), mail.config(conn), access.now()
        if not cfg["enabled"] or not smtp["enabled"]:
            return None
        slots = {k: _text(last_slot(cfg, k, now)) for k in EVERY if now - last_slot(cfg, k, now) < LATE}
        slots = {k: v for k, v in slots.items() if v > cfg["since"]}
        self._tries = {k: n for k, n in self._tries.items() if k[0] in slots.values()}
        row, waiting = None, 0
        for every, slot in slots.items():
            source = "FROM digest_subs s JOIN users u ON u.id = s.user_id AND NOT u.blocked WHERE s.every = ? AND s.slot < ?"
            waiting += conn.execute(f"SELECT COUNT(*) {source}", (every, slot)).fetchone()[0]
            later = [user_id for (at, user_id), (_, when) in self._tries.items() if at == slot and when > monotonic()]
            row = row or conn.execute(f"SELECT s.*, u.name, u.email, u.role, u.group_id, ? AS due {source} AND s.user_id NOT IN (SELECT value FROM json_each(?)) ORDER BY s.user_id LIMIT 1",
                                      (slot, every, slot, str(later))).fetchone()
        if row is None:
            return None
        user_id, slot = row["user_id"], row["due"]
        until, since = accounts.utcnow(), max(row["since"], accounts.iso(time.time() - OLDEST_DAYS * 86400))
        with db.transaction(conn):
            if not conn.execute("UPDATE digest_subs SET slot = ?, since = ? WHERE user_id = ? AND every = ? AND slot = ?", (slot, until, user_id, row["every"], row["slot"])).rowcount:
                return {"slot": slot, "waiting": waiting, "mail": None, "gone": True, "user_id": user_id}  # w tej chwili zmienił zapis
        visibility.only_visible(conn, row)     # każdy dostaje nowości ze swoich utworów
        news = content(conn, user_id, since, cfg["count"])
        return {"slot": slot, "waiting": waiting - 1, "user_id": user_id, "before": (row["slot"], row["since"]), "until": until, "to": row["email"], "smtp": smtp,
                "shop": mail.shop_name(conn), "mail": _dress(conn, news, row, row["token"]) if news["total"] else None}

    def _deliver(self, job: dict) -> tuple[str, str | None]:
        """Bez otwartego połączenia z bazą: serwer poczty może odpowiadać długo."""
        m, key = job["mail"], (job["slot"], job["user_id"])
        try:
            mail.send(job["smtp"], job["to"], m["subject"], m["text"], job["shop"], m["html"], m["headers"])
            return "sent", None
        except mail.MailError as exc:
            log.warning("Nie wysłano e-maila z nowościami (konto %s): %s", job["user_id"], exc)
            if exc.unsure:
                return "failed", str(exc)
            if not exc.person:
                return "down", str(exc)
            tries = self._tries.get(key, (0, 0))[0] + 1
            self._tries[key] = tries, monotonic() + AGAIN
            return "again" if tries < TRIES else "failed", str(exc)
        except Exception as exc:  # jedna zła wiadomość nie zatrzymuje reszty
            log.exception("Nie wysłano e-maila z nowościami (konto %s)", job["user_id"])
            return "failed", type(exc).__name__

    @staticmethod
    def _note(conn: sqlite3.Connection, job: dict, result: str, error: str | None) -> None:
        with db.transaction(conn):
            back = result in ("again", "down")
            if back:  # na pewno nie wyszła: osoba wraca do kolejki
                conn.execute("UPDATE digest_subs SET slot = ?, since = ? WHERE user_id = ? AND slot = ? AND since = ?", (*job["before"], job["user_id"], job["slot"], job["until"]))
            old = state(conn)
            new = old if old and old["slot"] == job["slot"] else {"slot": job["slot"], "sent": 0, "empty": 0, "failed": 0, "error": None}
            new = {**new, "at": accounts.utcnow(), "waiting": job["waiting"] + back}
            if not back:
                new[result] += 1
            db.set_setting(conn, STATE, {**new, "error": error or new["error"]})
