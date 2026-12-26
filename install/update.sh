#!/usr/bin/env bash
# Melodex — aktualizacja z konsoli kontenera: wpisz `update` (jak w community-scripts).
# Instalator kopiuje ten plik do /usr/bin/update i korzysta z jego funkcji kopii bazy (source).
#   update           najnowsze wydanie z GitHuba; nic nie robi, gdy wersja jest aktualna
#   update --check   tylko sprawdza
#   update --force   instaluje ponownie najnowsze wydanie
#   update --restore [plik]   przywraca bazę z kopii; każda aktualizacja robi kopię w <dane>/backups
# UPDATE_REPO=właściciel/repo zmienia repozytorium, UPDATE_SRC=plik.tar.gz instaluje z pliku.
set -Eeuo pipefail

APP_NAME="Melodex"
NAME=melodex
APP=/opt/melodex
SRC_VAR=MELODEX_SRC
REPO="${UPDATE_REPO:-grzybek27/melodex}"

YW=$'\033[33m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'; CL=$'\033[m'
msg_info()  { printf ' %s⏳%s %s...\n' "$YW" "$CL" "$1"; }
msg_ok()    { printf ' %s✔️ %s %s\n' "$GN" "$CL" "$1"; }
die()       { printf ' %s✖️ %s %s\n' "$RD" "$CL" "$1" >&2; exit 1; }

# --- kopie bazy (używa ich też instalator) ---------------------------------------------
KEEP_BACKUPS=10
BACKUP_RE="^$NAME-.+-[0-9]{8}-[0-9]{6}\.db$"

env_value() {  # env_value ZMIENNA domyślna -> wartość z pliku ustawień usługi
  local v; v=$(sed -n "s/^$1=//p" "$APP/$NAME.env" 2>/dev/null | tail -1 | tr -d "\"'")
  printf '%s' "${v:-$2}"
}
data_dir() { env_value MELODEX_DATA_DIR "$APP/data"; }

wait_api() {  # do 2 minut (migracja dużej bazy), krócej, gdy usługa ciągle pada
  local port; port=$(env_value MELODEX_PORT 8080)
  for _ in $(seq 1 120); do
    if curl -fsS --max-time 5 "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then return 0; fi
    if (( $(systemctl show -p NRestarts --value "$NAME") >= 3 )); then return 1; fi
    sleep 1
  done
  return 1
}

