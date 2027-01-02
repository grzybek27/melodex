"""Dostęp do pełnych utworów: każda trasa aplikacji ma tu świadomie wybraną regułę."""
from __future__ import annotations

import io
import zipfile
import os
from itertools import product

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Mount

from melodex import access, demo, helpers, mixes, processing
from test_accounts import OLA, accounts, admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import PASSWORD, by_title, client, library, tracks  # noqa: F401 — fixtures

# Nowa trasa zatrzyma test_every_route_is_classified. Zanim dopiszesz ją tutaj, sprawdź, czy może oddać dźwięk albo plik utworu:
#   open  = dane bez dźwięku, dla każdego            demo = dźwięk, ale bez dostępu wyłącznie krótki fragment
#   full  = pełny utwór, 403 bez dostępu (dopisz też do access.FULL_ONLY)
#   user  = wymaga konta (401)                       admin = tylko administrator (401 gość, 403 zwykłe konto i pomocnik)
#   staff:<dział> = administrator i pomocnik, któremu administrator zostawił ten dział (helpers.AREAS); reszta jak przy admin
T = "/api/tracks/{track_id}"
ROUTES = {
    "open": ["GET /api/openapi.json", "GET /api/docs", "GET /docs/oauth2-redirect", "GET /api/health", "GET /api/tracks", "GET /api/categories",
             f"GET {T}", f"GET {T}/versions", f"GET {T}/similar", f"GET {T}/matches", f"GET {T}/pitch", f"GET {T}/pitch/{{semitones}}", f"GET {T}/cover", f"GET {T}/waveform",
             f"POST {T}/play", f"GET {T}/key", f"GET {T}/bpm", f"GET {T}/voice", f"GET {T}/demo/info", f"GET {T}/clean", f"GET {T}/stems", "GET /api/artists", "GET /api/suggest", "POST /api/search/missing", "GET /api/genres", "GET /api/stats",
             "GET /api/shared", "GET /api/shared/{token}", "GET /api/invites/{token}", "GET /api/stems", "GET /api/admin/me", "POST /api/admin/setup", "POST /api/admin/login", "POST /api/admin/logout",
             "GET /api/auth/me", "POST /api/auth/setup", "POST /api/auth/register", "POST /api/auth/login", "POST /api/auth/logout", "POST /api/auth/reset",
             "POST /api/auth/forgot", "GET /api/users/{user_id}/avatar", f"GET {T}/comments", "GET /api/shared/{token}/comments",
             "GET /api/home", "GET /api/packs", "GET /api/packs/{pack_id}", "GET /api/packs/{pack_id}/cover", "GET /api/pages", "GET /api/pages/{slug}", "GET /api/brand", "GET /api/brand/logo", "GET /api/brand/icon/{kind}", "GET /api/brand/style.css",
             "GET /u/{track_id}", "GET /tv", "POST /api/tv", "POST /api/tv/sync", "DELETE /api/tv", "GET /api/tv/lines", "GET /api/tv/audio/{track_id}/{semitones}",  # ekran karaoke; bez połączenia z kontem 401 albo 409 (test_tv.py)
             "GET /api/full/{token}", "GET /api/full/{token}/cover", "POST /api/full/{token}/listen", "GET /api/full/{token}/stream",  # cały utwór, ale tylko z ważnym linkiem i przepustką (test_track_links.py)
             "GET /api/digest/unsubscribe/{token}", "POST /api/digest/unsubscribe/{token}"],
    "demo": [f"GET {T}/stream", f"GET {T}/demo"],
    "full": [f"GET {T}/download", "POST /api/download/zip", f"POST {T}/pitch", f"GET {T}/pitch/{{semitones}}/stream",
             f"GET {T}/pitch/{{semitones}}/download", f"POST {T}/stems", f"GET {T}/instruments", f"POST {T}/instruments", f"GET {T}/instruments/{{name}}/stream", f"GET {T}/instruments/{{name}}/download", f"GET {T}/stems/{{stem}}/stream", f"GET {T}/stems/{{stem}}/download",
             f"GET {T}/stems/mix/stream", f"GET {T}/stems/mix_level/stream", f"GET {T}/karaoke", f"GET {T}/beats", f"POST {T}/retimed", f"GET {T}/retimed/{{name}}", f"GET {T}/retimed/{{name}}/stream", f"GET {T}/retimed/{{name}}/file", f"POST {T}/arranged", f"GET {T}/arranged/{{name}}", f"GET {T}/arranged/{{name}}/stream", f"GET {T}/arranged/{{name}}/file", f"POST {T}/mixes", f"GET {T}/mixes/{{name}}", f"GET {T}/mixes/{{name}}/file",
             f"GET {T}/mixes/{{name}}/stream", f"POST {T}/clean"],
    "user": ["PUT /api/auth/password", "GET /api/me/library", "GET /api/me/favorites", "PUT /api/me/favorites/{track_id}",
             "DELETE /api/me/favorites/{track_id}", "GET /api/lists", "POST /api/lists", "GET /api/lists/{list_id}", "PATCH /api/lists/{list_id}",
             "DELETE /api/lists/{list_id}", "POST /api/lists/{list_id}/items", "DELETE /api/lists/{list_id}/items", "GET /api/lists/{list_id}/stage", "PATCH /api/lists/{list_id}/items/{item_id}",
             "PUT /api/lists/{list_id}/order", "DELETE /api/lists/{list_id}/membership", "POST /api/lists/match", "POST /api/lists/paste", "POST /api/lists/{list_id}/smart-order", "POST /api/live-lists", "POST /api/live-lists/preview", "PUT /api/live-lists/{list_id}", "POST /api/live-lists/{list_id}/freeze", "GET /api/lists/{list_id}/share",
             "GET /api/me/deleted-lists", "POST /api/me/deleted-lists/{entry_id}/restore", "DELETE /api/me/deleted-lists/{entry_id}", "DELETE /api/me/deleted-lists",
             "PATCH /api/lists/{list_id}/share", "POST /api/lists/{list_id}/share/link", "POST /api/lists/{list_id}/share/invite",
             "DELETE /api/lists/{list_id}/share/invite", "DELETE /api/lists/{list_id}/share/members/{user_id}", "POST /api/invites/{token}",
             f"GET {T}/path", "PATCH /api/me", "GET /api/me/export", "GET /api/me/tv", "POST /api/me/tv", "PUT /api/me/tv", "DELETE /api/me/tv", "GET /api/me/tv/tracks", "DELETE /api/me", "PUT /api/me/email", "PUT /api/me/avatar", "DELETE /api/me/avatar", "GET /api/me/sessions", "GET /api/me/consents", "POST /api/me/consents", "GET /api/me/consents/{page_id}/{version}",
             "DELETE /api/me/sessions", "DELETE /api/me/sessions/{session_id}", "POST /api/me/listened", "GET /api/me/history",
             "DELETE /api/me/history", "PUT /api/me/history/settings", "DELETE /api/me/history/{entry_id}", "GET /api/me/stats",
             "GET /api/me/following", "PUT /api/me/following", "DELETE /api/me/following", "GET /api/me/following/new",
             "POST /api/me/following/seen", "GET /api/me/watches", "POST /api/me/watches", "DELETE /api/me/watches/{watch_id}", "GET /api/me/watches/{watch_id}/new", "POST /api/me/watches/seen", "GET /api/me/prefs", "PUT /api/me/prefs", "DELETE /api/me/prefs", "POST /api/me/prefs/hint", "GET /api/me/genres/new",
             "GET /api/me/inbox", "POST /api/me/inbox/read", "DELETE /api/me/inbox", "DELETE /api/me/inbox/{entry_id}", "GET /api/me/inbox/settings", "PUT /api/me/inbox/settings",
             "GET /api/me/digest", "PUT /api/me/digest", "GET /api/me/recommended", "PUT /api/me/keys/{track_id}", "DELETE /api/me/keys/{track_id}", "GET /api/me/voice", "PUT /api/me/voice", "DELETE /api/me/voice",
             "GET /api/me/arrangements/{track_id}", "POST /api/me/arrangements/{track_id}", "PUT /api/me/arrangements/{track_id}/{item_id}", "DELETE /api/me/arrangements/{track_id}/{item_id}", "PUT /api/me/duets/{track_id}", "DELETE /api/me/duets/{track_id}", "GET /api/me/loops/{track_id}", "POST /api/me/loops/{track_id}", "PUT /api/me/loops/{track_id}/{loop_id}", "DELETE /api/me/loops/{track_id}/{loop_id}",
             f"PUT {T}/rating", f"DELETE {T}/rating", f"POST {T}/comments", f"POST {T}/reports", "POST /api/shared/{token}/comments",
             "DELETE /api/comments/{comment_id}", "POST /api/comments/{comment_id}/report",
             "GET /api/requests/matches", "POST /api/requests", "POST /api/requests/link", "POST /api/requests/batch", "PUT /api/requests/{request_id}/vote", "DELETE /api/requests/{request_id}/vote",
             "GET /api/me/requests", "POST /api/me/requests/seen", "POST /api/me/access-request", "DELETE /api/me/access-request", "POST /api/me/code",
             "GET /api/me/support", "POST /api/me/support", "GET /api/me/support/{thread_id}", "POST /api/me/support/{thread_id}", "POST /api/me/support/{thread_id}/seen", f"POST {T}/demo", f"GET {T}/demo/variants"],
    "admin": ["PUT /api/admin/password", "GET /api/settings/dashboard", "GET /api/scan", "POST /api/scan", "GET /api/settings/navidrome", "PUT /api/settings/navidrome",
              "DELETE /api/settings/navidrome", "GET /api/settings/speaker", "PUT /api/settings/speaker", "DELETE /api/settings/speaker", "POST /api/settings/navidrome/sync", "GET /api/settings", "PUT /api/settings", "GET /api/fs", "GET /api/settings/pitch",
              "PUT /api/settings/pitch", f"PUT {T}/key", f"PUT {T}/bpm", "GET /api/settings/bpm", "GET /api/settings/keys", f"DELETE {T}/stems", "GET /api/settings/stems", "PUT /api/settings/stems",
              "DELETE /api/settings/stems/cache", "GET /api/settings/stems/queue", "GET /api/settings/stems/queue/view", "POST /api/settings/stems/queue/batch", "PUT /api/settings/stems/queue", "DELETE /api/settings/stems/queue",
              "POST /api/settings/stems/queue/{kind}/{key}/first", "DELETE /api/settings/stems/queue/{kind}/{key}",
              "POST /api/settings/stems/models/{model_id}", "DELETE /api/settings/stems/models/{model_id}", "GET /api/settings/stems/service/log",
              "POST /api/settings/stems/service/restart", "GET /api/settings/stems/results", "POST /api/settings/stems/results/batch", "GET /api/settings/stats", "POST /api/settings/stats/reset", "POST /api/settings/stats/undo",
              "GET /api/settings/trends", "GET /api/settings/trends/csv", "GET /api/settings/trends/settings", "PUT /api/settings/trends/settings",
              f"GET {T}/lyrics", f"POST {T}/lyrics", f"PUT {T}/lyrics", f"DELETE {T}/lyrics", "GET /api/settings/lyrics", "PUT /api/settings/lyrics",
              f"PUT {T}/demo", f"DELETE {T}/demo", "GET /api/settings/demo", "PUT /api/settings/demo",
              "GET /api/settings/demo/variants", "PUT /api/settings/demo/variants", "GET /api/settings/processing", "PUT /api/settings/processing",
              "POST /api/settings/processing/run", "DELETE /api/settings/processing/run", "GET /api/users", "POST /api/users", "GET /api/users/summary",
              "GET /api/users/log", "POST /api/users/bulk", "POST /api/users/import/check", "POST /api/users/import", "GET /api/users/{user_id}", "DELETE /api/users/{user_id}/sessions", "PATCH /api/users/{user_id}",
              "DELETE /api/users/{user_id}", "POST /api/users/{user_id}/reset-link", "GET /api/settings/accounts", "PUT /api/settings/accounts",
              "GET /api/settings/status",
              "GET /api/settings/journal", "PUT /api/settings/journal", "GET /api/settings/sharing", "PUT /api/settings/sharing", "POST /api/settings/sharing/{user_id}/fine",
              "GET /api/settings/track-links", "PUT /api/settings/track-links", "POST /api/settings/track-links", "DELETE /api/settings/track-links", "DELETE /api/settings/track-links/{link_id}",
              "GET /api/settings/first-steps", "PUT /api/settings/first-steps",
              "GET /api/settings/link-preview", "PUT /api/settings/link-preview",
              "GET /api/settings/update", "GET /api/settings/update/log", "PUT /api/settings/update", "POST /api/settings/update/run",
              "GET /api/settings/backup", "PUT /api/settings/backup", "POST /api/settings/backup", "POST /api/settings/backup/upload",
              "POST /api/settings/backup/{name}/link", "GET /api/settings/backup/download/{token}", "POST /api/settings/backup/{name}/delete",
              "POST /api/settings/backup/{name}/restore",
              "GET /api/settings/mail", "PUT /api/settings/mail", "DELETE /api/settings/mail", "POST /api/settings/mail/test",
              "GET /api/settings/notices", "PUT /api/settings/notices", "POST /api/settings/notices/test",
              "GET /api/settings/inbox", "PUT /api/settings/inbox", "GET /api/settings/digest", "PUT /api/settings/digest", "GET /api/settings/digest/preview",
              "POST /api/settings/digest/test",
              "GET /api/settings/ending", "PUT /api/settings/ending", "POST /api/settings/ending/extend",
              "GET /api/settings/reports", "PUT /api/settings/reports", "POST /api/settings/reports/done",
              "GET /api/settings/missing", "PUT /api/settings/missing", "DELETE /api/settings/missing", "POST /api/settings/missing/delete",
              "GET /api/settings/joining", "PUT /api/settings/joining",
              "GET /api/settings/joining/codes", "POST /api/settings/joining/codes", "GET /api/settings/joining/codes/{code_id}/uses", "PATCH /api/settings/joining/codes/{code_id}", "DELETE /api/settings/joining/codes/{code_id}",
              "PUT /api/settings/support",
              "DELETE /api/settings/support/threads/{thread_id}",
              "GET /api/settings/broadcasts", "PUT /api/settings/broadcasts", "GET /api/settings/broadcasts/audience",
              "GET /api/settings/broadcasts/sent", "POST /api/settings/broadcasts/sent", "DELETE /api/settings/broadcasts/sent/{broadcast_id}",
              "GET /api/settings/helpers", "PUT /api/settings/helpers", "GET /api/settings/groups", "POST /api/settings/groups", "PUT /api/settings/groups/{group_id}", "DELETE /api/settings/groups/{group_id}",
              "GET /api/settings/live-lists", "PUT /api/settings/live-lists", "GET /api/settings/list-trash", "PUT /api/settings/list-trash", "GET /api/settings/watches", "PUT /api/settings/watches", "GET /api/settings/personal", "PUT /api/settings/personal", "GET /api/settings/home", "PUT /api/settings/home", "GET /api/settings/track-page", "PUT /api/settings/track-page", "PUT /api/settings/notice", "DELETE /api/settings/notice",
              "GET /api/settings/packs", "PUT /api/settings/packs", "PUT /api/settings/packs/order", "POST /api/packs", "PATCH /api/packs/{pack_id}", "DELETE /api/packs/{pack_id}",
              "POST /api/packs/{pack_id}/items", "DELETE /api/packs/{pack_id}/items", "PUT /api/packs/{pack_id}/order", "PUT /api/packs/{pack_id}/cover", "DELETE /api/packs/{pack_id}/cover",
              "GET /api/settings/pages", "PUT /api/settings/pages", "PUT /api/settings/pages/order", "POST /api/settings/pages", "PUT /api/settings/pages/{page_id}", "DELETE /api/settings/pages/{page_id}", "GET /api/settings/pages/{page_id}/versions",
              "PUT /api/settings/brand", "DELETE /api/settings/brand", "GET /api/settings/brand/palette",
              "POST /api/settings/brand/logo", "PUT /api/settings/brand/logo", "DELETE /api/settings/brand/logo",
              f"GET {T}/edits", f"PATCH {T}/edits", f"DELETE {T}/edits", f"GET {T}/edits/cover", f"PUT {T}/cover", f"DELETE {T}/cover", "GET /api/settings/edits",
              f"GET {T}/content", f"PUT {T}/content", f"GET {T}/clean/places", f"PUT {T}/clean/places", "GET /api/settings/content", "POST /api/settings/content/check",
              "GET /api/settings/clean/review", "POST /api/settings/clean/review", "GET /api/settings/content/words", "PUT /api/settings/content/words", "GET /api/settings/content/words/where",
              "POST /api/edits/preview", "PUT /api/edits/cover", "POST /api/edits", "POST /api/edits/undo",
              "GET /api/settings/tidy", "POST /api/settings/tidy", "POST /api/settings/tidy/undo", "POST /api/settings/tidy/skips", "DELETE /api/settings/tidy/skips",
              "GET /api/settings/gaps", "PUT /api/settings/gaps", "GET /api/settings/gaps/{kind}", "GET /api/settings/gaps/{kind}/{track_id}", "POST /api/settings/gaps/cover",
              "POST /api/settings/gaps/skips", "DELETE /api/settings/gaps/skips/{kind}",
              "GET /api/settings/albums", "PUT /api/settings/albums", "POST /api/settings/albums", "POST /api/settings/albums/undo", "POST /api/settings/albums/skips", "DELETE /api/settings/albums/skips",
              "GET /api/settings/albums/compare", "POST /api/settings/albums/compare", "DELETE /api/settings/albums/compare",
              "GET /api/settings/genres", "GET /api/settings/genres/state", "PUT /api/settings/genres", "POST /api/settings/genres", "POST /api/settings/genres/run", "DELETE /api/settings/genres/run",
              "POST /api/settings/genres/undo", "POST /api/settings/genres/skips", "DELETE /api/settings/genres/skips",
              "POST /api/visibility", "GET /api/settings/visibility", "PUT /api/settings/visibility",
              "GET /api/settings/merges", "POST /api/settings/merges", "POST /api/settings/merges/identical", "DELETE /api/settings/merges/{track_id}",
              "GET /api/settings/artist-merges", "POST /api/settings/artist-merges", "DELETE /api/settings/artist-merges",
              "GET /api/settings/filenames", "PUT /api/settings/filenames", "GET /api/settings/filenames/pending", "POST /api/settings/filenames/rename", "GET /api/settings/filenames/history", "DELETE /api/settings/filenames/history", "POST /api/settings/filenames/history/undo",
              "GET /api/settings/files", "GET /api/settings/files/job", "POST /api/settings/files/trash/tracks", "POST /api/settings/files/replace", "GET /api/settings/files/replace/{key}", "PUT /api/settings/files/replace/{key}", "POST /api/settings/files/replace/{key}", "DELETE /api/settings/files/replace/{key}", "POST /api/settings/files/replace/{key}/check", "POST /api/settings/merges/decide", "DELETE /api/settings/quality/kept",
              "PUT /api/settings/files", "POST /api/settings/files/check", "DELETE /api/settings/files/job", "GET /api/settings/files/pending", "POST /api/settings/files/write", "GET /api/settings/files/history", "DELETE /api/settings/files/history", "POST /api/settings/files/history/undo", "GET /api/settings/files/copies", "GET /api/settings/files/trash", "POST /api/settings/files/trash", "PUT /api/settings/files/trash", "POST /api/settings/files/trash/restore", "POST /api/settings/files/trash/delete",
              "GET /api/settings/labels", "POST /api/settings/labels", "PUT /api/settings/labels/order", "PATCH /api/settings/labels/{label_id}", "DELETE /api/settings/labels/{label_id}",
              "POST /api/labels/of", "POST /api/labels/tracks", "GET /api/preview", "PUT /api/preview", "DELETE /api/preview",
              "GET /api/settings/quality", "GET /api/settings/quality/duplicates", "GET /api/settings/quality/damaged", "GET /api/settings/quality/low",
              "GET /api/settings/quality/csv", "GET /api/settings/quality/check", "POST /api/settings/quality/check", "DELETE /api/settings/quality/check",
              "GET /api/settings/sound", "PUT /api/settings/sound", "GET /api/settings/sound/similar", "GET /api/settings/sound/fake", "GET /api/settings/sound/csv",
              "GET /api/settings/sound/check", "POST /api/settings/sound/check", "DELETE /api/settings/sound/check", "POST /api/settings/sound/skips", "DELETE /api/settings/sound/skips",
              "GET /api/settings/uploads", "PUT /api/settings/uploads", "POST /api/settings/uploads/check", "GET /api/uploads", "POST /api/uploads", "GET /api/uploads/{upload_id}",
              "PUT /api/uploads/{upload_id}", "POST /api/uploads/{upload_id}/finish", "DELETE /api/uploads/{upload_id}", "DELETE /api/uploads/tracks/{track_id}"],
    "staff:support": ["GET /api/settings/support", "GET /api/settings/support/threads", "GET /api/settings/support/threads/{thread_id}", "POST /api/settings/support/threads/{thread_id}", "PATCH /api/settings/support/threads/{thread_id}"],
    "staff:requests": ["GET /api/requests/speaker", "GET /api/requests/speaker/status", "PUT /api/requests/speaker", "POST /api/requests/speaker/{action}", "GET /api/requests", "GET /api/requests/artists", "PATCH /api/requests/{request_id}", "POST /api/requests/{request_id}/merge", "DELETE /api/requests/{request_id}"],
    "staff:access": ["GET /api/settings/joining/requests", "POST /api/settings/joining/requests/{user_id}"],
    "staff:comments": ["GET /api/comments/reported", "POST /api/comments/{comment_id}/dismiss"],
}
DEMO = b"ID3 to jest tylko krotkie demo" * 50
STEM = b"cala sciezka wokalu" * 100
PITCHED = b"caly utwor w innej tonacji" * 100


