"""Panel użytkowników: lista kont, liczby, zmiany administratora i ich dziennik. Kontrakt: docs/API.md, „Zarządzanie kontami”.

Historii słuchania ani treści list administrator nie widzi, tylko ich liczbę.
"""
from __future__ import annotations

import secrets
import sqlite3
import time

from . import access, accounts, auth, db, groups
from .text import fold

ACTIVE_DAYS, LOG_MAX, BULK_MAX = 30, 1000, 500
IMPORT_LINK_TTL = 7 * 24 * 3600  # rozesłanie wielu linków trwa dłużej niż jednego
NO_USER = "Nie znaleziono konta"
OWN = "To Twoje konto. Rolę, blokadę i usunięcie może zmienić tylko inny administrator."
ALWAYS_FULL = "Administrator zawsze ma pełny dostęp"
NO_LIMIT = "Administrator nie ma limitu pobrań"
NO_GROUP = "Administrator nie należy do grup, bo zawsze ma pełny dostęp"
NO_HELPER = "Administrator może wszystko, co pomocnik"
IN_GROUP = "Dostęp tego konta ustala grupa. Zmień grupę albo najpierw wypisz z niej konto."


class Refused(Exception):
    """Tej zmiany nie wolno zrobić; `args[0]` to powód dla człowieka."""


# --- odczyt ---------------------------------------------------------------------

FILTERS = {
    "role": {"user": "role = 'user' AND NOT helper", "helper": "role = 'user' AND helper", "admin": "role = 'admin'"},
    "access": {"full": access.FULL_SQL, "demo": f"NOT {access.FULL_SQL}"},
    "blocked": {True: "blocked", False: "NOT blocked"},
    "activity": {"active": "last_active >= :since", "inactive": "last_active < :since", "never": "last_active IS NULL"},
}
SORTS = {"oldest": "id", "newest": "id DESC", "name": "fold(name), id", "active": "last_active DESC, id DESC"}  # NULL na końcu


def _since(days: int = ACTIVE_DAYS) -> str:
    return accounts.iso(time.time() - days * 24 * 3600)


