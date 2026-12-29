"""Kosz na usunięte listy: przez KEEP_DAYS dni właściciel może przywrócić listę razem ze wszystkim, co na niej było. Kontrakt: docs/KONTA.md.

Usunięcie naprawdę kasuje wiersz z `lists`, więc lista od razu znika wszędzie: z linku, u współtwórców, z limitu i ze strony głównej.
W koszu zostaje jej migawka, którą widzi tylko właściciel. Wyłączenie kosza niczego z niego nie usuwa.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time

from . import db, home, lists, live_lists, merges
from .accounts import iso, utcnow

FEATURE = "list_trash"      # także nazwa ustawienia
KEEP_DAYS, DAY = 30, 86400
# Kosz jednego konta; ponad to najstarsze listy znikają przed terminem. 200 to tyle, ile list można mieć naraz.
ENTRIES_MAX, BYTES_MAX = lists.MAX_LISTS, 20 * 1024 * 1024
_EXTRA = ("DELETE FROM deleted_lists WHERE id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER newest AS n, SUM(size) OVER newest AS total "
          "FROM deleted_lists WHERE owner_id = ? WINDOW newest AS (ORDER BY id DESC)) WHERE n > 1 AND (n > ? OR total > ?))")


class Gone(LookupError):
    """Nie ma takiej listy: ktoś ją już przywrócił albo usunął, minął termin albo należy do kogoś innego."""


class Crowded(lists.Changed):
    """Ktoś ze współtwórców ma już komplet wspólnych list. Listę można przywrócić bez niego."""


def enabled(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, FEATURE, {}).get("on", True)


def set_enabled(conn: sqlite3.Connection, on: bool) -> None:
    with db.transaction(conn):
        db.set_setting(conn, FEATURE, {"on": on})


def prune(conn: sqlite3.Connection) -> None:
    """Po terminie lista znika na stałe. Woła to trends.tick i każde zajrzenie do kosza."""
    old = (iso(time.time() - KEEP_DAYS * DAY),)
    if conn.execute("SELECT 1 FROM deleted_lists WHERE deleted_at < ? LIMIT 1", old).fetchone():  # samo czytanie nie czeka na zapis
        conn.execute("DELETE FROM deleted_lists WHERE deleted_at < ?", old)


def entries(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Kosz tej osoby, ostatnio usunięte pierwsze."""
    prune(conn)
    rows = conn.execute("SELECT id, name, track_count, deleted_at, shared, live, strftime('%s', deleted_at) + ? AS ends FROM deleted_lists "
                        "WHERE owner_id = ? ORDER BY id DESC", (KEEP_DAYS * DAY, user_id))
    return [{"id": r["id"], "name": r["name"], "track_count": r["track_count"], "deleted_at": r["deleted_at"],
             "days_left": max(1, math.ceil((r["ends"] - time.time()) / DAY)), "shared": bool(r["shared"]), "live": bool(r["live"])} for r in rows]


def nearly_full(conn: sqlite3.Connection, user_id: int) -> bool:
    """Następne usunięte listy mogą wypchnąć najstarsze przed terminem. Strona o tym uprzedza, bo obiecuje KEEP_DAYS dni."""
    n, size = conn.execute("SELECT COUNT(*), TOTAL(size) FROM deleted_lists WHERE owner_id = ?", (user_id,)).fetchone()
    return n >= 0.8 * ENTRIES_MAX or size >= 0.8 * BYTES_MAX


def purge(conn: sqlite3.Connection, user_id: int, trash_id: int | None = None) -> None:
    """Na stałe: jedna lista albo cały kosz (None)."""
    conn.execute("DELETE FROM deleted_lists WHERE owner_id = ? AND (? IS NULL OR id = ?)", (user_id, trash_id, trash_id))


# --- do kosza -------------------------------------------------------------------