def all_routes(app):
    for r in app.routes:
        if isinstance(r, Mount):
            continue  # statyczne pliki web/
        for method in sorted(r.methods - {"HEAD"}):
            yield method, r.path


def test_every_route_is_classified(client):
    known = {x: kind for kind, items in ROUTES.items() for x in items}
    assert len(known) == sum(map(len, ROUTES.values()))
    found = {f"{m} {p}" for m, p in all_routes(client.app)}
    assert found - set(known) == set(), "nowa trasa: wybierz dla niej regułę w ROUTES"
    assert set(known) - found == set(), "trasa zniknęła: usuń ją z ROUTES"
    assert {f"{m} {p}" for m, p in access.FULL_ONLY} == set(ROUTES["full"])


@pytest.fixture()
def shop(admin, monkeypatch):
    """Sklep po przejęciu konta, z gotowym demem, tonacją +2 i ścieżkami separacji (atrapy plików)."""
    state = admin.app.state
    t = by_title(admin, "Boten Anna")
    monkeypatch.setattr(state.demo, "request", demo.Job)  # nic nie renderuje się naprawdę
    r = admin.put(f"/api/tracks/{t['id']}/demo", json={"start": 0})
    assert r.status_code == 200, r.text
    with accounts.db.closing(accounts.db.connect(admin.app_settings.db_path)) as conn:
        track = state.demo.load(conn, t["id"])
        state.demo.path_for(track, state.demo.plan(track, 30), 0).write_bytes(DEMO)
        row = dict(conn.execute("SELECT * FROM tracks WHERE id = ?", (t["id"],)).fetchone())
        state.clean.save_edits(conn, row, {"add": [[0.2, 0.6, "vulgar"]]})
        muted = state.clean.spec(conn, row, mixes.Spec(0, (100, 100), 1))
    state.pitch.path_for(row, 2).write_bytes(PITCHED)
    state.pitch.path_for(row, 0, "_arr-" + "0" * 16).write_bytes(PITCHED)
    state.pitch.path_for(row, 0, "_tempo-900").write_bytes(PITCHED)
    job = {"status": "ready", "progress": 1, "error": None, "queue_position": 0, "files": {s: {"size": len(STEM), "ext": "mp3"} for s in ("vocals", "instrumental")}}
    for spec in (mixes.Spec(2), mixes.Spec(0, (0, 100)), muted):
        state.pitch.path_for(row, spec.semitones, mixes.suffix(spec, job), mixes.extension(spec, row)).write_bytes(PITCHED)
    monkeypatch.setattr(state.stems, "status", lambda: {"mix": True})
    monkeypatch.setattr(state.stems, "job", lambda track: job)
    monkeypatch.setattr(state.stems, "order", lambda track, model=None, again=False: job)
    without = {**job, "files": {s: {"size": len(STEM), "ext": "mp3"} for s in ("no_drums", "no_bass")}}
    monkeypatch.setattr(state.stems, "instruments", lambda track: without)
    monkeypatch.setattr(state.stems, "order_instruments", lambda track: without)
    with accounts.db.closing(accounts.db.connect(admin.app_settings.db_path)) as conn:
        processing.set_features(conn, {"instruments": True})
    monkeypatch.setattr(state.stems, "open_file", lambda *a: (200, {"content-type": "audio/mpeg"}, iter([STEM])))
    admin.track, admin.path = t, row["path"]
    with open(row["path"], "rb") as f:
        admin.whole = f.read()
    return admin


