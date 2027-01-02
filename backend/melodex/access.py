"""Kto dostaje pełne utwory i ile może pobrać. Reguła dostępu: docs/KONTA.md, decyzja D34.

Jedyne miejsce, które decyduje o dostępie konta (`full`, `FULL_SQL`), terminie i limicie pobrań (`charge`). Nic nie działa w tle:
o terminie i limicie rozstrzyga zegar serwera w chwili żądania. Dzień i miesiąc liczą się w strefie serwera (kontener ma strefę hosta),
a `access_until` to ostatni dzień dostępu, liczony w całości, do północy.

Lista endpointów z pełnymi utworami jest jedna i sprawdza ją zależność całej aplikacji (main.create_app), więc moduły z endpointami
nie muszą o niej wiedzieć. Nowy endpoint z dźwiękiem trzeba dopisać tutaj; pilnuje tego test_access.py, który zna każdą trasę aplikacji.
Jeśli oddaje plik do pobrania, musi też wołać charge(); pilnuje tego test_limits.py.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import accounts, db, groups, journal, preview

# 403 bez pełnego dostępu. /api/tracks/{id}/stream nie jest tutaj, bo zamiast całości oddaje demo.
FULL_ONLY = frozenset({
    ("GET", "/api/tracks/{track_id}/download"),
    ("POST", "/api/download/zip"),
    ("POST", "/api/tracks/{track_id}/pitch"),
    ("GET", "/api/tracks/{track_id}/pitch/{semitones}/stream"),
    ("GET", "/api/tracks/{track_id}/pitch/{semitones}/download"),
    ("POST", "/api/tracks/{track_id}/stems"),
    ("GET", "/api/tracks/{track_id}/stems/{stem}/stream"),
    ("GET", "/api/tracks/{track_id}/stems/mix/stream"),
    ("GET", "/api/tracks/{track_id}/stems/mix_level/stream"),
    ("GET", "/api/tracks/{track_id}/karaoke"),
    ("GET", "/api/tracks/{track_id}/beats"),
    ("POST", "/api/tracks/{track_id}/mixes"),
    ("GET", "/api/tracks/{track_id}/mixes/{name}"),
    ("GET", "/api/tracks/{track_id}/mixes/{name}/file"),
    ("GET", "/api/tracks/{track_id}/mixes/{name}/stream"),
    ("POST", "/api/tracks/{track_id}/arranged"),
    ("GET", "/api/tracks/{track_id}/arranged/{name}"),
    ("GET", "/api/tracks/{track_id}/arranged/{name}/stream"),
    ("GET", "/api/tracks/{track_id}/arranged/{name}/file"),
    ("POST", "/api/tracks/{track_id}/retimed"),
    ("GET", "/api/tracks/{track_id}/retimed/{name}"),
    ("GET", "/api/tracks/{track_id}/retimed/{name}/stream"),
    ("GET", "/api/tracks/{track_id}/retimed/{name}/file"),
    ("POST", "/api/tracks/{track_id}/clean"),
    ("GET", "/api/tracks/{track_id}/instruments"),
    ("POST", "/api/tracks/{track_id}/instruments"),
    ("GET", "/api/tracks/{track_id}/instruments/{name}/stream"),
    ("GET", "/api/tracks/{track_id}/instruments/{name}/download"),
    ("GET", "/api/tracks/{track_id}/stems/{stem}/download"),
})
NO_ACCESS = "Pełne utwory i pobieranie wymagają zgody administratora"
AGAIN = timedelta(hours=24)  # tyle po pobraniu ten sam plik jest za darmo, także gdy w tym czasie zaczął się nowy dzień lub miesiąc
NEW_ACCOUNT = {"can_download": False, "days": None, "download_limit": None, "group_id": None}


async def guard(request: Request) -> None:
    method = "GET" if request.method == "HEAD" else request.method
    if (method, request.scope["route"].path) in FULL_ONLY and not await run_in_threadpool(_allowed, request):
        raise HTTPException(403, NO_ACCESS)
    if method not in preview.READS:
        await run_in_threadpool(preview.refuse, request)
        await journal.prepare(request)


def _allowed(request: Request) -> bool:
    from .main import has_full_access  # main importuje ten moduł

    with db.closing(db.connect(request.app.state.settings.db_path)) as conn:
        return has_full_access(request, conn)


# --- termin ---------------------------------------------------------------------

def now() -> datetime:
    return datetime.now()  # bez strefy, czyli według zegara serwera


def today() -> str:
    return now().date().isoformat()


FULL_SQL = "(role = 'admin' OR (can_download AND (access_until IS NULL OR access_until >= :today)))"  # to samo co full(); :today = today()


def full(user: sqlite3.Row) -> bool:
    return user["role"] == "admin" or bool(user["can_download"] and (user["access_until"] is None or user["access_until"] >= today()))


def new_account(conn: sqlite3.Connection) -> dict:
    """Kolumny `users`, z którymi zaczyna nowe zwykłe konto (Ustawienia → Użytkownicy)."""
    rule = {**NEW_ACCOUNT, **db.get_setting(conn, "accounts", {}).get("new_access", {})}
    if rule["group_id"] and (joined := groups.join(conn, rule["group_id"])):
        return joined
    until = (now().date() + timedelta(days=rule["days"])).isoformat() if rule["can_download"] and rule["days"] else None
    return {"can_download": rule["can_download"], "access_until": until, **limit_columns(rule["download_limit"])}


# --- limit pobrań ---------------------------------------------------------------

def limit_columns(limit: dict | None) -> dict:
    return {"dl_limit": limit["count"], "dl_period": limit["period"]} if limit else {"dl_limit": None, "dl_period": None}


def limit_of(user: sqlite3.Row) -> dict | None:
    return None if user["role"] == "admin" or user["dl_limit"] is None else {"count": user["dl_limit"], "period": user["dl_period"]}


def limit_name(count: int, period: str) -> str:
    return f"{count} na {'dzień' if period == 'day' else 'miesiąc'}"


def day_name(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m.%Y")


def _utc(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _period(period: str) -> tuple[datetime, datetime]:
    """Bieżący dzień albo miesiąc kalendarzowy: początek i początek następnego."""
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return start, start + timedelta(days=1)
    start = start.replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1)


def quota(conn: sqlite3.Connection, user: sqlite3.Row) -> dict | None:
    """Ile pobrań zostało w tym dniu lub miesiącu; None = bez limitu."""
    limit = limit_of(user)
    if limit is None:
        return None
    start, end = _period(limit["period"])
    used = conn.execute("SELECT COUNT(*) FROM download_log WHERE user_id = ? AND at >= ?", (user["id"], _utc(start))).fetchone()[0]
    return {**limit, "used": used, "left": max(0, limit["count"] - used), "resets_at": _utc(end)}


def charge(request: Request, conn: sqlite3.Connection, items: list[str], *, check: bool = False) -> None:
    """Zalicza pliki do limitu konta tuż przed wysłaniem; 429, gdy się nie mieszczą, i wtedy nie zalicza żadnego.

    `items`: „track:5”, „pitch:5:-2”, „stem:5:vocals”, „mix:5:0v30i100”. Liczy się plik, nie żądanie: raz zaliczony można w tym samym okresie pobrać
    jeszcze raz, wznowić albo ściągać w kawałkach. Dlatego każde żądanie o treść musi tędy przejść, niezależnie od nagłówka Range.
    Sprawdzenie i zapis to jedna transakcja, więc równoległe żądania czekają na siebie. `check` i HEAD tylko sprawdzają.
    """
    from .main import current_user  # main importuje ten moduł

    user = current_user(request, conn)
    if user is None or limit_of(user) is None or preview.fake(user):  # bez konta można tu dojść tylko przed założeniem konta administratora
        return
    with db.transaction(conn):
        user = accounts.get(conn, user["id"])  # administrator mógł właśnie coś zmienić
        if user is None or user["blocked"] or not full(user):
            raise HTTPException(403, NO_ACCESS)
        left = quota(conn, user)
        if left is None:
            return
        at, start = now(), _period(left["period"])[0]
        since = min(_utc(start), _utc(at - AGAIN))
        known = {r["item"] for r in conn.execute("SELECT item FROM download_log WHERE user_id = ? AND at >= ?", (user["id"], since))}
        new = [i for i in dict.fromkeys(items) if i not in known]
        if len(new) > left["left"]:
            raise _over(left, len(new))
        if check or request.method == "HEAD" or not new:
            return
        conn.executemany("INSERT INTO download_log(user_id, item, at) VALUES(?, ?, ?)", [(user["id"], i, _utc(at)) for i in new])
        conn.execute("DELETE FROM download_log WHERE user_id = ? AND at < ?", (user["id"], _utc(at - timedelta(days=40))))


def _over(left: dict, wanted: int) -> HTTPException:
    name, end = limit_name(left["count"], left["period"]), _period(left["period"])[1]
    when = f"{end:%d.%m.%Y}"
    text = (f"Limit pobrań jest wyczerpany ({name}). Następne od {when}." if not left["left"] else
            f"Za dużo utworów naraz: {wanted}, a w limicie zostało {left['left']} ({name}). Zaznacz mniej albo poczekaj do {when}.")
    return HTTPException(429, text, headers={"Retry-After": str(max(1, int((end - now()).total_seconds())))})
