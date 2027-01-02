"""Podział na głosy: kto śpiewa który wers w karaoke. Kontrakt: docs/API.md, „Podział na głosy”.

Podział należy do konta i nikt inny go nie widzi. Zapisujemy go razem z treścią wersów, więc po poprawce tekstu zostaje przy tych, które się nie zmieniły.
"""
from __future__ import annotations

import json
import sqlite3
from difflib import SequenceMatcher

from .accounts import utcnow
from .loops import _CONTROL

NAME_MAX, LINES_MAX = 30, 2000
NOBODY, BOTH = 0, 3               # 1 i 2 to pierwsza i druga osoba


class Changed(Exception):
    """Tekst ma teraz inną liczbę wersów niż ten, który podzielono."""


def clean_names(names: list[str]) -> list[str]:
    out = [" ".join(_CONTROL.sub(" ", n).split()) for n in names]
    if any(len(n) > NAME_MAX for n in out):
        raise ValueError(f"Imię może mieć najwyżej {NAME_MAX} znaków")
    return out


def _fit(saved: list[list], texts: list[str]) -> list[int]:
    """Podział przeniesiony na obecny tekst; nowy albo zmieniony wers jest niczyj."""
    if [s[0] for s in saved] == texts:
        return [s[1] for s in saved]
    out = [NOBODY] * len(texts)
    for a, b, n in SequenceMatcher(None, [s[0] for s in saved], texts, autojunk=False).get_matching_blocks():
        out[b:b + n] = [s[1] for s in saved[a:a + n]]
    return out


def of_track(conn: sqlite3.Connection, user_id: int, track_id: int, texts: list[str]) -> dict | None:
    row = conn.execute("SELECT names, parts FROM duets WHERE user_id = ? AND track_id = ?", (user_id, track_id)).fetchone()
    if row is None:
        return None
    parts = _fit(json.loads(row["parts"]), texts)
    return {"names": json.loads(row["names"]), "parts": parts} if any(parts) else None


def save(conn: sqlite3.Connection, user_id: int, track_id: int, names: list[str], parts: list[int], texts: list[str]) -> dict | None:
    names = clean_names(names)
    if len(parts) != len(texts):
        raise Changed()
    if not any(parts):
        remove(conn, user_id, track_id)
        return None
    conn.execute("INSERT INTO duets(user_id, track_id, names, parts, updated_at) VALUES(?, ?, ?, ?, ?) ON CONFLICT(user_id, track_id) DO UPDATE SET "
                 "names = excluded.names, parts = excluded.parts, updated_at = excluded.updated_at",
                 (user_id, track_id, json.dumps(names), json.dumps(list(zip(texts, parts))), utcnow()))
    return of_track(conn, user_id, track_id, texts)


def remove(conn: sqlite3.Connection, user_id: int, track_id: int) -> None:
    conn.execute("DELETE FROM duets WHERE user_id = ? AND track_id = ?", (user_id, track_id))