def request(c, method, path, track_id, **kw):
    url = path.format(track_id=track_id, semitones=2, stem="vocals", list_id=1, user_id=999, token="zmyslony", action="next", session_id=999, entry_id=999, comment_id=999, group_id=999, pack_id=999, code_id=999, thread_id=999, broadcast_id=999, page_id=999, version=999, label_id=999, slug="nie-ma", model_id="nie-ma", request_id=999, item_id=999, watch_id=999, loop_id=999, link_id=999, upload_id="0" * 32, kind="stems", key="1_1", name="no_bass" if "/instruments/" in path else "0-" + "0" * 16 if "/arranged/" in path else "0-900" if "/retimed/" in path else "0v100i100c1" if path.endswith("{name}/stream") and "/mixes/" in path else "0v0i100" if "/mixes/" in path else "melodex-1.3.0-20260101-030000-nocna.zip")
    body = {"parts": [[0, 1]]} if path.endswith("/arranged") else {"speed": 90} if path.endswith("/retimed") else {"ids": [track_id]} if path.endswith("/zip") else {"semitones": 2} if path.endswith(("/pitch", "/mixes")) else {}
    return c.request(method, url, json=body if method not in ("GET", "HEAD") else None, **kw)


def leaks(shop, data: bytes) -> bool:
    """Czy odpowiedź zawiera kawałek pełnego utworu, tonacji lub ścieżki (środek pliku, bez nagłówków)."""
    middle = len(shop.whole) // 2
    return any(x in data for x in (shop.whole[middle:middle + 64], PITCHED[:64], STEM[:64]))