def page(conn: sqlite3.Connection, q: str, filters: dict, sort: str, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    """`filters`: klucze jak w FILTERS, None = bez filtra. Szuka jak katalog: bez polskich znaków i wielkości liter."""
    words = set(fold(q).split())

    def found(name: str, email: str) -> bool:
        text = fold(f"{name} {email}")
        return all(w in text for w in words)

    conn.create_function("fold", 1, fold, deterministic=True)
    conn.create_function("found", 2, found, deterministic=True)
    group = filters.pop("group", None)  # 0 = bez grupy
    where = " AND ".join([FILTERS[k][v] for k, v in filters.items() if v is not None] + (["group_id IS :group"] if group is not None else []) + (["found(name, email)"] if words else [])) or "1"
    params = {"since": _since(), "today": access.today(), "group": group or None, "limit": limit, "offset": offset}
    total = conn.execute(f"SELECT COUNT(*) FROM users WHERE {where}", params).fetchone()[0]
    return total, conn.execute(f"SELECT * FROM users WHERE {where} ORDER BY {SORTS[sort]} LIMIT :limit OFFSET :offset", params).fetchall()


def summary(conn: sqlite3.Connection, days: int = ACTIVE_DAYS) -> dict[str, int]:
    """Każda liczba zgadza się z odpowiednim filtrem listy; `days`: okres dla `new` i `active`."""
    row = conn.execute(f"SELECT COUNT(*), SUM(created_at >= :since), SUM(last_active >= :since), SUM({access.FULL_SQL}), SUM(blocked) FROM users",
                       {"since": _since(days), "today": access.today()}).fetchone()
    return dict(zip(("total", "new", "active", "full", "blocked"), (n or 0 for n in row)))


def counts(conn: sqlite3.Connection, user_id: int) -> dict[str, int]:
    row = conn.execute("SELECT (SELECT COUNT(*) FROM favorites WHERE user_id = :id), (SELECT COUNT(*) FROM lists WHERE owner_id = :id), "
                       "(SELECT COUNT(*) FROM comments WHERE user_id = :id), (SELECT COUNT(*) FROM request_votes WHERE user_id = :id)",
                       {"id": user_id}).fetchone()
    return dict(zip(("favorites", "lists", "comments", "requests"), row))


# --- dziennik -------------------------------------------------------------------

def _log(conn: sqlite3.Connection, actor: sqlite3.Row, action: str, target: sqlite3.Row, detail: str | None = None) -> None:
    log(conn, actor, action, target["name"], detail)


def log(conn: sqlite3.Connection, actor: sqlite3.Row, action: str, target: str, detail: str | None = None) -> None:
    """W transakcji zmiany, której dotyczy."""
    conn.execute("INSERT INTO account_log(at, actor, action, target, detail) VALUES(?, ?, ?, ?, ?)",
                 (accounts.utcnow(), actor["name"], action, target, detail))
    conn.execute("DELETE FROM account_log WHERE id <= (SELECT MAX(id) FROM account_log) - ?", (LOG_MAX,))


def log_page(conn: sqlite3.Connection, limit: int, offset: int) -> tuple[int, list[sqlite3.Row]]:
    return (conn.execute("SELECT COUNT(*) FROM account_log").fetchone()[0],
            conn.execute("SELECT id, at, actor, action, target, detail FROM account_log ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall())


# --- zmiany; `actor` to administrator, który je robi ------------------------------

_ACTIONS = {("role", "admin"): "role_admin", ("role", "user"): "role_user", ("blocked", True): "blocked", ("blocked", False): "unblocked",
            ("helper", True): "helper_on", ("helper", False): "helper_off"}


def _until(columns: dict) -> str | None:
    return f"do {access.day_name(columns['access_until'])}" if columns.get("access_until") else None


def apply(conn: sqlite3.Connection, user: sqlite3.Row, changes: dict, actor: sqlite3.Row) -> bool:
    """`changes`: kolumny `users`. Czy coś się zmieniło; zmiana, która już obowiązuje, nie trafia do dziennika."""
    if "group_id" in changes:
        joined = groups.join(conn, changes["group_id"])
        if joined is None:
            raise Refused(groups.GONE)
        changes = {**changes, **joined}
    elif user["group_id"] and changes.keys() & set(groups.ACCESS):
        raise Refused(IN_GROUP)
    if changes.get("role", user["role"]) == "admin":
        if changes.get("group_id"):
            raise Refused(NO_GROUP)
        if changes.get("helper"):
            raise Refused(NO_HELPER)
        if user["group_id"]:  # awans na administratora
            changes = {**changes, **groups.join(conn, None)}
        changes = {**changes, "helper": False}
    new = {k: v for k, v in changes.items() if user[k] != v}
    if user["id"] == actor["id"] and new.keys() & {"role", "blocked", "helper"}:
        raise Refused(OWN)
    if changes.get("role", user["role"]) == "admin":
        if changes.get("access_until"):
            raise Refused(ALWAYS_FULL)
        if changes.get("dl_limit"):
            raise Refused(NO_LIMIT)
    accounts.set_columns(conn, user["id"], new)
    for change in new.items():
        if change in _ACTIONS and not (change[0] == "helper" and "role" in new):  # przy zmianie roli wystarczy jeden wpis
            _log(conn, actor, _ACTIONS[change], user)
    if new.keys() & {"group_id", "group_since"}:
        if changes["group_id"]:
            _log(conn, actor, "group_on", user, f"„{groups.get(conn, changes['group_id'])['name']}”")
            return True  # dostęp i limit wynikają z grupy, bez osobnych wpisów
        _log(conn, actor, "group_off", user)
    if new.keys() & {"can_download", "access_until"}:
        _log(conn, actor, "access_on" if changes["can_download"] else "access_off", user, _until(changes))
    if new.keys() & {"dl_limit", "dl_period"}:
        limit = changes["dl_limit"]
        _log(conn, actor, "limit_on" if limit else "limit_off", user, access.limit_name(limit, changes["dl_period"]) if limit else None)
    if new.get("blocked"):
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    return bool(new)


def update(conn: sqlite3.Connection, user_id: int, changes: dict, actor: sqlite3.Row) -> sqlite3.Row | None:
    """`changes`: podzbiór role, blocked i kolumn dostępu (users_api.columns). Refused i LastAdmin cofają całą zmianę."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return None
        apply(conn, user, changes, actor)
        accounts.check_admins(conn)
        return accounts.get(conn, user_id)


def update_many(conn: sqlite3.Connection, ids: list[int], changes: dict, actor: sqlite3.Row) -> dict:
    """`changes`: jedna zmiana, czyli dostęp, limit albo blokada. Odmowa dotyczy jednego konta, a pozostałe się zmieniają; błąd bazy cofa wszystko."""
    out: dict = {"changed": 0, "unchanged": 0, "failed": []}
    with db.transaction(conn):
        for user_id in dict.fromkeys(ids):
            user = accounts.get(conn, user_id)
            conn.execute("SAVEPOINT one")
            try:
                if user is None:
                    raise Refused(NO_USER)
                if user["role"] == "admin" and "can_download" in changes:
                    if not changes["can_download"] or changes["access_until"]:
                        raise Refused(ALWAYS_FULL)
                    changed = False
                else:
                    changed = apply(conn, user, changes, actor)
                    accounts.check_admins(conn)
                out["changed" if changed else "unchanged"] += 1
            except (Refused, accounts.LastAdmin) as e:
                conn.execute("ROLLBACK TO one")
                out["failed"].append({"id": user_id, "name": user["name"] if user else None,
                                      "reason": e.args[0] if isinstance(e, Refused) else accounts.LAST_ADMIN})
            conn.execute("RELEASE one")
    return out


def create(conn: sqlite3.Connection, email: str, name: str, role: str, grant: dict, actor: sqlite3.Row) -> tuple[sqlite3.Row, str, int] | None:
    """(konto, token linku, ważność linku). Hasło ustawia sobie właściciel; do tego czasu konto ma losowe, którego nikt nie zna.
    `grant`: kolumny dostępu. None, gdy adres jest zajęty."""
    hashed = auth.hash_password(secrets.token_urlsafe(32))  # wolne PBKDF2 przed blokadą bazy
    try:
        with db.transaction(conn):
            user_id = accounts.insert(conn, email, name, hashed, role)
            accounts.set_columns(conn, user_id, grant)
            user = accounts.get(conn, user_id)
            until = _until(grant)
            detail = ["jako pomocnik" if grant.get("helper") else "", f"z pełnym dostępem {until}" if until else ""]
            _log(conn, actor, "created", user, " ".join(filter(None, detail)) or None)
            return user, *accounts.make_reset(conn, user_id)
    except sqlite3.IntegrityError:
        return None


def check_import(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """Konta z arkusza po kolei: {email, name, group, group_id, error}. Grupa jest po nazwie, bez wielkości liter i polskich znaków."""
    known = {fold(name): (group_id, name) for group_id, name in groups.names(conn).items()}
    seen, out = set(), []
    for r in rows:
        email, name, asked = accounts.normalize_email(r["email"]), accounts.clean(r["name"]) or "", r["group"].strip()
        group_id, group = known.get(fold(asked), (None, asked or None)) if asked else (None, None)
        error = accounts.profile_error(email, name)
        if not error and email in seen:
            error = "Ten adres jest w pliku wcześniej"
        if not error and accounts.by_email(conn, email):
            error = "Ten adres ma już konto"
        if not error and asked and group_id is None:
            error = f"Nie ma grupy „{asked}”"
        if not error:
            seen.add(email)
        out.append({"email": email, "name": name, "group": group, "group_id": group_id, "error": error})
    return out


def create_many(conn: sqlite3.Connection, rows: list[dict], actor: sqlite3.Row) -> list[dict] | None:
    """Wszystkie konta albo żadne: None, gdy któregoś nie da się już dodać. Hasło każdy ustawia sobie sam, swoim linkiem.

    Do tego czasu jest nim losowy ciąg, którego nikt nie zna, więc jeden skrót wystarczy dla całego pliku. Osobne liczyłyby się minutę.
    """
    hashed = auth.hash_password(secrets.token_urlsafe(32))
    with db.transaction(conn):
        checked = check_import(conn, rows)
        if any(r["error"] for r in checked):
            return None
        made, usual = [], access.new_account(conn)
        for r in checked:
            user_id = accounts.insert(conn, r["email"], r["name"], hashed, "user")
            accounts.set_columns(conn, user_id, groups.join(conn, r["group_id"]) if r["group_id"] else usual)
            token, expires_at = accounts.make_reset(conn, user_id, IMPORT_LINK_TTL)
            made.append({"id": user_id, "name": r["name"], "email": r["email"], "group": r["group"], "token": token, "expires_at": expires_at})
        n = len(made)
        log(conn, actor, "created", made[0]["name"] if n == 1 else f"{n} {'konta' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 'kont'}", "z pliku")
        return made


def reset_link(conn: sqlite3.Connection, user_id: int, actor: sqlite3.Row) -> tuple[str, int] | None:
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return None
        _log(conn, actor, "reset_link", user)
        return accounts.make_reset(conn, user_id)


def end_sessions(conn: sqlite3.Connection, user_id: int, token: str | None, actor: sqlite3.Row) -> bool:
    """`token`: sesja administratora. Na własnym koncie zostaje, żeby nie wylogował sam siebie."""
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return False
        if accounts.close_other_sessions(conn, user_id, token):
            _log(conn, actor, "sessions_ended", user)
        return True


def delete(conn: sqlite3.Connection, user_id: int, actor: sqlite3.Row) -> bool:
    with db.transaction(conn):
        user = accounts.get(conn, user_id)
        if user is None:
            return False
        if user_id == actor["id"]:
            raise Refused(OWN)
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        accounts.check_admins(conn)
        _log(conn, actor, "deleted", user)
        return True
