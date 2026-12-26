"""melodex-cli: zadania administracyjne wywoływane przez instalator i administratora.

  melodex-cli set-password [e-mail]   # hasło z stdin (nie trafia do historii powłoki ani `ps`); e-mail administratora,
                                      # potrzebny tylko, gdy administratorów jest kilku
  melodex-cli admins                  # e-maile administratorów
  melodex-cli set-library /music [/mnt/inne ...]
  melodex-cli scan                    # skan synchroniczny z podsumowaniem
  melodex-cli info
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

from . import accounts, auth, db, navidrome
from .config import is_within, load_settings
from .scanner import Scanner


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="melodex-cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("set-password").add_argument("email", nargs="?")
    sub.add_parser("admins")
    lib = sub.add_parser("set-library")
    lib.add_argument("dirs", nargs="+")
    sub.add_parser("scan")
    sub.add_parser("info")
    args = ap.parse_args(argv)

    s = load_settings()
    db.init(s.db_path)
    with db.closing(db.connect(s.db_path)) as conn:
        if args.cmd == "set-password":
            # Z kontami hasło należy do osoby, bez nich jest jedno wspólne (przejmie je /api/auth/setup).
            admins = conn.execute("SELECT * FROM users WHERE role = 'admin' ORDER BY id").fetchall()
            email = accounts.normalize_email(args.email) if args.email else None
            chosen = [a for a in admins if email is None or a["email"] == email]
            if admins and len(chosen) != 1:
                print("Podaj e-mail administratora: " + ", ".join(a["email"] for a in admins), file=sys.stderr)
                return 2
            pw = sys.stdin.readline().rstrip("\n") if not sys.stdin.isatty() else getpass.getpass("Hasło: ")
            if error := auth.password_error(pw):
                print(error, file=sys.stderr)
                return 2
            if chosen:
                accounts.rescue_admin(conn, chosen[0]["id"], pw)
                print(f"Hasło administratora ustawione: {chosen[0]['email']}")
            elif auth.set_password(conn, pw):
                print("Hasło administratora ustawione.")
            else:
                print("Właśnie powstało konto administratora. Uruchom polecenie ponownie.", file=sys.stderr)
                return 2
        elif args.cmd == "admins":
            for r in conn.execute("SELECT email FROM users WHERE role = 'admin' ORDER BY id"):
                print(r["email"])
        elif args.cmd == "set-library":
            dirs = []
            for d in args.dirs:
                p = Path(d).resolve()
                if not is_within(p, s.allowed_roots) or not p.is_dir():
                    print(f"Nieprawidłowy folder: {d}", file=sys.stderr)
                    return 2
                dirs.append(str(p))
            db.set_setting(conn, "library_dirs", dirs)
            print("Foldery biblioteki:", ", ".join(dirs))
        elif args.cmd == "scan":
            sc = Scanner(s)
            sc.scan_blocking()
            if db.get_setting(conn, navidrome.SETTING) and (error := navidrome.NavidromeService(s.db_path).sync()):
                print(f"Gatunki z Navidrome: {error}", file=sys.stderr)
            print(json.dumps(sc.state.snapshot(), ensure_ascii=False, indent=2))
        elif args.cmd == "info":
            n = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
            print(json.dumps({
                "tracks": n,
                "library_dirs": db.get_setting(conn, "library_dirs", []),
                "scan_interval": db.get_setting(conn, "scan_interval"),
                "admin_password_set": accounts.setup_state(conn) != "new",
            }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