@pytest.mark.parametrize("who", ["guest", "user", "helper"])
def test_no_route_gives_full_audio_without_access(shop, who):
    c = other(shop) if who == "guest" else make_user(shop)
    if who == "helper":
        assert shop.patch(f"/api/users/{c.user['id']}", json={"helper": True}).status_code == 200
    tid = shop.track["id"]
    rules = {x: kind for kind, items in ROUTES.items() for x in items}
    skip = {"POST /api/auth/logout", "POST /api/admin/logout"}  # zakończyłyby sprawdzaną sesję
    for (method, path), extra in product(all_routes(shop.app), ({}, {"Range": "bytes=0-"}, {"Range": "bytes=100-200"})):
        rule = rules[f"{method} {path}"]
        if f"{method} {path}" in skip:
            continue
        r = request(c, method, path, tid, headers=extra)
        where = (method, path, extra, r.status_code)
        assert not leaks(shop, r.content), where
        if rule == "full":
            assert r.status_code == 403 and isinstance(r.json()["detail"], str), where
        elif rule == "demo":
            assert r.status_code in (200, 206) and r.content in DEMO, where
        else:
            if path == "/api/me/export" and r.status_code == 200:  # ZIP z danymi konta: w środku nie może być muzyki
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    assert not any(leaks(shop, z.read(n)) for n in z.namelist()), where
                continue
            assert not r.headers.get("content-type", "").startswith(("audio/", "application/zip", "application/octet")), where
            if rule == "admin" or rule.startswith("staff:") and who != "helper":
                assert r.status_code == (401 if who == "guest" else 403), where
            if rule.startswith("staff:") and who == "helper":
                assert r.status_code not in (401, 403), where
            if rule == "user" and who == "guest":
                assert r.status_code == 401, where


