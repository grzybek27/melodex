"""Klient usługi separacji (wokal/podkład) z osobnego kontenera „melodex-stems”. Decyzje D22–D25.

Transport: HTTP po gnieździe Unix leżącym w katalogu hosta zamontowanym w obu kontenerach.
Ruch nie wychodzi do sieci, a usługa separacji nie otwiera żadnego portu.
"""
from __future__ import annotations

import http.client
import json
import socket
import zlib
from pathlib import Path
from typing import Iterator
from urllib.parse import urlencode

STEMS = {"vocals": "wokal", "instrumental": "podkład", "instrumental_level": "podkład wyrównany"}   # ostatnia jest opcjonalna
ACCESS = ("admin", "everyone")
DEFAULTS = {"enabled": True, "access": "admin", "max_minutes": 15}
CHUNK = 256 * 1024
_PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified")


class Offline(Exception):
    """Kontener separacji nie jest zainstalowany, jest wyłączony albo nie odpowiada."""


class WorkerError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class Unreadable(OSError):
    """Nie da się odczytać wysyłanego pliku, np. zniknął folder sieciowy. Kontener separacji działa."""


class _Upload:
    """Wysyłany plik. Bez tego błąd odczytu wyglądałby jak zerwane połączenie z kontenerem."""

    def __init__(self, file):
        self._file = file

    def read(self, size: int = -1) -> bytes:
        try:
            return self._file.read(size)
        except OSError as exc:
            raise Unreadable(*exc.args) from exc


def usable(job: dict | None) -> bool:
    """Czy ścieżki da się już wziąć. Podczas ponownego rozdzielania kontener dalej oddaje poprzednie."""
    return bool(job and job["files"])