def delete(conn: sqlite3.Connection, list_id: int, promised: bool = False) -> int | None:
    """Usuwa listę i zwraca jej id w koszu; None, gdy kosz jest wyłączony i lista zniknęła na stałe.

    `promised`: właścicielowi obiecano, że będzie mógł ją przywrócić. Gdy to już nieprawda, lista zostaje (lists.Changed).
    """
    with db.transaction(conn):
        on = enabled(conn)
        if promised and not on:
            raise lists.Changed("Administrator wyłączył kosz, więc tej listy nie dałoby się przywrócić. Nic nie usunięto. Zamknij to okno i zdecyduj jeszcze raz.")
        trash_id = _keep(conn, list_id) if on else None
        lists.delete(conn, list_id)
        return trash_id


def _keep(conn: sqlite3.Connection, list_id: int) -> int:
    """Zapisuje wszystko, co zaraz skasuje kaskada: całe wiersze, więc kolumny dodane kiedyś do tych tabel też wejdą do migawki."""
    lst = conn.execute("SELECT * FROM lists WHERE id = ?", (list_id,)).fetchone()
    if lst is None:  # usunięta w innej karcie w tej samej chwili
        raise Gone("Nie znaleziono listy")
    members = _rows(conn, "list_members", list_id)
    data = _pack({"list": dict(lst), "items": _rows(conn, "list_items", list_id), "members": members, "picked": home.load(conn)["list_id"] == list_id})
    comments = [(c["user_id"], _pack(dict(c))) for c in conn.execute(
        "SELECT c.*, (SELECT json_group_array(r.user_id) FROM comment_reports r WHERE r.comment_id = c.id) AS reports "
        "FROM comments c WHERE c.list_id = ? ORDER BY c.id", (list_id,))]
    trash_id = conn.execute(
        "INSERT INTO deleted_lists(owner_id, name, track_count, shared, live, size, deleted_at, data) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
        (lst["owner_id"], lst["name"], lists.summaries(conn, lst["owner_id"], [list_id])[0]["track_count"], bool(members["rows"]),
         lst["rule"] is not None, sum(len(text.encode()) for text in (data, *(c[1] for c in comments))), utcnow(), data)).lastrowid
    conn.executemany("INSERT INTO deleted_list_comments(trash_id, user_id, data) VALUES(?, ?, ?)", [(trash_id, *c) for c in comments])
    conn.execute(_EXTRA, (lst["owner_id"], ENTRIES_MAX, BYTES_MAX))
    return trash_id