def test_helper_loses_what_the_admin_switches_off(shop):
    c, tid = make_user(shop), shop.track["id"]
    assert shop.patch(f"/api/users/{c.user['id']}", json={"helper": True}).status_code == 200
    desks = {kind.removeprefix("staff:"): items for kind, items in ROUTES.items() if kind.startswith("staff:")}
    assert set(desks) == set(helpers.AREAS)

    def may() -> set[str]:
        """Działy, w których działa każda trasa; dział nie może być otwarty do połowy."""
        got = {area: {request(c, *x.split(" "), tid).status_code in (401, 403) for x in items} for area, items in desks.items()}
        assert all(len(refused) == 1 for refused in got.values()), got
        return {area for area, refused in got.items() if refused == {False}}

    assert may() == set(desks)
    for area in desks:
        assert shop.put("/api/settings/helpers", json={area: False}).status_code == 200
        assert may() == set(desks) - {area}
        shop.put("/api/settings/helpers", json={area: True})
    shop.put("/api/settings/helpers", json={"on": False})
    assert may() == set()
    shop.put("/api/settings/helpers", json={"on": True})
    assert may() == set(desks)
    shop.patch(f"/api/users/{c.user['id']}", json={"helper": False})
    assert may() == set()


def test_head_and_range_describe_only_the_demo(shop):
    guest, url = other(shop), f"/api/tracks/{shop.track['id']}/stream"
    head = guest.head(url)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(DEMO)) and head.content == b""
    assert guest.get(url).content == DEMO
    r = guest.get(url, headers={"Range": "bytes=10-19"})
    assert (r.status_code, r.content, r.headers["content-range"]) == (206, DEMO[10:20], f"bytes 10-19/{len(DEMO)}")
    assert guest.get(url, headers={"Range": f"bytes={len(DEMO)}-"}).status_code == 416
    for path in ("download", "pitch/2/stream", "pitch/2/download", "stems/vocals/stream", "stems/vocals/download"):
        assert guest.head(f"/api/tracks/{shop.track['id']}/{path}").status_code == 403