def _reason(raw: bytes) -> str:
    try:
        detail = json.loads(raw)["detail"]
    except (ValueError, TypeError, KeyError):
        detail = None
    return detail if isinstance(detail, str) else "Błąd usługi separacji"


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("melodex-stems", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class StemsClient:
    def __init__(self, socket_path: Path):
        self.socket_path = socket_path

    @property
    def installed(self) -> bool:
        return self.socket_path.parent.is_dir()

    @staticmethod
    def key(track) -> str:
        # Samo id nie wystarcza: SQLite nadaje je ponownie po usunięciu folderu, a skopiowane pliki miewają równy mtime.
        identity = f"{track['path']}|{track['mtime']}|{track['size']}"
        return f"{track['id']}_{zlib.crc32(identity.encode('utf-8', 'surrogateescape'))}"

    def _open(self, method: str, url: str, body=None, headers: dict | None = None, timeout: float = 10):
        conn = _UnixConnection(str(self.socket_path), timeout)
        try:
            conn.connect()
        except OSError as exc:
            conn.close()
            raise Offline() from exc
        try:
            try:
                conn.request(method, url, body=_Upload(body) if hasattr(body, "read") else body, headers=headers or {})
            except (BrokenPipeError, ConnectionResetError):
                pass  # usługa odrzuciła przesyłany plik przed końcem — odpowiedź (np. 429) czeka w gnieździe
            return conn, conn.getresponse()
        except Unreadable:
            conn.close()
            raise
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            raise Offline() from exc

    def call(self, method: str, url: str, body=None, headers: dict | None = None, timeout: float = 10):
        conn, resp = self._open(method, url, body, headers, timeout)
        try:
            raw = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            raise Offline() from exc
        finally:
            conn.close()
        if resp.status >= 400:
            raise WorkerError(resp.status, _reason(raw))
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    # --- operacje -------------------------------------------------------------------

    def status(self) -> dict:
        return self.call("GET", "/status", timeout=5)

    def configure(self, changes: dict) -> dict:
        return self.call("PUT", "/config", json.dumps(changes), {"Content-Type": "application/json"})

    def clear_cache(self) -> dict:
        return self.call("DELETE", "/cache", timeout=60)

    def job(self, track) -> dict | None:
        return self.job_by_key(self.key(track))

    def job_by_key(self, key: str) -> dict | None:
        try:
            return self.call("GET", f"/jobs/{key}")
        except WorkerError as exc:
            if exc.status == 404:
                return None
            raise

    def order(self, track, model: str | None = None, again: bool = False) -> dict:
        """`again`: od nowa, także gdy wynik jest gotowy. Starszy kontener pomija oba parametry."""
        return self.order_file(self.key(track), Path(track["path"]), track, track["duration"], model, again)

    @staticmethod
    def fragment_key(track, start: float, seconds: float) -> str:
        """Klucz samego fragmentu. Druga liczba jest zawsze większa niż w key(), więc fragment nigdy nie podszyje się pod cały utwór."""
        identity = f"{track['path']}|{track['mtime']}|{track['size']}|{start:.3f}|{seconds:.3f}"
        return f"{track['id']}_{10 ** 12 + zlib.crc32(identity.encode('utf-8', 'surrogateescape'))}"

    def instruments(self, track) -> dict | None:
        """Wersje bez perkusji i bez basu; None także wtedy, gdy kontener jeszcze ich nie zna."""
        try:
            return self.call("GET", f"/instruments/{self.key(track)}")
        except WorkerError as exc:
            if exc.status == 404:
                return None
            raise

    def order_instruments(self, track) -> dict:
        return self.order_file(self.key(track), Path(track["path"]), track, track["duration"], kind="instruments")

    def order_file(self, key: str, path: Path, track, duration: float, model: str | None = None, again: bool = False, kind: str = "jobs") -> dict:
        query = urlencode({"title": track["title"], "artist": track["artist"], "duration": duration, **({"model": model} if model else {}), **({"again": "true"} if again else {})})
        with path.open("rb") as f:
            return self.call("POST", f"/{kind}/{key}?{query}", f,
                             {"Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream"},
                             timeout=120)

    def cancel(self, track) -> None:
        self.call("DELETE", f"/jobs/{self.key(track)}")

    def open_file(self, track, stem: str, method: str, request_headers, kind: str = "jobs") -> tuple[int, dict, Iterator[bytes]]:
        """Przekazuje plik strumieniowo (z Range), bez kopiowania na dysk kontenera Melodex."""
        # If-Range razem z Range: wznowione pobieranie nie może skleić dwóch różnych plików.
        headers = {h: request_headers[h] for h in ("range", "if-range") if h in request_headers}
        return self._file(self.key(track), stem, method, headers, kind)

    def save(self, key: str, stem: str, out: Path) -> None:
        """Ścieżka na dysk Melodexa, wyłącznie do wycięcia z niej fragmentu."""
        _, headers, chunks = self._file(key, stem, "GET", {})
        size = 0
        with out.open("wb") as f:
            for data in chunks:
                f.write(data)
                size += len(data)
        expected = {k.lower(): v for k, v in headers.items()}.get("content-length")
        if not size or (expected and int(expected) != size):
            raise OSError("ścieżka nie dotarła w całości")

    def _file(self, key: str, stem: str, method: str, headers: dict, kind: str = "jobs") -> tuple[int, dict, Iterator[bytes]]:
        # Plik miksera powstaje przy pierwszym użyciu, więc odpowiedź może przyjść po kilku sekundach.
        conn, resp = self._open(method, f"/{kind}/{key}/{stem}", headers=headers, timeout=300 if stem.startswith("mix") else 30)
        if resp.status >= 400 and resp.status != 416:
            raw = resp.read()
            conn.close()
            raise WorkerError(resp.status, "Ta ścieżka nie jest jeszcze gotowa" if resp.status == 404 else _reason(raw))
        out = {k: v for k, v in resp.getheaders() if k.lower() in _PASS_HEADERS}

        def chunks() -> Iterator[bytes]:
            try:
                while data := resp.read(CHUNK):
                    yield data
            finally:
                conn.close()

        return resp.status, out, chunks()


class StemSource:
    """Gotowa ścieżka jako oryginał dla tagcopy: czyta z kontenera separacji tylko te kawałki, które są potrzebne."""

    def __init__(self, client: StemsClient, track, stem: str, kind: str = "jobs"):
        self.client, self.track, self.stem, self.kind = client, track, stem, kind
        _, headers, chunks = client.open_file(track, stem, "HEAD", {}, kind)
        for _ in chunks:  # zamyka połączenie
            pass
        headers = {k.lower(): v for k, v in headers.items()}
        self.size, self.media_type = int(headers.get("content-length", 0)), headers.get("content-type", "audio/mpeg")
        self.identity = f"{client.key(track)}-{stem}-{self.size}-{headers.get('etag')}"
        self._at, self._ahead = 0, b""

    def read(self, start: int, length: int) -> bytes:
        """Nagłówki czyta się po kilka bajtów, więc jedno pytanie bierze większy kawałek na zapas."""
        length = max(0, min(length, self.size - start))
        if not (self._at <= start and start + length <= self._at + len(self._ahead)):
            self._at, self._ahead = start, b"".join(self.stream(start, min(self.size, start + max(length, CHUNK)) - 1)) if length else b""
        return self._ahead[start - self._at:start - self._at + length]

    def stream(self, start: int, end: int) -> Iterator[bytes]:
        status, _, chunks = self.client.open_file(self.track, self.stem, "GET", {"range": f"bytes={start}-{end}"}, self.kind)
        if status != 206:
            raise OSError("ścieżka zniknęła w trakcie odczytu")
        return chunks