# Kopia bazy -> zmienna BACKUP ("" = nie ma jeszcze bazy). Działa jako użytkownik usługi, bo to jego katalog.
backup_db() {  # backup_db ["plik, którego nie usuwać przy porządkowaniu"]
  local data version; data=$(data_dir); BACKUP=""
  [[ -f "$data/$NAME.db" ]] || return 0
  version=$(cat "$APP/VERSION" 2>/dev/null) || version=0
  BACKUP=$(runuser -u "$NAME" -- python3 -I - "$data" "$NAME" "$version" "$BACKUP_RE" "$KEEP_BACKUPS" "${1:-}" <<'EOF'
import contextlib, os, re, sqlite3, sys, time
data, name, version, pattern, keep, spare = sys.argv[1:]
os.umask(0o077)
folder = os.path.join(data, "backups")
part = os.path.join(folder, ".kopia.part")
try:
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(part)  # po przerwanej kopii
    try:
        with contextlib.closing(sqlite3.connect(os.path.join(data, name + ".db"), timeout=30)) as src, \
             contextlib.closing(sqlite3.connect(part)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # jeden plik, bez -wal i -shm
            result = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise OSError(f"kontrola kopii: {result}")
        with open(part, "rb+") as f:
            os.fsync(f.fileno())
        while os.path.exists(target := os.path.join(folder, f"{name}-{version}-{time.strftime('%Y%m%d-%H%M%S')}.db")):
            time.sleep(0.2)
        os.rename(part, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
        raise
except (OSError, sqlite3.Error) as e:
    sys.exit(f" Kopia bazy nie powstała: {e}")
print(target)
mine = sorted((f for f in os.listdir(folder) if re.search(pattern, f)), key=lambda f: f[-18:], reverse=True)
for f in mine[int(keep):]:
    if f not in (os.path.basename(target), spare):
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(folder, f))
EOF
  ) || { BACKUP=""; return 1; }
}

put_db() {  # put_db kopia: podmienia bazę; usługa musi być zatrzymana, kopia zostaje
  local data; data=$(data_dir)
  runuser -u "$NAME" -- cp "$1" "$data/.przywracana.part" || { rm -f "$data/.przywracana.part"; return 1; }
  rm -f "$data/$NAME.db-wal" "$data/$NAME.db-shm"
  mv -f "$data/.przywracana.part" "$data/$NAME.db"
}

restore() {  # restore [plik]: ręczne przywrócenie bazy
  local dir file="${1:-}" list=() n answer schema code
  dir="$(data_dir)/backups"
  mapfile -t list < <(find "$dir" -maxdepth 1 -type f -printf '%f\n' 2>/dev/null | grep -E "$BACKUP_RE" | sed -E 's/.*-([0-9]{8}-[0-9]{6})\.db$/\1 &/' | sort -r | cut -d' ' -f2-)
  (( ${#list[@]} )) || die "Brak kopii bazy w $dir"
  if [[ -z "$file" ]]; then
    printf ' Kopie bazy w %s (od najnowszej):\n' "$dir"
    for n in "${!list[@]}"; do printf '  %2d) %s  (%s)\n' "$((n + 1))" "${list[n]}" "$(du -h "$dir/${list[n]}" | cut -f1)"; done
    printf ' Numer kopii do przywrócenia (Enter = anuluj): '
    read -r n || n=""
    [[ -n "$n" ]] || { printf '\n Anulowano\n'; return; }
    [[ "$n" =~ ^[1-9][0-9]?$ ]] && (( n <= ${#list[@]} )) || die "Nie ma kopii o numerze: $n"
    file="${list[n-1]}"
  fi
  file="${file#"$dir"/}"
  grep -qxF -- "$file" <<<"$(printf '%s\n' "${list[@]}")" || die "Nie ma takiej kopii w $dir: $file"
  schema=$(runuser -u "$NAME" -- python3 -I - "$dir/$file" 2>/dev/null <<'EOF'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
    sys.exit(1)
print(conn.execute("PRAGMA user_version").fetchone()[0])
EOF
  ) || die "Kopia jest uszkodzona: $file"
  code=$(sed -n 's/^SCHEMA_VERSION = \([0-9]\+\).*/\1/p' "$APP/backend/$NAME/db.py")
  if (( schema > ${code:-0} )); then
    die "Kopia pochodzi z nowszej wersji $APP_NAME (schemat bazy $schema), a zainstalowana $(cat "$APP/VERSION") obsługuje schemat ${code:-?}. Najpierw zaktualizuj aplikację: update"
  fi
  printf ' Baza wróci do stanu z kopii %s: także konta, hasła i ustawienia. Obecny stan zapiszę jako nową kopię.\n Wpisz "tak", aby przywrócić: ' "$file"
  read -r answer || answer=""
  [[ "$answer" == tak ]] || { printf '\n Anulowano\n'; return; }

  trap 'systemctl start "$NAME"; rm -rf "${WORK:?}"' EXIT   # po przerwaniu usługa ma znów działać
  systemctl stop "$NAME"
  backup_db "$file" || die "Przywracanie przerwane, baza bez zmian"
  put_db "$dir/$file" || die "Nie udało się skopiować bazy (brak miejsca?). Baza bez zmian"
  systemctl restart "$NAME"
  if ! wait_api; then
    systemctl stop "$NAME"
    if [[ -n "$BACKUP" ]]; then put_db "$BACKUP" || die "Nie udało się wrócić do poprzedniej bazy. Jej kopia: $BACKUP"; fi
    die "$APP_NAME nie uruchomił się z tą kopią, więc baza wróciła do stanu sprzed przywracania"
  fi
  msg_ok "Przywrócono bazę z kopii $file"
  if [[ -n "$BACKUP" ]]; then printf ' Poprzedni stan: %s\n' "$BACKUP"; fi
}

older() { [[ "$1" != "$2" && "$(printf '%s\n' "$1" "$2" | sort -V | head -1)" == "$1" ]]; }  # older A B: czy A jest starsza od B

latest_version() {  # wersja z adresu, na który przekierowuje „latest”: bez limitów API GitHuba
  local url
  url=$(curl -fsSLI --retry 2 --max-time 30 -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest") || return 1
  [[ "$url" =~ /releases/tag/v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || return 1
  printf '%s' "${BASH_REMATCH[1]}"
}

main() {
  local mode="${1:-}" current latest pkg
  case "$mode" in ""|--check|--force|--restore) ;; *) printf 'Użycie: update [--check|--force|--restore [plik]]\n'; [[ "$mode" == -h || "$mode" == --help ]]; exit ;; esac
  [[ $EUID -eq 0 ]] || die "Uruchom jako root"
  current=$(cat "$APP/VERSION" 2>/dev/null) || die "Nie znaleziono instalacji $APP_NAME w $APP"
  exec 9>"/run/$NAME-update.lock"; flock -n 9 || die "Aktualizacja już trwa"
  WORK=$(mktemp -d); trap 'rm -rf "${WORK:?}"' EXIT
  if [[ "$mode" == --restore ]]; then restore "${2:-}"; return; fi
  pkg="$WORK/$NAME.tar.gz"

  if [[ -n "${UPDATE_SRC:-}" ]]; then
    cp "$UPDATE_SRC" "$pkg" || die "Nie można odczytać pliku: $UPDATE_SRC"
  else
    latest=$(latest_version) || die "Nie udało się sprawdzić wydań github.com/$REPO (brak sieci, brak wydania albo repozytorium jest prywatne)"
    if [[ "$mode" != --force ]] && [[ "$(printf '%s\n' "$current" "$latest" | sort -V | tail -1)" == "$current" ]]; then
      msg_ok "$APP_NAME $current: aktualna wersja"; return
    fi
    if [[ "$mode" == --check ]]; then printf ' Dostępna wersja %s (zainstalowana %s). Aby zaktualizować, wpisz: update\n' "$latest" "$current"; return; fi
    msg_info "Pobieranie $APP_NAME $latest (zainstalowana $current)"
    curl -fsSL --retry 2 "https://github.com/$REPO/releases/download/v$latest/$NAME.tar.gz" -o "$pkg" || die "Nie udało się pobrać paczki $latest"
  fi
  tar -xzf "$pkg" -C "$WORK" "install/$NAME-install.sh" VERSION 2>/dev/null || die "Uszkodzona paczka"
  latest=$(cat "$WORK/VERSION")
  if [[ "$mode" == --check ]]; then printf ' Wersja w pliku: %s, zainstalowana: %s\n' "$latest" "$current"; return; fi
  # GitHub jeszcze chwilę po wydaniu podaje poprzednie jako najnowsze, a starszy kod nie zna nowszego schematu bazy.
  if older "$latest" "$current"; then die "Paczka ma wersję $latest, starszą niż zainstalowana $current. Nic nie zmieniam; spróbuj za kilka minut"; fi
  env "$SRC_VAR=$pkg" bash "$WORK/install/$NAME-install.sh" update </dev/null || die "Aktualizacja nie powiodła się (komunikat wyżej)"
  msg_ok "$APP_NAME: $current → $latest. Dane i ustawienia zachowane."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi   # instalator tylko wczytuje funkcje
