"""Melodex — API (FastAPI). Kontrakt: docs/API.md."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import parse_qs, quote

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.staticfiles import NotModifiedResponse

from . import (access, accounts, accounts_api, albums_api, arrange_api, asr, asr_api, auth, backup, backup_api, bpm, bpm_api, brand, brand_api, broadcasts_api, categories, clean, clean_api, consents_api, content, content_api, dashboard_api, db, digest_api, duets_api,
               demo_api, edits, edits_api, ending_api, first_steps, filenames_api, fileswap_api, gaps_api, genres_api,
               filewrites, files_api, groups_api, helpers, helpers_api, home, home_api, inbox_api, instruments_api, joining_api, journal, journal_api, keys_api, labels, labels_api, link_preview, list_trash_api, lists_api, live_lists_api, loops_api, mail, mail_api, media, merges, merges_api, missing_api, mixes, mixes_api, mp3seek, navidrome, navidrome_api, notices_api, packs_api, pages_api, pairing_api, panel,
               panel_api, pitch, pitch_api, prefs_api, preview, processing, processing_api, profile_api, quality_api, reports_api, requests_api, retempo_api, search, sharing_api, social_api, sonic, sound_api, speaker_api, stage_api, stats_api,
               status_api, stems, stems_api, stems_manage_api, stems_queue_api, support_api, tagcopy, text, tidy_api, track_links_api, trends, trends_api, tv_api,
               update_api, uploads, uploads_api, users_api, visibility, visibility_api, voice_api, watches_api)
from .artists import current as current_artist
from .config import MIME_TYPES, SCAN_INTERVALS, TRASH_DIRS, VERSION, Settings, is_within, load_settings, may_be_library
from .metadata import UNKNOWN_ARTIST
from .scanner import Scanner
from .zipstream import stream_zip, unique_names

log = logging.getLogger("melodex")

SORTS = {
    "title": "sort_title",
    "artist": "sort_artist, sort_title",
    "added": "added_at",
    "duration": "duration",
    "plays": "plays",
    "downloads": "downloads",
    "rating": "rating_score, rating_count",
    "random": "RANDOM()",
    "relevance": "",  # tylko z q; bez słów do wyszukania znaczy domyślną kolejność
}
ZIP_MAX = 200


class WebFiles(StaticFiles):
    """Pliki strony pod adresem ze skrótem ich treści (/_<skrót>/js/main.js), więc każda zmiana daje nowe adresy.
    Nagłówki nie wystarczą: Cloudflare potrafi je nadpisać i po aktualizacji łączyć nowe skrypty ze starymi.
    Importy między skryptami są względne, dlatego adresy zmienia się tylko w index.html.
    index.html i opis aplikacji mają już w sobie nazwę, logo i kolor sklepu (`shop`), więc nic nie miga przy ładowaniu."""

    _VERSIONED = re.compile(r"_([0-9a-f]{12})/(.+)")

    def __init__(self, directory: Path, shop: Callable[[], dict] = lambda: brand.DEFAULTS):
        super().__init__(directory=directory, html=True)
        self.shop = shop
        digest = hashlib.sha256()
        for path in sorted(p for p in directory.rglob("*") if p.is_file()):
            digest.update(f"{path.relative_to(directory).as_posix()}\0{path.stat().st_size}\0".encode())
            digest.update(path.read_bytes())
        self.version = digest.hexdigest()[:12]
        index = directory / "index.html"
        self.index = re.sub(r'(href|src)="(?=(?:css|js)/|favicon)', rf'\1="_{self.version}/',
                            index.read_text("utf-8")) if index.is_file() else None
        manifest = directory / "manifest.webmanifest"
        self.manifest = json.loads(manifest.read_text("utf-8")) if manifest.is_file() else None

    async def _branded(self, scope, render: Callable[[dict], str], media_type: str) -> Response:
        body = render(await run_in_threadpool(self.shop)).encode()
        response = Response(body, media_type=media_type, headers={
            "Cache-Control": "no-cache", "CDN-Cache-Control": "no-store", "ETag": f'"{hashlib.sha256(body).hexdigest()[:32]}"'})
        return NotModifiedResponse(response.headers) if self.is_not_modified(response.headers, Headers(scope=scope)) else response

    async def get_response(self, path: str, scope) -> Response:
        if scope["method"] in ("GET", "HEAD"):
            if self.index is not None and path in (".", "index.html"):
                return await self._branded(scope, lambda shop: brand.page(self.index, shop), "text/html")
            if self.manifest is not None and path == "manifest.webmanifest":
                return await self._branded(scope, lambda shop: brand.manifest(self.manifest, shop), "application/manifest+json")
        m = self._VERSIONED.fullmatch(path)
        response = await super().get_response(m[2] if m else path, scope)
        if m and m[1] == self.version and response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:  # adres bez skrótu albo karta otwarta przed aktualizacją
            response.headers["Cache-Control"] = "no-cache"
            response.headers["CDN-Cache-Control"] = "no-store"
        return response


# --- aplikacja i cykl życia ---------------------------------------------------

def create_app(settings: Settings | None = None, *, background: bool = True) -> FastAPI:
    settings = settings or load_settings()
    swap = backup.apply(settings)  # zlecone przywrócenie kopii: zanim ktokolwiek otworzy bazę
    try:
        app = _build(settings, background)
        if swap:
            backup.finish(settings, swap)
    except Exception as exc:
        if not (swap and swap["restored"]):
            raise
        log.exception("Usługa nie wystartowała z przywróconą kopią: wraca poprzednia baza")
        swap = backup.undo(settings, swap, f"Melodex nie uruchomił się z tą kopią ({type(exc).__name__})")
        app = _build(settings, background)
        backup.finish(settings, swap)
    return app


def _build(settings: Settings, background: bool) -> FastAPI:
    db.init(settings.db_path)
    with db.closing(db.connect(settings.db_path)) as conn:
        if db.get_setting(conn, "library_dirs") is None:  # pierwszy start: wartości z instalatora
            db.set_setting(conn, "library_dirs", [str(settings.default_music_dir)])
        if db.get_setting(conn, "scan_interval") is None:
            db.set_setting(conn, "scan_interval", settings.default_scan_interval)
        auth.secret_key(conn)

    scanner = Scanner(settings)
    genres = navidrome.NavidromeService(settings.db_path)
    similar = sonic.SonicService(settings.db_path)
    pitch_service = pitch.PitchService(settings.data_dir / "cache" / "pitch",
                                       int(os.environ.get("MELODEX_PITCH_CACHE_MB", "2048")))
    pitch_service.precious, pitch_service.kept = mixes.MUTED, mixes.PREPARED       # zanim pitch_api zacznie sprzątać według limitu

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if background:
            scanner.start_async()
            scanner.start_scheduler()
            app.state.demo.start(lambda: scanner.state.running)
            app.state.asr.start()
            app.state.clean.start()
            app.state.keys.start()
            app.state.content.start()
            app.state.bpm.start()
            app.state.genres.start()
            app.state.voice.start()
            app.state.processing.start()
            app.state.notices.start()
            app.state.digest.start()
            app.state.backup.start()
            app.state.trends.start()
            app.state.premieres.start()
            app.state.files.recover_soon()
        yield
        scanner.stop()
        genres.stop()
        app.state.processing.stop()
        app.state.backup.stop()
        app.state.trends.stop()
        app.state.premieres.stop()
        app.state.quality.stop()
        app.state.albums.stop()
        for service in app.state.sound.values():
            service.stop()
        similar.stop()
        app.state.demo_variants.stop()
        app.state.demo.stop()
        app.state.keys.stop()
        app.state.content.stop()
        app.state.clean.stop()
        app.state.bpm.stop()
        app.state.genres.stop()
        app.state.voice.stop()
        app.state.asr.stop()
        app.state.mail.stop()
        app.state.notices.stop()
        app.state.digest.stop()
        app.state.uploads.stop()
        app.state.files.stop()
        app.state.speaker.stop()

    app = FastAPI(title="Melodex", version=VERSION, lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
                  dependencies=[Depends(access.guard)])  # pełne utwory tylko dla uprawnionych
    app.add_middleware(journal.Middleware, db_path=settings.db_path)
    app.state.settings = settings
    app.state.scanner = scanner
    app.state.navidrome = genres
    app.state.sonic = similar
    app.state.pitch = pitch_service
    app.state.stems = stems.StemsClient(settings.stems_socket)
    app.state.asr = asr.AsrService(settings.db_path, app.state.stems)
    app.state.asr.init()
    app.state.limiter = auth.LoginLimiter()
    app.state.mail = mail.MailService(settings.db_path)
    app.state.backup = backup.BackupService(settings)
    app.state.trends = trends.Ticker(settings.db_path)
    app.state.uploads = uploads.UploadService(settings, scanner, pitch_service)
    app.state.files = filewrites.FileService(settings, scanner)
    app.state.premieres = visibility.Premieres(settings.db_path)
    _register(app)
    pitch_api.register(app)
    keys_api.register(app)
    stems_api.register(app)
    instruments_api.register(app)
    app.state.clean = clean.CleanService(settings.db_path, app.state.stems, app.state.asr, pitch_service)
    mixes_api.register(app)
    clean_api.register(app)
    asr_api.register(app)
    stats_api.register(app)
    trends_api.register(app)
    demo_api.register(app)
    processing_api.register(app)
    stems_queue_api.register(app)
    stems_manage_api.register(app)
    quality_api.register(app)
    sound_api.register(app)
    edits_api.register(app)
    tidy_api.register(app)
    gaps_api.register(app)
    albums_api.register(app)
    visibility_api.register(app)
    content_api.register(app)
    bpm_api.register(app)
    genres_api.register(app)
    voice_api.register(app)
    loops_api.register(app)
    arrange_api.register(app)
    retempo_api.register(app)
    duets_api.register(app)
    pairing_api.register(app)

    def after_scan() -> None:
        genres.after_scan()
        app.state.processing.after_scan()
        app.state.sweep_covers()
        app.state.albums.after_scan()
        app.state.uploads.after_scan()
        app.state.files.recover()

    scanner.after_scan = after_scan
    accounts_api.register(app)
    users_api.register(app)
    lists_api.register(app)
    stage_api.register(app)
    live_lists_api.register(app)
    list_trash_api.register(app)
    navidrome_api.register(app)
    profile_api.register(app)
    panel_api.register(app)
    watches_api.register(app)
    social_api.register(app)
    speaker_api.register(app)  # przed zgłoszeniami: „speaker” to nie numer zgłoszenia
    requests_api.register(app)
    mail_api.register(app)
    update_api.register(app)
    backup_api.register(app)
    brand_api.register(app)
    home_api.register(app)
    groups_api.register(app)
    helpers_api.register(app)
    packs_api.register(app)
    pages_api.register(app)
    consents_api.register(app)
    joining_api.register(app)
    support_api.register(app)
    broadcasts_api.register(app)
    ending_api.register(app)
    missing_api.register(app)
    reports_api.register(app)
    prefs_api.register(app)
    dashboard_api.register(app)
    first_steps.register(app)
    status_api.register(app)
    notices_api.register(app)
    inbox_api.register(app)
    digest_api.register(app)
    link_preview.register(app)
    uploads_api.register(app)
    merges_api.register(app)
    files_api.register(app)
    fileswap_api.register(app)
    filenames_api.register(app)
    labels_api.register(app)
    tv_api.register(app)
    track_links_api.register(app)
    sharing_api.register(app)
    journal_api.register(app)
    preview.register(app)

    if settings.web_dir.is_dir():
        app.mount("/", WebFiles(settings.web_dir, lambda: brand.read(settings)), name="web")
    return app


# --- zależności ----------------------------------------------------------------

def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    with open_conn(request) as conn:
        yield conn


@contextmanager
def open_conn(request: Request) -> Iterator[sqlite3.Connection]:
    """Połączenie tej osoby. Ma w nim tylko te utwory, które widzi. Zapis do tabeli utworów wymaga nazwy main.tracks (visibility.py)."""
    with db.closing(db.connect(request.app.state.settings.db_path)) as conn:
        if visibility.narrows(conn):
            visibility.only_visible(conn, viewer(request, conn))
        if labels.any_labels(conn) and not processing.features(conn)["labels"] and not is_admin(request, conn):
            labels.hide_all(conn)
        yield conn


def viewer(request: Request, conn: sqlite3.Connection) -> sqlite3.Row | object | None:
    """Czyimi oczami to żądanie ogląda bibliotekę: konto, None (gość) albo visibility.ADMIN."""
    if accounts.has_admin(conn):
        return current_user(request, conn)
    return visibility.ADMIN if is_admin(request, conn) else None


def current_user(request: Request, conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Czyje to żądanie. Gdy administrator ogląda sklep jako klient, jest to zmyślone konto albo gość (preview.py)."""
    return preview.shown(conn, real_user(request, conn))


