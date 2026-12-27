#!/usr/bin/env bash
# Melodex — aktualizacja z konsoli kontenera: wpisz `update` (jak w community-scripts).
# Instalator kopiuje ten plik do /usr/bin/update i korzysta z jego funkcji kopii bazy (source).
#   update           pokazuje i instaluje wszystkie nowe zmiany z gałęzi main, także niewydane
#   update --check   tylko pokazuje nowe zmiany
#   update --force   instaluje ponownie, nawet gdy nie ma zmian
#   update --auto    dla systemd: aktualizacja z panelu Melodexa
#   update --log     pokazuje przebieg ostatnich aktualizacji (to samo co w Ustawieniach → System)
#   update --restore [plik]   przywraca bazę z kopii; każda aktualizacja robi kopię w <dane>/backups
# UPDATE_REPO=właściciel/repo zmienia repozytorium, UPDATE_BRANCH gałąź, UPDATE_SRC=plik.tar.gz instaluje z pliku.
set -Eeuo pipefail

APP_NAME="Melodex"
NAME=melodex
APP=/opt/melodex
SRC_VAR=MELODEX_SRC
REPO="${UPDATE_REPO:-grzybek27/melodex}"
BRANCH="${UPDATE_BRANCH:-main}"
COMMIT_FILE="$APP/backend/COMMIT"  # w backend: każda podmiana kodu go usuwa, a wycofanie przywraca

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

# Najnowszy kod z gałęzi main, a nie tylko wydania. Adresy bez limitów API GitHuba i bez pamięci podręcznej CDN.
remote_refs() { curl -fsS --retry 2 --max-time 30 "https://github.com/$REPO.git/info/refs?service=git-upload-pack" | tr -d '\000'; }
ref_commit() { sed -n "s#^[0-9a-f]\{4\}\([0-9a-f]\{40\}\) $2\$#\1#p" <<<"$1"; }   # ref_commit "lista" refs/…

show_changes() {  # show_changes [zainstalowany commit]: lista zmian od najnowszej; GitHub podaje najwyżej 20
  local feed; feed=$(curl -fsSL --retry 2 --max-time 30 "https://github.com/$REPO/commits/$BRANCH.atom") || return 0
  LC_ALL=C.UTF-8 python3 -I -c '
import sys, xml.etree.ElementTree as ET
atom, installed = "{http://www.w3.org/2005/Atom}", sys.argv[1]
print(" Nowe zmiany:")
for entry in ET.fromstring(sys.stdin.buffer.read()).iter(atom + "entry"):
    if installed and entry.findtext(atom + "id").endswith(installed):
        break
    title = "".join(c for c in " ".join(entry.findtext(atom + "title").split()) if c.isprintable())
    print("  •", entry.findtext(atom + "updated")[:10], title)
else:
    print("  … i wcześniejsze")
' "$1" <<<"$feed" 2>/dev/null || true
}

# --- aktualizacja z panelu: o wybranej godzinie, gdy włączono to w Ustawieniach, albo po „Aktualizuj teraz” (systemd: melodex-update) ---
report() {  # report stan komunikat -> plik, który pokazuje panel
  python3 -I - "$APP/update-status.json" "$1" "$2" <<'EOF'
import json, os, sys, time
path, state, message = sys.argv[1:]
with open(path + ".part", "w", encoding="utf-8") as f:
    json.dump({"state": state, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "message": message}, f, ensure_ascii=False)
os.chmod(path + ".part", 0o644)
os.replace(path + ".part", path)
EOF
}

# Przebieg na ekran i do pliku, który pokazuje panel. Nieudany zapis niczego nie przerywa, a Ctrl+C i zamknięta konsola
# nie zatrzymują zapisu, bo instalator cofa wtedy zmiany i jego komunikaty są najważniejsze.
logged() {  # logged polecenie…; kod wyjścia polecenia zostaje
  local log="$APP/update.log"
  { { tail -n 2000 "$log" 2>/dev/null || true; printf '=== %s ===\n' "$(date '+%Y-%m-%d %H:%M:%S')"; } > "$log.part"
    chmod 640 "$log.part"; chgrp "$NAME" "$log.part"; mv -f "$log.part" "$log"; } 2>/dev/null || true
  "$@" 2>&1 | { trap '' HUP INT; tee -a "$log" 2>/dev/null || true; }
}