def test_other_versions_are_only_the_fragment(shop, monkeypatch):
    """Na serwerze leżą cała tonacja +2 i cała ścieżka; konto bez dostępu dostaje najwyżej osobny plik fragmentu."""
    user, guest, tid = make_user(shop), other(shop), shop.track["id"]
    url, headers = f"/api/tracks/{tid}/demo", ({}, {"Range": "bytes=0-"}, {"Range": "bytes=100-200"}, {"Range": "bytes=-300"})
    monkeypatch.setattr(shop.app.state.demo, "request", lambda track_id, n, **kw: demo.Job(track_id, n))
    asked = [{"semitones": 2}, {"variant": "instrumental"}, {"semitones": 2, "variant": "instrumental"}, {"variant": "vocals"}]

    def everything(c):
        for method, params, h, tail in product(("GET", "HEAD"), asked, headers, ("", "/info")):
            r = c.request(method, url + tail, params=params, headers=h)
            assert not leaks(shop, r.content), (method, params, h, tail)
            yield method, params, tail, r
        for body in asked:
            r = c.post(url, json=body)
            assert not leaks(shop, r.content) and r.headers["content-type"] == "application/json", body
        assert not leaks(shop, c.get(f"{url}/variants").content)

    for method, params, tail, r in everything(user):  # niczego jeszcze nie przygotowano: ani bajta dźwięku zamiast tego
        assert not r.headers.get("content-type", "").startswith("audio/"), (method, params, tail)
        if not tail and "variant" in params:
            assert r.status_code == (403 if params["variant"] == "vocals" else 409)
    for method, params, tail, r in everything(guest):
        assert r.status_code in (401, 405), (method, params, tail)

    state, files = shop.app.state, {}
    with accounts.db.closing(accounts.db.connect(shop.app_settings.db_path)) as conn:
        track = state.demo.load(conn, tid)
    plan = state.demo.plan(track, 30)
    for n, variant in ((2, ""), (0, "instrumental"), (2, "instrumental")):
        files[n, variant] = f"fragment {n} {variant} ".encode() * 60
        state.demo.path_for(track, plan, n, variant).write_bytes(files[n, variant])
    for method, params, tail, r in everything(user):
        if tail or params.get("variant") == "vocals":
            continue
        part = files[params.get("semitones", 0), params.get("variant", "")]
        assert r.status_code in (200, 206) and r.content in part and "content-disposition" not in r.headers
        total = r.headers["content-range"].split("/")[1] if r.status_code == 206 else r.headers["content-length"]
        assert int(total) == len(part)
    for method, params, tail, r in everything(guest):
        assert r.status_code in (401, 405)
    for path in ("pitch/2/stream", "pitch/2/download", "stems/instrumental/stream", "stems/instrumental/download"):
        assert user.get(f"/api/tracks/{tid}/{path}").status_code == 403


def test_stream_without_ready_demo_waits_instead_of_playing_all(shop):
    guest = other(shop)
    for p in shop.app.state.demo.cache_dir.glob("*.mp3"):
        p.unlink()
    for method in ("GET", "HEAD"):
        r = guest.request(method, f"/api/tracks/{shop.track['id']}/stream")
        assert r.status_code == 202 and not leaks(shop, r.content)
    assert guest.get("/api/tracks/99999/stream").status_code == 404


def test_refused_download_is_not_counted(shop):
    guest, tid = other(shop), shop.track["id"]
    before = by_title(shop, "Boten Anna")["downloads"]
    guest.get(f"/api/tracks/{tid}/download")
    assert guest.post("/api/download/zip", data={"ids": str(tid)}).status_code == 403  # także zwykły formularz
    assert by_title(shop, "Boten Anna")["downloads"] == before