def real_user(request: Request, conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Konto, które się zalogowało, także w trakcie podglądu."""
    token = request.cookies.get(accounts.COOKIE)
    user = accounts.session_user(conn, token)
    if user is not None:
        accounts.touch_session(conn, token, client_info(request))
    return user


def is_admin(request: Request, conn: sqlite3.Connection) -> bool:
    """Konto administratora, a dopóki takiego nie ma, dawna sesja z samym hasłem."""
    if accounts.has_admin(conn):
        user = current_user(request, conn)
        return user is not None and user["role"] == "admin"
    return auth.check_token(auth.secret_key(conn), request.cookies.get(auth.COOKIE))


def has_full_access(request: Request, conn: sqlite3.Connection) -> bool:
    """Pełne utwory i pobieranie. Bez konta administratora nie ma kto dawać dostępu, więc wszystko działa jak przed kontami."""
    if not accounts.has_admin(conn):
        return True
    user = current_user(request, conn)
    return user is not None and access.full(user)


def require_user(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> sqlite3.Row:
    user = current_user(request, conn)
    if user is None:
        raise HTTPException(401, "Zaloguj się")
    return user


def require_admin(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> None:
    if not is_admin(request, conn):
        if current_user(request, conn):
            raise HTTPException(403, "Tylko administrator")
        raise HTTPException(401, "Wymagane logowanie administratora")


def is_staff(request: Request, conn: sqlite3.Connection, area: str) -> bool:
    """Administrator albo pomocnik, któremu administrator zostawił ten dział (helpers.AREAS)."""
    return is_admin(request, conn) or area in helpers.areas(conn, current_user(request, conn))


def require_staff(area: str):
    def check(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> None:
        if not is_staff(request, conn, area):
            require_admin(request, conn)
    return check


def require_admin_account(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> None:
    """Jak require_admin, ale dopiero od założenia konta administratora: wcześniej wszystko działa jak przed kontami."""
    if accounts.has_admin(conn):
        require_admin(request, conn)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def client_info(request: Request) -> accounts.Client:
    return accounts.Client(request.headers.get("user-agent", "")[:300], client_ip(request))


def count_downloads(request: Request, conn: sqlite3.Connection, track_ids: list[int]) -> None:
    if preview.fake(current_user(request, conn)):
        return
    with db.transaction(conn):
        conn.executemany("UPDATE main.tracks SET downloads = downloads + 1 WHERE id=?", [(i,) for i in track_ids])
        trends.count(conn, track_ids, downloads=1)
    panel.record(conn, current_user(request, conn), "download", track_ids)


def send_download(request: Request, conn: sqlite3.Connection, response: Response, item: str, track_id: int) -> Response:
    """Gotowa odpowiedź z plikiem, jeszcze niewysłana: limit konta, potem liczniki. `item` jak w access.charge."""
    if response.status_code < 400:
        access.charge(request, conn, [item])
        rng = request.headers.get("range", "")
        # Liczymy tylko początek pobrania, nie każde wznowienie (Range od bajtu > 0). Limit pilnuje każdego żądania.
        if request.method == "GET" and (not rng or rng.replace(" ", "").startswith("bytes=0-")):
            count_downloads(request, conn, [track_id])
    return response


def confirm_own_password(request: Request, user: sqlite3.Row, password: str) -> None:
    """Hasło zalogowanego użytkownika przed ważną zmianą; wspólny limit prób z logowaniem."""
    take_attempt(request)
    if not accounts.verify(password, user):
        raise HTTPException(403, "Nieprawidłowe hasło")
    request.app.state.limiter.release(client_ip(request))


def take_attempt(request: Request) -> None:
    """Próba podania hasła; po udanej trzeba wywołać limiter.release() albo reset()."""
    if not request.app.state.limiter.take(client_ip(request)):
        raise HTTPException(429, "Za dużo nieudanych prób. Spróbuj za minutę.")


def check_new_password(password: str) -> None:
    if error := auth.password_error(password):
        raise HTTPException(422, error)


def admin_password_hash(request: Request, conn: sqlite3.Connection) -> str | None:
    """Skrót hasła osoby, która potwierdza operację: zalogowanego administratora albo dawnego wspólnego hasła."""
    if accounts.has_admin(conn):
        user = current_user(request, conn)
        return user["password_hash"] if user and user["role"] == "admin" else None
    return db.get_setting(conn, "admin_password")


def confirm_password(request: Request, conn: sqlite3.Connection, password: str, error: str) -> str | None:
    """Ponowne hasło przy ważnej sesji (wspólny limit prób z logowaniem). Zwraca sprawdzony skrót z bazy."""
    take_attempt(request)
    stored = admin_password_hash(request, conn)
    # 403, nie 401: sesja jest ważna, złe jest tylko podane hasło.
    if not auth.verify_password(password, stored):
        raise HTTPException(403, error)
    request.app.state.limiter.release(client_ip(request))
    return stored


# --- serializacja --------------------------------------------------------------

def tracks_out(app: FastAPI, conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict]:
    """Lista `Track` z fragmentem demo; dema całej strony wyników czyta jedno zapytanie."""
    D = app.state.demo
    loaded, seconds = D.load_many(conn, [r["id"] for r in rows]), D.settings(conn)["duration"]
    ids = [r["id"] for r in rows]
    on, hidden, groups = processing.features(conn), visibility.of(conn, ids), visibility.groups_of(conn, ids)
    out = []
    for r in rows:
        plan = D.plan(loaded[r["id"]], seconds) if r["id"] in loaded else None  # brak: usunięty przez skan w tej chwili
        demo = {"start": plan.start, "duration": plan.duration, "source": plan.source} if plan and plan.start is not None else None
        out.append({**track_out(r), "demo": demo, **({"content": content.public(r)} if on["content"] else {}), **({"bpm": bpm.public(r)} if on["bpm"] else {}),
                    **({"hidden": hidden[r["id"]]} if r["id"] in hidden else {}),      # tylko administrator: słuchacz tych wierszy nie dostaje
                    **({"groups": groups[r["id"]]} if r["id"] in groups else {})})     # też tylko on: członek grupy ma w miejscu tej tabeli pusty widok
    return out


def track_out(r: sqlite3.Row) -> dict:
    tid = r["id"]
    return {
        "id": tid,
        "title": r["title"],
        "artist": r["artist"],
        "main_artist": r["main_artist"] or r["artist"],
        "album": r["album"],
        "genre": r["genre"],
        "year": r["year"],
        "track_no": r["track_no"],
        "duration": r["duration"],
        "bitrate": r["bitrate"],
        "sample_rate": r["sample_rate"],
        "size": r["disk_size"] or r["size"],
        "format": r["format"],
        "has_cover": bool(r["has_cover"]),
        "has_lyrics": bool(r["has_lyrics"]),
        "added_at": r["added_at"],
        "plays": r["plays"],
        "downloads": r["downloads"],
        "rating": {"average": round(r["rating_avg"], 2), "count": r["rating_count"]} if r["rating_count"] else None,
        "cover_url": f"/api/tracks/{tid}/cover?v={media.cover_version(r)}" if r["has_cover"] else None,
        "stream_url": f"/api/tracks/{tid}/stream",
        "download_url": f"/api/tracks/{tid}/download",
    }


_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def download_name(r: sqlite3.Row) -> str:
    base = r["title"] if r["artist"] == UNKNOWN_ARTIST else f"{r['artist']} - {r['title']}"
    base = _UNSAFE_FILENAME.sub("_", base).strip(" .")[:180] or f"utwor-{r['id']}"
    return f"{base}.{r['format']}"


def content_disposition(filename: str) -> str:
    """RFC 6266: ASCII fallback + filename* w UTF-8 (polskie znaki w nazwie pliku)."""
    ascii_name = text.ascii_translit(filename).encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def load_track(conn: sqlite3.Connection, track_id: int, settings: Settings) -> sqlite3.Row:
    r = conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
    if r is None:
        raise HTTPException(404, "Nie znaleziono utworu")
    roots = [Path(p) for p in db.get_setting(conn, "library_dirs", [])]
    path = Path(r["path"])
    if not is_within(path, roots) or not path.is_file():
        # Plik zniknął / folder usunięty z ustawień / symlink poza bibliotekę.
        raise HTTPException(404, "Plik utworu jest niedostępny")
    return r


def file_response(request: Request, r: sqlite3.Row, *, attachment: bool, copy: tagcopy.Copy | None = None) -> Response:
    return serve_file(request, Path(r["path"]), MIME_TYPES.get(r["format"], "application/octet-stream"),
                      download_name(r) if attachment else None, copy=copy)


def serve_file(request: Request, path: Path | None, media_type: str, filename: str | None, index: mp3seek.Indexed | None = None,
               copy: tagcopy.Copy | None = None) -> Response:
    """Plik z obsługą Range (206/416) i HEAD; filename != None -> załącznik do pobrania. `copy`: to samo z poprawionym opisem."""
    size = copy.size if copy else index.size if index else path.stat().st_size
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-cache"}
    if copy:
        headers["ETag"] = copy.etag
    if filename:
        headers["Content-Disposition"] = content_disposition(filename)
    try:
        # If-Range z inną wersją: opis zmienił się w trakcie pobierania, więc całość od nowa zamiast sklejki dwóch plików.
        same = request.headers.get("if-range") in (None, headers.get("ETag"))
        rng = media.parse_range(request.headers.get("range") if same else None, size)
    except media.RangeNotSatisfiable:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    start, end = rng if rng else (0, size - 1)
    headers["Content-Length"] = str(end - start + 1 if size else 0)
    status = 206 if rng else 200
    if rng:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD" or size == 0:
        return Response(status_code=status, headers=headers, media_type=media_type)
    data = copy.stream(start, end) if copy else mp3seek.read(path, index, start, end) if index else media.iter_file(path, start, end)
    return StreamingResponse(data, status_code=status,
                             headers=headers, media_type=media_type)


# --- modele wejścia ------------------------------------------------------------

class ZipRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=ZIP_MAX)


class PitchRequest(BaseModel):
    semitones: int


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=auth.PASSWORD_MAX)


class SetupRequest(BaseModel):
    password: str


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=auth.PASSWORD_MAX)
    new_password: str


class SettingsUpdate(BaseModel):
    library_dirs: list[str] = Field(max_length=32)
    scan_interval: int


# --- endpointy -----------------------------------------------------------------

def _register(app: FastAPI) -> None:  # noqa: C901 — płaska lista endpointów jest czytelniejsza
    S: Settings = app.state.settings
    scanner: Scanner = app.state.scanner

    def with_lyrics(conn) -> int:
        return conn.execute("SELECT COUNT(*) FROM tracks WHERE has_lyrics = 1").fetchone()[0]

    @app.get("/api/health")
    def health(conn=Depends(get_conn)):
        n = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        return {"status": "ok", "version": VERSION, "tracks": n, "with_lyrics": with_lyrics(conn)}

    @app.get("/api/tracks")
    def list_tracks(
        request: Request, conn=Depends(get_conn),
        q: str | None = Query(None, max_length=500),
        artist: str | None = Query(None, max_length=500),
        genre: str | None = Query(None, max_length=200),
        category: str | None = Query(None, max_length=4096),
        sort: str | None = Query(None, pattern="^(" + "|".join(SORTS) + ")$"),
        order: str | None = Query(None, pattern="^(asc|desc)$"),
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ):
        where, params = [], []
        default_sort, default_order = "title", "asc"
        if category:
            try:
                cat_where, cat_params, default_sort, default_order = categories.resolve(conn, category)
            except categories.UnknownCategory:
                raise HTTPException(422, f"Nieznana kategoria: {category}")
            where.append(f"({cat_where})")
            params += cat_params
        on = processing.features(conn)
        query = search.parse(q, on["content"] or is_admin(request, conn), on["bpm"]) if q and q.strip() else search.Query(incomplete=True)
        out = {"total": 0, "limit": limit, "offset": offset, "items": []}
        if q and q.strip():
            out["query"] = query.out()
        if query.matches_nothing:
            return JSONResponse(out)
        if artist:
            artist = current_artist(conn, artist)
            where.append("(t.artist = ? OR t.main_artist = ?)")  # pełny string lub główny wykonawca
            params += [artist, artist]
        if genre:
            where.append("t.genre = ?")
            params.append(genre)
        found = search.Search(query, where, params)
        out["total"] = total = found.total(conn)
        by_relevance = found.ranked and sort in (None, "relevance")
        if sort == "relevance":
            sort = order = None
        # Bez jawnego sort/order: trafność, a gdy nie ma słów do wyszukania, domyślne kategorii (np. downloads desc).
        order = order or (default_order if sort is None else "asc")
        sort = sort or default_sort
        if by_relevance:
            ids = found.by_relevance(conn, total, limit, offset)
        else:
            direction = "DESC" if order == "desc" else "ASC"
            cols = ", ".join(f"t.{c} {direction}" for c in SORTS[sort].split(", "))
            if sort == "rating":
                cols = f"t.rating_count = 0, {cols}"  # bez ocen zawsze na końcu
            # t.id: stabilna paginacja przy remisach
            ids = found.by_column(conn, "RANDOM()" if sort == "random" else f"{cols}, t.id {direction}", limit, offset)
        rows = search.load_rows(conn, ids)
        out["items"] = tracks_out(app, conn, rows)
        search.Snippets(query).add(conn, rows, out["items"])
        return JSONResponse(out)  # gotowe dane: bez kopiowania przez jsonable_encoder

    @app.get("/api/suggest")
    def suggest(q: str = Query("", max_length=200), conn=Depends(get_conn)):
        return {"suggestion": search.suggest(conn, q)}

    @app.get("/api/categories")
    def list_categories(conn=Depends(get_conn)):
        return {"items": categories.list_all(conn, db.get_setting(conn, "library_dirs", []))}

    @app.get("/api/tracks/{track_id}")
    def get_track(track_id: int, conn=Depends(get_conn)):
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (merges.current(conn, track_id),)).fetchone()     # link do kopii otwiera utwór, który ją zastąpił
        if r is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        out = tracks_out(app, conn, [r])[0]
        # Strona produktu: link „Z tej kolekcji” (tylko gdy folder jest kolekcją, nie korzeniem biblioteki).
        out["collection"] = None
        folder = r["folder"]
        roots = {os.path.normpath(d) for d in db.get_setting(conn, "library_dirs", [])}
        if folder and os.path.normpath(folder) not in roots:
            n = conn.execute("SELECT COUNT(*) FROM tracks WHERE folder = ?", (folder,)).fetchone()[0]
            if n >= categories.MIN_TRACKS:
                out["collection"] = {"id": categories.folder_id(folder), "name": os.path.basename(folder), "track_count": n}
        out["labels"] = labels.of_track(conn, r["id"])
        out["sections"] = home.track_sections(conn)   # widoczne sekcje strony utworu, po kolei
        return out

    @app.get("/api/tracks/{track_id}/versions")
    def versions(track_id: int, conn=Depends(get_conn)):
        """Inne wersje tego samego utworu (ten sam rdzeń tytułu) — najpierw od tego samego wykonawcy."""
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        if r is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        if not r["song_key"]:
            return {"items": []}
        me = text.fold(r["main_artist"] or r["artist"])
        rows = conn.execute(
            "SELECT * FROM tracks WHERE song_key = ? AND id != ? LIMIT 200",
            (r["song_key"], track_id)).fetchall()
        items = [{**t, "same_artist": text.fold(t["main_artist"]) == me} for t in tracks_out(app, conn, rows)]
        # Najpierw ten sam wykonawca (wersje/remiksy), potem inne wykonania o tym samym tytule.
        items.sort(key=lambda t: (not t["same_artist"], -t["downloads"], -t["plays"], t["title"].lower(), t["id"]))
        return {"items": items[:24]}

    @app.get("/api/tracks/{track_id}/similar")
    def similar(track_id: int, limit: int = Query(12, ge=1, le=50), conn=Depends(get_conn)):
        """Podobnie brzmiące według Navidrome z AudioMuse-AI. Pusto, gdy nie ma wtyczki albo Navidrome nie zna utworu."""
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        if r is None:
            raise HTTPException(404, "Nie znaleziono utworu")
        try:
            found = dict(app.state.sonic.similar(conn, r, limit))
        except sonic.Unavailable:
            raise HTTPException(503, "Navidrome chwilowo nie odpowiada")
        rows = search.load_rows(conn, list(found))
        return JSONResponse({"items": [{**t, "similarity": found[t["id"]]} for t in tracks_out(app, conn, rows)]})

    @app.get("/api/tracks/{track_id}/path")
    def sonic_path(track_id: int, to: int = Query(ge=1, le=2**63 - 1), count: int = Query(25, ge=10, le=50), _user=Depends(require_user),
                   conn=Depends(get_conn)):
        """Droga do innego utworu: kolejne brzmią coraz bardziej jak cel. Oba końce są zawsze, środek bywa krótszy od `count`."""
        ends = {r["id"]: r for r in conn.execute("SELECT * FROM tracks WHERE id IN (?, ?)", (track_id, to))}
        if track_id not in ends or to not in ends:
            raise HTTPException(404, "Nie znaleziono utworu")
        if track_id == to:
            raise HTTPException(422, "Wybierz dwa różne utwory")
        try:
            ids, total = app.state.sonic.path(conn, ends[track_id], ends[to], count)
        except sonic.NoPath:
            raise HTTPException(409, "Nie da się ułożyć drogi między tymi utworami. Któregoś nie ma w Navidrome albo nie jest tam jeszcze zanalizowany.")
        except sonic.Unavailable:
            raise HTTPException(503, "Navidrome chwilowo nie odpowiada")
        return JSONResponse({"items": tracks_out(app, conn, search.load_rows(conn, ids)), "total": total})

    # --- transpozycja (zmiana tonacji) ---------------------------------------------

    P: pitch.PitchService = app.state.pitch

    def pitch_out(r, job: pitch.Job) -> dict:
        base = f"/api/tracks/{r['id']}/pitch/{job.semitones}"
        ready = job.status == "ready"
        return {"semitones": job.semitones, "label": pitch.label(job.semitones), "status": job.status,
                "progress": round(job.progress, 3), "error": job.error,
                "stream_url": f"{base}/stream" if ready else None,
                "download_url": f"{base}/download" if ready else None}

    def check_semitones(n: int) -> None:
        if not (pitch.MIN_SEMITONES <= n <= pitch.MAX_SEMITONES) or n == 0:
            raise HTTPException(422, f"Transpozycja musi być w zakresie {pitch.MIN_SEMITONES}…+{pitch.MAX_SEMITONES} "
                                     "półtonów i różna od 0")

    def pitch_enabled(conn) -> None:
        if not processing.features(conn)["pitch"]:
            raise HTTPException(404, "Zmiana tonacji jest wyłączona")

    @app.post("/api/tracks/{track_id}/pitch")
    def pitch_request(track_id: int, body: PitchRequest, conn=Depends(get_conn)):
        check_semitones(body.semitones)
        pitch_enabled(conn)
        r = load_track(conn, track_id, S)
        if (r["duration"] or 0) > pitch.MAX_DURATION:
            raise HTTPException(422, "Utwór jest za długi do transpozycji")
        try:
            job = P.request(edits.in_file(conn, r), body.semitones)
        except pitch.TooBusy:
            raise HTTPException(429, "Serwer przetwarza już inne utwory. Spróbuj za chwilę.")
        return JSONResponse(pitch_out(r, job), status_code=200 if job.status == "ready" else 202)

    @app.get("/api/tracks/{track_id}/pitch")
    def pitch_list(track_id: int, conn=Depends(get_conn)):
        """Gotowe i przygotowywane tonacje utworu (bez nieudanych), od najwyższej."""
        r = load_track(conn, track_id, S)
        return {"items": [pitch_out(r, job) for job in P.list_for(dict(r))]}

    @app.get("/api/tracks/{track_id}/pitch/{semitones}")
    def pitch_status(track_id: int, semitones: int, conn=Depends(get_conn)):
        check_semitones(semitones)
        r = load_track(conn, track_id, S)
        job = P.status(dict(r), semitones)
        if job is None:
            raise HTTPException(404, "Ta wersja nie była jeszcze zamówiona")
        return pitch_out(r, job)

    def pitch_file(track_id: int, semitones: int, conn) -> tuple:
        check_semitones(semitones)
        pitch_enabled(conn)
        r = load_track(conn, track_id, S)
        job = P.status(dict(r), semitones)
        if job is None or job.status != "ready":
            raise HTTPException(409, "Ta wersja nie jest jeszcze gotowa")
        P.touch(job)
        ext = pitch.output_ext(r["format"])
        return r, job.out_path, MIME_TYPES[ext], ext

    @app.api_route("/api/tracks/{track_id}/pitch/{semitones}/stream", methods=["GET", "HEAD"])
    def pitch_stream(track_id: int, semitones: int, request: Request, conn=Depends(get_conn)):
        _, path, mime, _ = pitch_file(track_id, semitones, conn)
        return serve_file(request, path, mime, None)

    @app.api_route("/api/tracks/{track_id}/pitch/{semitones}/download", methods=["GET", "HEAD"])
    def pitch_download(track_id: int, semitones: int, request: Request, conn=Depends(get_conn)):
        r, path, mime, ext = pitch_file(track_id, semitones, conn)
        stem = download_name(r).rsplit(".", 1)[0]
        changes, st = edits.for_download(conn, r, S.cover_edits, pitch.label(semitones)), path.stat()
        # Czas pliku zmienia każde użycie (P.touch), więc wersję wyznacza sam plik na dysku.
        copy = tagcopy.make(tagcopy.FileSource(path, f"{path.name}-{st.st_ino}-{st.st_size}"), changes) if changes else None
        response = serve_file(request, path, mime, f"{stem} ({pitch.label(semitones)}).{ext}", copy=copy)
        return send_download(request, conn, response, f"pitch:{track_id}:{semitones}", track_id)

    @app.api_route("/api/tracks/{track_id}/stream", methods=["GET", "HEAD"])
    def stream(track_id: int, request: Request, seek: bool = False, conn=Depends(get_conn)):
        if not has_full_access(request, conn):
            return app.state.serve_demo(request, conn, track_id)
        r = load_track(conn, track_id, S)
        if seek and r["format"] == "mp3" and (index := mp3seek.index(Path(r["path"]))):
            return serve_file(request, Path(r["path"]), mp3seek.MEDIA_TYPE, None, index)
        return file_response(request, r, attachment=False)

    @app.api_route("/api/tracks/{track_id}/download", methods=["GET", "HEAD"])
    def download(track_id: int, request: Request, conn=Depends(get_conn)):
        r = load_track(conn, track_id, S)
        changes = edits.for_download(conn, r, S.cover_edits)
        copy = tagcopy.make(tagcopy.FileSource(Path(r["path"])), changes) if changes else None
        return send_download(request, conn, file_response(request, r, attachment=True, copy=copy), f"track:{track_id}", track_id)

    @app.get("/api/tracks/{track_id}/cover")
    def cover(track_id: int, request: Request, conn=Depends(get_conn), size: int = Query(300, ge=64, le=1000), v: str = Query("", max_length=80)):
        r = conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        if r is None or not r["has_cover"]:
            raise HTTPException(404, "Brak okładki")
        version = media.cover_version(r)
        # Bez wersji w adresie (kafle, wykonawcy i listy znają tylko id): po chwili przeglądarka pyta, czy okładka się zmieniła.
        cache = "private, no-store" if visibility.private(conn, track_id) else "public, max-age=86400" if v == version else "no-cache" if v else "public, max-age=300"
        headers = {"Cache-Control": cache, "ETag": f'"{version}-{media.snap_size(size)}"'}
        if headers["ETag"] in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers=headers)
        data = media.cover_jpeg(dict(r), size, S.cover_cache, S.cover_edits)
        if data is None:
            raise HTTPException(404, "Brak okładki")
        return Response(data, media_type="image/jpeg", headers=headers)

    @app.get("/api/tracks/{track_id}/waveform")
    def get_waveform(track_id: int, conn=Depends(get_conn)):
        r = load_track(conn, track_id, S)
        try:
            data = media.waveform(dict(r), S.waveform_points, S.waveform_cache)
        except Exception as exc:
            log.warning("Waveform %s: %s", track_id, exc)
            raise HTTPException(500, "Nie udało się wygenerować waveformu")
        return JSONResponse(data, headers={"Cache-Control": "private, no-store" if visibility.private(conn, track_id) else "public, max-age=86400"})

    @app.post("/api/tracks/{track_id}/play", status_code=204)
    def play(track_id: int, request: Request, demo: bool = False, conn=Depends(get_conn)):
        """`demo`: konto z pełnym dostępem słucha dema (▶ na kafelku). Bez pełnego dostępu to zawsze demo."""
        only_demo = not has_full_access(request, conn)
        with db.transaction(conn):
            if conn.execute("UPDATE main.tracks SET plays = plays + 1 WHERE id IN (SELECT id FROM tracks WHERE id = ?)", (track_id,)).rowcount == 0:
                raise HTTPException(404, "Nie znaleziono utworu")
            trends.count(conn, [track_id], plays=1, demos=int(demo or only_demo))
        panel.record(conn, current_user(request, conn), "play", [track_id])
        app.state.processing.listened(conn, track_id, demo=only_demo)
        return Response(status_code=204)

    @app.post("/api/download/zip")
    async def download_zip(request: Request):
        """JSON {"ids":[…]} albo formularz ids=1,2,3 (natywne pobieranie przez <form> — bez bufora w RAM)."""
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        body = await request.body()
        if len(body) > 64 * 1024:
            raise HTTPException(413, "Za duże żądanie")
        try:
            if ctype == "application/x-www-form-urlencoded":
                raw = parse_qs(body.decode("utf-8"), keep_blank_values=True).get("ids", [""])
                ids = [int(x) for part in raw for x in part.split(",") if x.strip()]
                req = ZipRequest(ids=ids)
            else:
                req = ZipRequest.model_validate_json(body)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, f"Nieprawidłowa lista utworów (1–{ZIP_MAX} identyfikatorów)") from exc
        return await run_in_threadpool(_zip_response, request, req.ids)

    def _zip_response(request: Request, raw_ids: list[int]) -> StreamingResponse:
        with open_conn(request) as conn:
            return _zip_build(request, conn, raw_ids)

    def _zip_build(request: Request, conn, raw_ids: list[int]) -> StreamingResponse:
        ids = list(dict.fromkeys(raw_ids))  # bez duplikatów, z zachowaniem kolejności
        rows = [load_track(conn, i, S) for i in ids]  # 404 zanim zaczniemy wysyłać
        access.charge(request, conn, [f"track:{i}" for i in ids])  # cały ZIP mieści się w limicie albo nic nie wychodzi
        count_downloads(request, conn, ids)
        names = unique_names(download_name(r) for r in rows)
        entries = [(Path(r["path"]), n, edits.for_download(conn, r, S.cover_edits)) for r, n in zip(rows, names)]
        shop = brand.load(conn, S.data_dir)["name"]
        prefix = "melodex" if shop == brand.DEFAULTS["name"] else _UNSAFE_FILENAME.sub("_", shop).strip(" .") or "sklep"
        filename = f"{prefix}-{len(rows)}-utworow.zip"
        return StreamingResponse(stream_zip(entries), media_type="application/zip",
                                 headers={"Content-Disposition": content_disposition(filename)})

    @app.get("/api/artists")
    def artists(conn=Depends(get_conn)):
        rows = conn.execute(
            "SELECT COALESCE(main_artist, artist) AS name, COUNT(*) AS track_count, COALESCE(SUM(duration),0) AS total_duration, "
            "MIN(CASE WHEN has_cover THEN id END) AS cover_track_id "
            "FROM tracks GROUP BY COALESCE(main_artist, artist) ORDER BY MIN(sort_artist), name"
        ).fetchall()
        return {"items": [dict(r) for r in rows]}

    @app.get("/api/genres")
    def genres(conn=Depends(get_conn)):
        rows = conn.execute(
            "SELECT genre AS name, COUNT(*) AS track_count FROM tracks "
            "WHERE genre IS NOT NULL GROUP BY genre ORDER BY track_count DESC, genre"
        ).fetchall()
        return {"items": [dict(r) for r in rows if categories.has_name(r["name"])]}

    @app.get("/api/stats")
    def stats(conn=Depends(get_conn)):
        one = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
        pairs = lambda sql: [{"name": str(r[0]), "count": r[1]} for r in conn.execute(sql)]  # noqa: E731
        tracks = lambda sql: tracks_out(app, conn, conn.execute(sql).fetchall())  # noqa: E731
        return {
            "tracks": one("SELECT COUNT(*) FROM tracks"),
            "artists": one("SELECT COUNT(DISTINCT COALESCE(main_artist, artist)) FROM tracks WHERE artist != ?", UNKNOWN_ARTIST),
            "albums": one("SELECT COUNT(DISTINCT album) FROM tracks WHERE album IS NOT NULL"),
            "genres": one("SELECT COUNT(DISTINCT genre) FROM tracks WHERE genre IS NOT NULL"),
            "total_duration": round(one("SELECT COALESCE(SUM(duration),0) FROM tracks"), 1),
            "total_size": one("SELECT COALESCE(SUM(size),0) FROM tracks"),
            "avg_bitrate": round(one("SELECT COALESCE(AVG(bitrate),0) FROM tracks WHERE bitrate IS NOT NULL"), 1),
            "formats": pairs("SELECT format, COUNT(*) c FROM tracks GROUP BY format ORDER BY c DESC"),
            "bitrates": pairs(
                "SELECT b, COUNT(*) FROM (SELECT CASE "
                " WHEN bitrate IS NULL THEN 'nieznany' WHEN bitrate <= 128 THEN '≤128'"
                " WHEN bitrate <= 192 THEN '129–192' WHEN bitrate <= 256 THEN '193–256'"
                " WHEN bitrate <= 320 THEN '257–320' ELSE '>320' END b,"
                " CASE WHEN bitrate IS NULL THEN 9 ELSE bitrate END o FROM tracks)"
                " GROUP BY b ORDER BY MIN(o)"),
            "durations": pairs(
                "SELECT d, COUNT(*) FROM (SELECT CASE "
                " WHEN duration < 120 THEN '<2 min' WHEN duration < 180 THEN '2–3 min'"
                " WHEN duration < 240 THEN '3–4 min' WHEN duration < 300 THEN '4–5 min'"
                " ELSE '>5 min' END d, COALESCE(duration, 0) o FROM tracks)"
                " GROUP BY d ORDER BY MIN(o)"),
            "top_artists": pairs(
                f"SELECT COALESCE(main_artist, artist) a, COUNT(*) c FROM tracks WHERE artist != '{UNKNOWN_ARTIST}' "
                "GROUP BY a ORDER BY c DESC, a LIMIT 10"),
            "top_genres": pairs(
                "SELECT genre, COUNT(*) c FROM tracks WHERE genre IS NOT NULL "
                "GROUP BY genre ORDER BY c DESC LIMIT 10"),
            "years": pairs("SELECT year, COUNT(*) FROM tracks WHERE year IS NOT NULL GROUP BY year ORDER BY year"),
            "most_played": tracks("SELECT * FROM tracks WHERE plays > 0 ORDER BY plays DESC, id LIMIT 10"),
            "most_downloaded": tracks(
                "SELECT * FROM tracks WHERE downloads > 0 ORDER BY downloads DESC, id LIMIT 10"),
            "recently_added": tracks("SELECT * FROM tracks ORDER BY added_at DESC, id DESC LIMIT 12"),
        }

    # --- skan ---------------------------------------------------------------

    @app.get("/api/scan", dependencies=[Depends(require_admin_account)])
    def scan_status(conn=Depends(get_conn)):
        return {**scanner.state.snapshot(), "with_lyrics": with_lyrics(conn)}

    @app.post("/api/scan", status_code=202, dependencies=[Depends(require_admin)])
    def scan_start():
        if not scanner.start_async():
            raise HTTPException(409, "Skanowanie już trwa")
        return scanner.state.snapshot()

    # --- administracja ------------------------------------------------------

    @app.get("/api/admin/me")
    def admin_me(request: Request, conn=Depends(get_conn)):
        return {"authenticated": is_admin(request, conn), "setup_required": accounts.setup_state(conn) == "new"}

    limiter: auth.LoginLimiter = app.state.limiter

    # Hasło bez konta: działa do przejęcia go przez konto administratora (/api/auth/setup), potem 409.
    def only_before_accounts(conn=Depends(get_conn)) -> None:
        if accounts.has_admin(conn):
            raise HTTPException(409, "Administrator ma już konto. Zaloguj się e-mailem i hasłem.")

    def open_session(request: Request, key: str) -> Response:
        limiter.reset(client_ip(request))
        resp = Response(status_code=204)
        resp.set_cookie(auth.COOKIE, auth.make_token(key), max_age=auth.SESSION_TTL, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https", path="/")
        return resp

    # Trzy endpointy niżej to zwykłe `def`: PBKDF2 jest celowo wolne, więc liczy się w puli wątków, nie w pętli.

    @app.post("/api/admin/setup", status_code=204, dependencies=[Depends(only_before_accounts)])
    def admin_setup(request: Request, body: SetupRequest, conn=Depends(get_conn)):
        taken = HTTPException(409, "Hasło administratora jest już ustawione. Zaloguj się.")
        if db.get_setting(conn, "admin_password") is not None:
            raise taken
        check_new_password(body.password)
        key = auth.set_password(conn, body.password, expected=None)
        if key is None:  # ktoś zdążył w trakcie liczenia skrótu
            raise taken
        return open_session(request, key)

    @app.post("/api/admin/login", status_code=204, dependencies=[Depends(only_before_accounts)])
    def admin_login(request: Request, body: LoginRequest, conn=Depends(get_conn)):
        key = auth.secret_key(conn)  # przed sprawdzeniem: zmiana hasła w trakcie unieważni i tę sesję
        stored = db.get_setting(conn, "admin_password")
        if stored is None:
            raise HTTPException(401, "Hasło administratora nie jest jeszcze ustawione")
        take_attempt(request)
        if not auth.verify_password(body.password, stored):
            raise HTTPException(401, "Nieprawidłowe hasło")
        return open_session(request, key)

    @app.put("/api/admin/password", status_code=204, dependencies=[Depends(require_admin), Depends(only_before_accounts)])
    def admin_password(request: Request, body: PasswordChange, conn=Depends(get_conn)):
        check_new_password(body.new_password)
        stored = confirm_password(request, conn, body.current_password, "Obecne hasło jest nieprawidłowe")
        key = auth.set_password(conn, body.new_password, expected=stored)
        if key is None:
            raise HTTPException(403, "Hasło zostało właśnie zmienione w innym miejscu")
        return open_session(request, key)

    @app.post("/api/admin/logout", status_code=204)
    def admin_logout(request: Request, conn=Depends(get_conn)):
        accounts.close_session(conn, request.cookies.get(accounts.COOKIE))
        resp = Response(status_code=204)
        resp.delete_cookie(accounts.COOKIE, path="/")
        resp.delete_cookie(auth.COOKIE, path="/")
        return resp

    def settings_out(conn) -> dict:
        return {
            "library_dirs": db.get_setting(conn, "library_dirs", []),
            "scan_interval": db.get_setting(conn, "scan_interval", S.default_scan_interval),
            "allowed_roots": [str(r) for r in S.allowed_roots],
            "uploads_folder": uploads.active(conn),
        }

    @app.get("/api/settings", dependencies=[Depends(require_admin)])
    def get_settings(conn=Depends(get_conn)):
        return settings_out(conn)

    @app.put("/api/settings", dependencies=[Depends(require_admin)])
    def put_settings(body: SettingsUpdate = Body(...), conn=Depends(get_conn)):
        if body.scan_interval not in SCAN_INTERVALS:
            raise HTTPException(422, f"Interwał musi być jednym z: {', '.join(map(str, SCAN_INTERVALS))}")
        dirs: list[str] = []
        for raw in body.library_dirs:
            p = Path(raw)
            if not p.is_absolute():
                raise HTTPException(422, f"Ścieżka musi być absolutna: {raw}")
            p = p.resolve()
            if clash := uploads.trash_clash(conn, p):
                raise HTTPException(422, clash)
            if not may_be_library(p, S):
                raise HTTPException(422, f"Folder poza dozwolonymi lokalizacjami: {raw}")
            if not p.is_dir():
                raise HTTPException(422, f"Folder nie istnieje: {raw}")
            if not os.access(p, os.R_OK | os.X_OK):
                raise HTTPException(422, f"Brak uprawnień do odczytu: {raw}")
            if str(p) not in dirs:
                dirs.append(str(p))
        if error := app.state.uploads.overlapping(conn, dirs):
            raise HTTPException(422, error)
        db.set_setting(conn, "library_dirs", dirs)
        app.state.uploads.library_saved(conn)
        db.set_setting(conn, "scan_interval", body.scan_interval)
        scanner.reschedule()
        scanner.start_async()  # gdy skan już trwa, użytkownik może kliknąć „Skanuj teraz” później
        return settings_out(conn)

    @app.get("/api/fs", dependencies=[Depends(require_admin)])
    def browse(path: str | None = Query(None, max_length=4096)):
        if not path:
            return {"path": None, "parent": None,
                    "dirs": [{"name": str(r), "path": str(r)} for r in S.allowed_roots if r.is_dir()]}
        p = Path(path)
        if not p.is_absolute() or not is_within(p, S.allowed_roots):
            raise HTTPException(422, "Ścieżka poza dozwolonymi lokalizacjami")
        p = p.resolve()
        if not p.is_dir():
            raise HTTPException(404, "Folder nie istnieje")
        try:
            dirs = sorted(
                (e for e in os.scandir(p)
                 if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in TRASH_DIRS),
                key=lambda e: e.name.casefold(),
            )
        except PermissionError:
            raise HTTPException(403, "Brak uprawnień do odczytu folderu")
        parent = str(p.parent) if p not in S.allowed_roots and is_within(p.parent, S.allowed_roots) else None
        return {"path": str(p), "parent": parent,
                "dirs": [{"name": e.name, "path": os.path.join(p, e.name)} for e in dirs[:1000]]}


app = None  # ustawiane przez fabrykę uvicorn: `uvicorn melodex.main:create_app --factory`