# Timer budzi nas co pół godziny (z losowym opóźnieniem do 10 minut); pracujemy tylko w tej wybranej w Ustawieniach.
due() {  # due katalog_danych
  local file="$1/auto-update-time" want="" hour minute
  [[ -f "$file" ]] && want=$(head -c 5 "$file" 2>/dev/null)
  [[ "$want" =~ ^([01][0-9]|2[0-3]):[03]0$ ]] || want=04:00
  read -r hour minute < <(date '+%H %M')
  if (( 10#$minute < 30 )); then minute=00; else minute=30; fi
  [[ "$hour:$minute" == "$want" ]]
}

auto() {
  local data now skip="" manual=false out state=ok
  data=$(data_dir); now="$data/update-now"
  if [[ -e "$now" ]]; then manual=true; rm -f "$now"   # najpierw, bo dopóki plik istnieje, systemd uruchamia aktualizację od nowa
  elif [[ -e "$data/auto-update" ]] && due "$data"; then skip=1
  else return 0; fi
  # Kontener separacji aktualizuje się sam; tu tylko prośba. Bez niego albo ze starszą jego wersją nic się nie dzieje.
  curl -fsS --max-time 10 --unix-socket "$(env_value MELODEX_STEMS_SOCKET /srv/melodex-stems/stems.sock)" \
    -X POST "http://localhost/update?manual=$manual" >/dev/null 2>&1 || true
  report running "Trwa aktualizacja"
  out=$(UPDATE_SKIP_FAILED=$skip bash /usr/bin/update 2>&1) || state=error
  printf '%s\n' "$out"   # całość: journalctl -u $NAME-update
  report "$state" "$(sed -E 's/\x1b\[[0-9;]*m//g; s/^[^[:alnum:]]+//' <<<"$out" | grep . | tail -1)"
}

main() {
  local mode="${1:-}" current
  umask 022  # pliki z paczki czyta użytkownik usługi
  case "$mode" in ""|--check|--force|--auto|--log|--restore) ;; *) printf 'Użycie: update [--check|--force|--log|--restore [plik]]\n'; [[ "$mode" == -h || "$mode" == --help ]]; exit ;; esac
  [[ $EUID -eq 0 ]] || die "Uruchom jako root"
  current=$(cat "$APP/VERSION" 2>/dev/null) || die "Nie znaleziono instalacji $APP_NAME w $APP"
  if [[ "$mode" == --auto ]]; then auto; return; fi
  if [[ "$mode" == --log ]]; then cat "$APP/update.log" 2>/dev/null || printf ' Nie ma jeszcze zapisu żadnej aktualizacji\n'; return; fi
  exec 9>"/run/$NAME-update.lock"; flock -n 9 || die "Aktualizacja już trwa"
  WORK=$(mktemp -d); trap 'rm -rf "${WORK:?}"' EXIT
  if [[ "$mode" == --restore ]]; then restore "${2:-}"; return; fi
  if [[ "$mode" == --check ]]; then install_changes; else logged install_changes; fi
}

install_changes() {  # korzysta ze zmiennych mode, current i WORK z main
  local latest pkg refs commit="" installed=""
  pkg="$WORK/$NAME.tar.gz"

  if [[ -n "${UPDATE_SRC:-}" ]]; then
    cp "$UPDATE_SRC" "$pkg" || die "Nie można odczytać pliku: $UPDATE_SRC"
  else
    refs=$(remote_refs) || die "Nie udało się sprawdzić zmian na github.com/$REPO (brak sieci albo repozytorium jest prywatne)"
    commit=$(ref_commit "$refs" "refs/heads/$BRANCH")
    [[ -n "$commit" ]] || die "Repozytorium github.com/$REPO nie ma gałęzi $BRANCH"
    # Instalacja z wydania nie zapisuje commita: bierzemy go z tagu (dla tagu z opisem z wpisu „^{}”).
    if [[ -f "$COMMIT_FILE" ]]; then installed=$(cat "$COMMIT_FILE")
    else installed=$(ref_commit "$refs" "refs/tags/v$current^{}"); installed="${installed:-$(ref_commit "$refs" "refs/tags/v$current")}"; fi
    if [[ "$mode" != --force && "$installed" == "$commit" ]]; then msg_ok "$APP_NAME $current (${commit:0:7}): brak nowych zmian"; return; fi
    if [[ -n "${UPDATE_SKIP_FAILED:-}" && "$mode" != --force && "$(cat "$APP/update-failed" 2>/dev/null)" == "$commit" ]]; then
      die "Zmiana ${commit:0:7} nie dała się wcześniej zainstalować. Czekam na następną"
    fi
    if [[ "$installed" != "$commit" ]]; then show_changes "$installed"; fi
    if [[ "$mode" == --check ]]; then printf ' Aby zainstalować, wpisz: update\n'; return; fi
    msg_info "Pobieranie $APP_NAME (${commit:0:7})"
    curl -fsSL --retry 2 "https://github.com/$REPO/archive/$commit.tar.gz" -o "$WORK/src.tar.gz" || die "Nie udało się pobrać kodu ${commit:0:7}"
    mkdir "$WORK/src"
    tar -xzf "$WORK/src.tar.gz" -C "$WORK/src" --strip-components=1 --no-same-owner || die "Uszkodzone archiwum z GitHuba"
    bash "$WORK/src/tools/package.sh" >/dev/null || die "Nie udało się zbudować paczki"
    mv "$WORK/src/dist/$NAME.tar.gz" "$pkg"
  fi
  tar -xzf "$pkg" -C "$WORK" "install/$NAME-install.sh" VERSION 2>/dev/null || die "Uszkodzona paczka"
  latest=$(cat "$WORK/VERSION")
  if [[ "$mode" == --check ]]; then printf ' Wersja w pliku: %s, zainstalowana: %s\n' "$latest" "$current"; return; fi
  # Starszy kod nie zna nowszego schematu bazy.
  if older "$latest" "$current"; then die "Paczka ma wersję $latest, starszą niż zainstalowana $current. Nic nie zmieniam"; fi
  env "$SRC_VAR=$pkg" bash "$WORK/install/$NAME-install.sh" update </dev/null || {
    printf '%s\n' "$commit" > "$APP/update-failed"
    die "Aktualizacja nie powiodła się, działa poprzednia wersja"
  }
  rm -f "$APP/update-failed"
  if [[ -n "$commit" ]]; then printf '%s\n' "$commit" > "$COMMIT_FILE"; fi   # dopiero po udanej aktualizacji
  msg_ok "$APP_NAME: $current → $latest${commit:+ (${commit:0:7})}. Dane i ustawienia zachowane."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi   # instalator tylko wczytuje funkcje