@pytest.mark.parametrize("who", ["admin", "allowed"])
def test_full_access(shop, who):
    c = shop if who == "admin" else make_user(shop, can_download=True)
    tid = shop.track["id"]
    assert me(c)["access"] == "full"
    assert c.get(f"/api/tracks/{tid}/stream").content == shop.whole and c.get(f"/api/tracks/{tid}/download").content == shop.whole
    assert c.head(f"/api/tracks/{tid}/stream").headers["content-length"] == str(len(shop.whole))
    assert c.post("/api/download/zip", json={"ids": [tid]}).content[:2] == b"PK"
    assert c.get(f"/api/tracks/{tid}/pitch/2/stream").content == PITCHED and c.get(f"/api/tracks/{tid}/pitch/2/download").content == PITCHED
    assert c.post(f"/api/tracks/{tid}/pitch", json={"semitones": 2}).status_code == 200
    assert c.get(f"/api/tracks/{tid}/stems/vocals/stream").content == STEM
    if who == "allowed":  # cofnięcie zgody działa od razu
        assert shop.patch(f"/api/users/{c.user['id']}", json={"can_download": False}).status_code == 200
        assert c.get(f"/api/tracks/{tid}/download").status_code == 403 and c.get(f"/api/tracks/{tid}/stream").content == DEMO


def test_stems_ordering_needs_full_access(shop):
    allowed, user, guest = make_user(shop, can_download=True), make_user(shop, {"email": "b@example.com", "name": "B", "password": "haslo-b"}), other(shop)
    can = lambda c: c.get("/api/stems").json()["can_order"]  # noqa: E731
    assert [can(c) for c in (shop, allowed, user, guest)] == [True, False, False, False]
    assert shop.put("/api/settings/stems", json={"access": "everyone"}).status_code == 200
    assert [can(c) for c in (shop, allowed, user, guest)] == [True, True, False, False]
    order = lambda c: c.post(f"/api/tracks/{shop.track['id']}/stems").status_code  # noqa: E731
    assert [order(c) for c in (shop, allowed, user, guest)] == [200, 200, 403, 403]


def test_old_cookies_lose_access(shop):
    c = make_user(shop, can_download=True)
    url, account = f"/api/tracks/{shop.track['id']}/download", f"/api/users/{c.user['id']}"
    assert c.get(url).status_code == 200
    assert shop.patch(account, json={"blocked": True}).status_code == 200 and c.get(url).status_code == 403
    shop.patch(account, json={"blocked": False})
    assert c.get(url).status_code == 403
    c.post("/api/auth/login", json={"email": "ola@example.com", "password": "haslo-oli"})
    assert c.get(url).status_code == 200
    assert shop.delete(account).status_code == 204 and c.get(url).status_code == 403


def test_before_admin_account_everything_works_as_before(client):
    """Świadoma decyzja (D34): ograniczenie włącza dopiero konto administratora."""
    t = by_title(client, "Boten Anna")
    assert me(client)["setup"] == "claim" and me(client)["access"] == "full"
    assert client.get(f"/api/tracks/{t['id']}/stream").headers["content-length"] == str(t["size"])
    assert client.get(f"/api/tracks/{t['id']}/download").status_code == 200
    assert client.post("/api/download/zip", json={"ids": [t["id"]]}).status_code == 200


def test_track_demo_field(shop):
    t = by_title(shop, "Boten Anna")
    assert t["demo"]["start"] == 0 and t["demo"]["duration"] > 0 and t["demo"]["source"] == "manual"
    assert all(x["demo"] is None for x in tracks(shop, limit=50)["items"] if x["id"] != t["id"])
    assert shop.get(f"/api/tracks/{t['id']}").json()["demo"] == t["demo"]


def test_demo_field_costs_one_query_per_page(shop, monkeypatch):
    calls = []
    real = type(shop.app.state.demo).load_many
    monkeypatch.setattr(shop.app.state.demo, "load_many", lambda conn, ids: (calls.append(len(ids)), real(conn, ids))[1])
    n = len(tracks(shop, limit=50)["items"])
    assert n > 1 and calls == [n]


def test_symlink_outside_library_stays_closed(shop):
    link = next(x for x in tracks(shop, limit=50)["items"] if x["id"] != shop.track["id"] and "zly" in x["title"].lower())
    assert os.path.islink(shop.app_settings.default_music_dir / "zly-link.mp3")
    for c in (shop, other(shop)):
        assert c.get(f"/api/tracks/{link['id']}/stream").status_code == 404


def test_scan_state_is_for_admin_once_there_is_one(client):
    guest = other(client)
    assert guest.get("/api/scan").status_code == 200  # przed kontem administratora nic się nie zmienia
    admin_user = client.post("/api/auth/setup", json={"email": "szef@example.com", "name": "Szef", "password": PASSWORD})
    assert admin_user.status_code == 201
    assert guest.get("/api/scan").status_code == 401 and make_user(client).get("/api/scan").status_code == 403
    assert client.get("/api/scan").json()["running"] is False


