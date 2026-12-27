"""Poczta (SMTP): wysyłanie wiadomości i linków do nowego hasła. Domyślnie wyłączona. Kontrakt: docs/KONTA.md."""
from __future__ import annotations

import logging
import re
import smtplib
import sqlite3
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from . import accounts, auth, brand, db

log = logging.getLogger(__name__)

SETTING = "mail"
DEFAULTS = {"enabled": False, "host": "", "port": 587, "security": "starttls", "username": "", "password": "",
            "from_address": "", "site_url": ""}
TIMEOUT = 15
LINK_TTL = 3600
MAX_WAITING = 50


class MailError(Exception):
    """Opis po polsku, do pokazania administratorowi. `unsure`: połączenie padło w trakcie oddawania wiadomości, więc mogła dojść.
    `person`: odrzucono tę jedną wiadomość albo adres, a sama poczta działa."""

    def __init__(self, text: str, unsure: bool = False, person: bool = False):
        super().__init__(text)
        self.unsure, self.person = unsure, person


def config(conn: sqlite3.Connection) -> dict:
    return {**DEFAULTS, **(db.get_setting(conn, SETTING) or {})}


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(config(conn)["enabled"])


def shop_name(conn: sqlite3.Connection) -> str:
    return (db.get_setting(conn, brand.SETTING) or brand.DEFAULTS)["name"]


def send(cfg: dict, to: str, subject: str, text: str, sender: str = brand.DEFAULTS["name"],
         html: str | None = None, headers: dict[str, str] | None = None) -> None:
    handed = False
    try:
        domain = cfg["from_address"].rsplit("@", 1)[1]
        msg = EmailMessage()
        msg["Subject"], msg["Date"], msg["Message-ID"] = subject, formatdate(), make_msgid(domain=domain)
        # Address() przyjmuje dokładnie jeden adres, więc przecinek w adresie konta nie dopisze drugiego odbiorcy.
        msg["From"], msg["To"] = Address(_plain(sender), addr_spec=cfg["from_address"]), Address(addr_spec=to)
        for name, value in (headers or {}).items():
            msg[name] = value
        msg.set_content(text)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    except (ValueError, IndexError, MessageError) as exc:
        raise MailError("Nieprawidłowy adres nadawcy albo odbiorcy", person=True) from exc
    context = ssl.create_default_context()
    try:
        # local_hostname: bez niego serwer poczty dostałby nazwę kontenera.
        if cfg["security"] == "tls":
            smtp = smtplib.SMTP_SSL(cfg["host"], cfg["port"], local_hostname=domain, timeout=TIMEOUT, context=context)
        else:
            smtp = smtplib.SMTP(cfg["host"], cfg["port"], local_hostname=domain, timeout=TIMEOUT)
        with smtp:
            if cfg["security"] == "starttls":
                smtp.starttls(context=context)
            if cfg["username"]:
                smtp.login(cfg["username"], cfg["password"])
            handed = True
            smtp.send_message(msg, cfg["from_address"], [to])
    except smtplib.SMTPAuthenticationError as exc:
        raise MailError("Serwer poczty odrzucił nazwę użytkownika lub hasło") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise MailError(f"Serwer poczty odrzucił adres odbiorcy{_reply(*next(iter(exc.recipients.values()), (0, b'')))}", person=True) from exc
    except smtplib.SMTPSenderRefused as exc:
        raise MailError(f"Serwer poczty odrzucił adres nadawcy{_reply(exc.smtp_code, exc.smtp_error)}") from exc
    except smtplib.SMTPResponseException as exc:
        raise MailError(f"Serwer poczty zgłosił błąd{_reply(exc.smtp_code, exc.smtp_error)}", person=handed) from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise MailError("Serwer poczty nie obsługuje wybranego szyfrowania albo logowania") from exc
    except ssl.SSLCertVerificationError as exc:
        raise MailError("Certyfikat serwera poczty jest nieprawidłowy") from exc
    except ssl.SSLError as exc:
        raise MailError("Nie udało się nawiązać szyfrowanego połączenia. Sprawdź port i rodzaj szyfrowania.") from exc
    except TimeoutError as exc:
        raise MailError("Serwer poczty nie odpowiada. Sprawdź adres, port i rodzaj szyfrowania.", handed) from exc
    except smtplib.SMTPServerDisconnected as exc:
        raise MailError("Serwer poczty zerwał połączenie. Sprawdź port i rodzaj szyfrowania.", handed) from exc
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        raise MailError("Nie udało się połączyć z serwerem poczty. Sprawdź adres i port.", handed) from exc


def _plain(name: str) -> str:
    """Nazwa nadawcy bez znaków, które w nagłówku mają własne znaczenie (cudzysłów, przecinek, nawiasy)."""
    return " ".join(re.sub(r"[^\w .&'!+-]", " ", name).split()) or "Sklep"


def _reply(code: int, message: bytes | str) -> str:
    text = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
    text = "".join(c for c in " ".join(text.split()) if c.isprintable())[:200]
    return f": {code} {text}".rstrip()


class MailService:
    """Linki do nowego hasła wysyła jeden wątek w tle, więc odpowiedź na prośbę nie zależy od tego, czy konto istnieje."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="mail")
        self._waiting = threading.BoundedSemaphore(MAX_WAITING)
        self._per_user = auth.LoginLimiter(limit=3, window=3600)  # nikt nie zasypie cudzej skrzynki

    def request_reset(self, email: str) -> None:
        if not self._waiting.acquire(blocking=False):
            log.warning("Za dużo oczekujących próśb o nowe hasło, pomijam kolejną")
            return
        try:
            self._pool.submit(self._reset, email)
        except RuntimeError:  # aplikacja właśnie się zamyka
            self._waiting.release()

    def _reset(self, email: str) -> None:
        try:
            with db.closing(db.connect(self.db_path)) as conn:
                cfg, user, shop = config(conn), accounts.by_email(conn, email), shop_name(conn)
                if not cfg["enabled"] or user is None or user["blocked"] or not self._per_user.take(str(user["id"])):
                    return
                token, _ = accounts.make_reset(conn, user["id"], LINK_TTL)
            send(cfg, user["email"], f"{shop}: nowe hasło",
                 f"Cześć {user['name']},\n\nktoś poprosił o nowe hasło do Twojego konta w serwisie {shop}. Aby je ustawić, otwórz ten link:\n\n"
                 f"{cfg['site_url']}/#/reset/{token}\n\nLink działa przez godzinę i tylko raz. "
                 "Jeśli to nie Ty, zignoruj tę wiadomość. Hasło się nie zmieni.\n", shop)
        except MailError as exc:
            log.warning("Nie wysłano linku do nowego hasła: %s", exc)
        except Exception:
            log.exception("Nie wysłano linku do nowego hasła")
        finally:
            self._waiting.release()

    def stop(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