def _pack(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _rows(conn: sqlite3.Connection, table: str, list_id: int) -> dict:
    """Nazwy kolumn raz, a nie przy każdym wierszu: lista może mieć tysiące pozycji."""
    found = conn.execute(f"SELECT * FROM {table} WHERE list_id = ?", (list_id,))
    return {"columns": [c[0] for c in found.description], "rows": [list(r) for r in found]}


# --- z kosza --------------------------------------------------------------------

def restore(conn: sqlite3.Connection, user_id: int, trash_id: int, without_full: bool = False) -> int:
    """Odtwarza listę i zwraca jej id. Po przekroczeniu limitu (lists.Full, Crowded) lista zostaje w koszu.

    `without_full`: pomiń współtwórców, którzy mają już komplet wspólnych list. Konta, których już nie ma, są pomijane zawsze.
    """
    with db.transaction(conn):
        prune(conn)
        row = conn.execute("SELECT data FROM deleted_lists WHERE id = ? AND owner_id = ?", (trash_id, user_id)).fetchone()
        if row is None:
            raise Gone("Tej listy nie ma już w koszu")
        saved = json.loads(row["data"])
        lst, items, members = saved["list"], _unpack(saved["items"]), _unpack(saved["members"])
        comments = [json.loads(r["data"]) for r in conn.execute("SELECT data FROM deleted_list_comments WHERE trash_id = ? ORDER BY id", (trash_id,))]
        reports = [json.loads(c.pop("reports")) for c in comments]
        full = _check_limits(conn, user_id, lst, members)
        if full and not without_full:
            names, most = ", ".join(full.values()), f"{lists.MAX_LISTS} list, czyli tyle, ile można"
            raise Crowded(f"{names} współtworzy już {most}. Przywróć listę bez tej osoby albo poproś ją, żeby opuściła jedną z innych list." if len(full) == 1
                          else f"Te osoby współtworzą już po {most}: {names}. Przywróć listę bez nich albo poproś je, żeby opuściły jedną z innych list.")
        people = _present(conn, "users", [i["added_by"] for i in items] + [m["user_id"] for m in members] + sum(reports, []))

        list_id = _insert(conn, "lists", _own_ids(conn, "lists", [lst]))
        _insert(conn, "list_items", [{**i, "list_id": list_id, "added_by": i["added_by"] if i["added_by"] in people else None}
                                     for i in _own_ids(conn, "list_items", items)])
        merges.adopt(conn, list_id)
        _insert(conn, "list_members", [{**m, "list_id": list_id} for m in members if m["user_id"] in people and m["user_id"] not in full])
        for comment, who in zip(comments, reports):
            comment_id = _insert(conn, "comments", _own_ids(conn, "comments", [{**comment, "list_id": list_id}]))
            _insert(conn, "comment_reports", [{"comment_id": comment_id, "user_id": u} for u in who if u in people])
        shelf = db.get_setting(conn, home.SETTING, {})
        if saved["picked"] and list_id != lst["id"] and shelf.get("list_id") == lst["id"]:  # „Wybrane przez sklep” zna listę tylko po id
            db.set_setting(conn, home.SETTING, {**shelf, "list_id": list_id})
        conn.execute("DELETE FROM deleted_lists WHERE id = ?", (trash_id,))
        return list_id


def _check_limits(conn: sqlite3.Connection, user_id: int, lst: dict, members: list[dict]) -> dict[int, str]:
    """lists.Full, gdy konto nie ma już miejsca. Zwraca współtwórców, którzy mają komplet wspólnych list: {id: nazwa}."""
    own, live = conn.execute("SELECT COUNT(*), COUNT(rule) FROM lists WHERE owner_id = ?", (user_id,)).fetchone()
    if own >= lists.MAX_LISTS:
        raise lists.Full(f"Masz już {lists.MAX_LISTS} list, czyli tyle, ile można. Usuń jedną z nich i spróbuj ponownie. Ta poczeka w koszu.")
    if lst["rule"] and live >= (limit := live_lists.settings(conn)["limit"]):
        raise lists.Full(f"Limit list, które same się uzupełniają, to {limit} na konto. Usuń jedną z nich albo zamień ją na zwykłą listę "
                         "i spróbuj ponownie. Ta poczeka w koszu.")
    return dict(conn.execute("SELECT u.id, u.name FROM json_each(?) j JOIN users u ON u.id = j.value "
                             "WHERE (SELECT COUNT(*) FROM list_members m WHERE m.user_id = u.id) >= ? ORDER BY u.name",
                             (json.dumps([m["user_id"] for m in members]), lists.MAX_LISTS)).fetchall())


def _unpack(kept: dict) -> list[dict]:
    return [dict(zip(kept["columns"], row)) for row in kept["rows"]]


def _present(conn: sqlite3.Connection, table: str, ids: list[int | None]) -> set[int]:
    """Które z tych id są teraz w tabeli."""
    return {r[0] for r in conn.execute(f"SELECT id FROM {table} WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}


def _own_ids(conn: sqlite3.Connection, table: str, rows: list[dict]) -> list[dict]:
    """Wiersze wracają pod swoje dawne id, więc stare adresy działają; zajęte id zastąpi nowe."""
    taken = _present(conn, table, [r["id"] for r in rows])
    return [{**r, "id": None if r["id"] in taken else r["id"]} for r in rows]


def _insert(conn: sqlite3.Connection, table: str, rows: list[dict]) -> int | None:
    """Zwraca id ostatniego wiersza. Kolumny, których nie było w chwili usunięcia, dostają wartość domyślną."""
    if not rows:
        return None
    known = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    columns = [c for c in rows[0] if c in known]
    conn.executemany(f"INSERT INTO {table}({', '.join(columns)}) VALUES({', '.join('?' * len(columns))})", [[r[c] for c in columns] for r in rows])
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]