def test_public_responses_have_no_paths_or_scan_state(shop):
    """Kolekcja ma w bazie pełną ścieżkę folderu; na zewnątrz wychodzi tylko jej nazwa."""
    root = shop.app_settings.default_music_dir
    with accounts.db.closing(accounts.db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("UPDATE tracks SET folder = ?", (str(root / "Tajny folder" / "Składanka"),))
    shop.app.state.scanner.state.last_error = f"Niedostępne foldery: {root}"
    guest, tid = other(shop), shop.track["id"]
    needles = {str(root), str(root).replace("\\", "\\\\"), root.name + "/", "Tajny", "Niedostępne", "last_scan"}
    rules = {x: kind for kind, items in ROUTES.items() for x in items}
    seen = 0
    for method, path in all_routes(shop.app):
        if rules[f"{method} {path}"] == "open" and method == "GET":
            r = request(guest, method, path, tid)
            seen += r.status_code == 200
            if r.headers.get("content-type", "").startswith("application/json") and "openapi" not in path:
                assert not [n for n in needles if n in r.text], path
    assert seen > 10
    cat = next(c for c in guest.get("/api/categories").json()["items"] if c["kind"] == "collection")
    assert cat["name"] == "Składanka" and guest.get("/api/tracks", params={"category": cat["id"]}).json()["total"] == cat["track_count"]
    assert guest.get(f"/api/tracks/{tid}").json()["collection"]["id"] == cat["id"]


def test_shared_list_gives_no_more_than_the_shop(shop):
    owner, guest = make_user(shop, can_download=True), other(shop)
    lst = owner.post("/api/lists", json={"name": "Na zewnątrz"}).json()
    owner.post(f"/api/lists/{lst['id']}/items", json={"track_ids": [shop.track["id"]]})
    token = owner.patch(f"/api/lists/{lst['id']}/share", json={"visibility": "public"}).json()["share_token"]
    track = guest.get(f"/api/shared/{token}").json()["items"][0]["track"]
    assert track == guest.get("/api/tracks", params={"q": "boten"}).json()["items"][0]
    assert guest.get(track["stream_url"]).content == DEMO and guest.get(track["download_url"]).status_code == 403
    assert guest.post("/api/download/zip", json={"ids": [track["id"]]}).status_code == 403


def test_listener_features_follow_admin_switches(shop):
    """Mikser, karaoke, pętla i tempo: administrator zawsze, konto z pełnym dostępem według przełącznika, reszta nigdy."""
    tid, names = shop.track["id"], {"mixer", "karaoke", "tempo"}
    with accounts.db.closing(accounts.db.connect(shop.app_settings.db_path)) as conn:
        conn.execute("INSERT OR REPLACE INTO lyrics(track_id, text, lines, source, updated_at) VALUES(?, 'la la', ?, 'manual', '2026')",
                     (tid, '[{"start": 1.0, "end": 2.0, "text": "la la", "unsure": [0]}]'))
    full, demo_only, guest = make_user(shop, can_download=True), make_user(shop, {**OLA, "email": "druga@example.com"}), TestClient(shop.app)
    mix, text = f"/api/tracks/{tid}/stems/mix/stream", f"/api/tracks/{tid}/karaoke"
    have = lambda c: names & set(me(c)["features"])  # noqa: E731

    def codes(c):
        plain, level = c.get(mix).status_code, c.get(mix.replace("/mix/", "/mix_level/")).status_code
        assert plain == level  # wyrównany podkład to też cały utwór
        return [plain, c.get(text).status_code]

    switch = lambda **f: shop.put("/api/settings/processing", json={"features": f}).status_code  # noqa: E731
    assert have(shop) == names and codes(shop) == [200, 200]
    assert shop.get(text).json() == {"lines": [{"start": 1.0, "end": 2.0, "text": "la la"}]}
    assert have(full) == {"mixer", "tempo"} and codes(full) == [200, 403]          # karaoke domyślnie wyłączone
    assert switch(karaoke=True, mixer=False) == 200
    assert have(full) == {"karaoke", "tempo"} and codes(full) == [200, 200]        # karaoke też potrzebuje pliku miksera
    assert switch(karaoke=False, tempo=False) == 200
    assert have(full) == set() and codes(full) == [403, 403]
    assert switch(karaoke=True, mixer=True, tempo=True) == 200
    for c in (demo_only, guest):
        assert have(c) == set() and codes(c) == [403, 403]
    assert have(shop) == names


def test_own_mix_follows_admin_switch(shop):
    tid = shop.track["id"]
    full, demo_only, guest = make_user(shop, can_download=True), make_user(shop, {**OLA, "email": "druga@example.com"}), TestClient(shop.app)
    body, key = {"vocals": 0, "instrumental": 100}, {"semitones": 2}
    codes = lambda c: [c.post(f"/api/tracks/{tid}/mixes", json=b).status_code for b in (body, key)]  # noqa: E731
    switch = lambda **f: shop.put("/api/settings/processing", json={"features": f})  # noqa: E731
    allowed = codes(shop)
    assert allowed == [200, 200] and codes(full) == allowed and "mixdown" in me(full)["features"]
    switch(mixdown=False)
    assert codes(full) == [403, allowed[1]] and codes(shop) == allowed and "mixdown" not in me(full)["features"]
    switch(mixdown=True, mixer=False, karaoke=False)
    assert codes(full) == [allowed[0], 403]
    for c in (demo_only, guest):
        assert codes(c) == [403, 403] and c.get(f"/api/tracks/{tid}/mixes/2").status_code == 403 and "mixdown" not in me(c)["features"]


def test_versions_without_an_instrument_need_full_access(shop):
    url = f"/api/tracks/{shop.track['id']}/instruments"
    full, demo_only, guest = make_user(shop, can_download=True), make_user(shop, {**OLA, "email": "druga@example.com"}), TestClient(shop.app)
    for c in (demo_only, guest):
        assert "instruments" not in me(c)["features"] and [c.get(url).status_code, c.post(url).status_code, c.get(f"{url}/no_bass/download").status_code] == [403] * 3
    assert "instruments" in me(full)["features"] and full.get(url).json()["can_order"] is False and full.post(url).status_code == 403
    assert full.get(f"{url}/no_bass/stream").status_code == 200
    shop.put("/api/settings/stems", json={"access": "everyone"})
    assert full.post(url).status_code == 200
