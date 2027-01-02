#!/usr/bin/env bash
# Melodex — instalacja WEWNĄTRZ kontenera (Debian 12/13).
# Wywoływany przez ct/melodex.sh. Można też uruchomić ręcznie:
#   MELODEX_SRC=/root/melodex.tar.gz bash melodex-install.sh
# Hasło administratora ustawia się na stronie przy pierwszym wejściu. Można je też podać na stdin
# (jedna linia) — nie trafia wtedy do argumentów procesu.
#
# Tryby: install (domyślnie) | update  (update zachowuje bazę, cache i ustawienia)
set -Eeuo pipefail
umask 022

MODE="${1:-install}"
APP=/opt/melodex
SRC="${MELODEX_SRC:-/root/melodex.tar.gz}"
MUSIC_DIR="${MELODEX_MUSIC_DIR:-/music}"
PORT="${MELODEX_PORT:-8080}"

YW=$'\033[33m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'; CL=$'\033[m'
msg_info()  { printf ' %s⏳%s %s...\n' "$YW" "$CL" "$1"; }
msg_ok()    { printf ' %s✔️ %s %s\n' "$GN" "$CL" "$1"; }
msg_error() { printf ' %s✖️ %s %s\n' "$RD" "$CL" "$1" >&2; }
trap 'msg_error "Błąd w linii $LINENO: $BASH_COMMAND"' ERR

[[ $EUID -eq 0 ]] || { msg_error "Uruchom jako root"; exit 1; }
[[ -f "$SRC" ]] || { msg_error "Brak paczki źródeł: $SRC"; exit 1; }
# Aktualizacja zachowuje port ustawiony przy instalacji.
if [[ "$MODE" == "update" && -f "$APP/melodex.env" ]]; then PORT=$(sed -n 's/^MELODEX_PORT=\([0-9]\+\).*/\1/p' "$APP/melodex.env" | tail -1); PORT="${PORT:-8080}"; fi

ADMIN_PASSWORD=""
if [[ "$MODE" == "install" && ! -t 0 ]]; then
  IFS= read -r ADMIN_PASSWORD || true
  [[ -z "$ADMIN_PASSWORD" || ${#ADMIN_PASSWORD} -ge 6 ]] || { msg_error "Hasło administratora (stdin) musi mieć min. 6 znaków"; exit 1; }
fi

export DEBIAN_FRONTEND=noninteractive

STAGE=$(mktemp -d)
BACKUP=""  # kopia bazy zrobiona przez backup_db
OLD=""  # kopia poprzedniej wersji; niepuste = aktualizacja jest w toku i przerwanie ją cofa
rollback() {
  msg_error "Aktualizacja nie powiodła się. Przywracanie poprzedniej wersji"
  systemctl stop melodex
  local f
  for f in backend web VERSION requirements.lock; do
    if [[ -e "$OLD/$f" ]]; then rm -rf "${APP:?}/$f"; mv "$OLD/$f" "$APP/$f"; fi
  done
  if [[ -f "$OLD/melodex.service" ]]; then cp "$OLD/melodex.service" /etc/systemd/system/melodex.service; systemctl daemon-reload; fi
  chown -R melodex:melodex "$APP/data"
  if [[ -n "$BACKUP" ]]; then put_db "$BACKUP" || msg_error "Nie udało się przywrócić bazy. Jej kopia: $BACKUP"; fi
  if [[ -f "$APP/requirements.lock" ]]; then "$APP/venv/bin/pip" install -q -r "$APP/requirements.lock"; fi
  systemctl restart melodex
  if wait_api; then rm -rf "$OLD"; msg_ok "Przywrócono wersję $(cat "$APP/VERSION") z danymi sprzed aktualizacji"
  else msg_error "Poprzednia wersja też nie odpowiada. Sprawdź: journalctl -u melodex (pozostałe pliki kopii: $OLD)"; fi
}
finish() {
  local rc=$?
  trap - ERR EXIT; trap '' HUP INT TERM PIPE; set +e
  if [[ -n "$OLD" ]]; then rollback; rc=$((rc ? rc : 1)); fi
  rm -rf "$STAGE"
  exit "$rc"
}
trap finish EXIT

msg_info "Instalowanie zależności (python3, ffmpeg)"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip ffmpeg ca-certificates curl tzdata >/dev/null
msg_ok "Zależności zainstalowane"

if ! id melodex &>/dev/null; then
  msg_info "Tworzenie użytkownika usługi"
  useradd --system --home-dir "$APP" --shell /usr/sbin/nologin melodex
  msg_ok "Użytkownik 'melodex' utworzony"
fi

tar -xzf "$SRC" -C "$STAGE"
[[ -d "$STAGE/backend/melodex" && -f "$STAGE/backend/requirements.txt" ]] || { msg_error "Uszkodzona paczka"; exit 1; }
# shellcheck source=install/update.sh
. "$STAGE/install/update.sh"   # backup_db, put_db, wait_api

# Pobieranie bibliotek przed zatrzymaniem usługi: gdy się nie uda, dotychczasowa wersja działa dalej.
msg_info "Środowisko Python (venv + pip)"
mkdir -p "$APP/data"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$STAGE/backend/requirements.txt"
msg_ok "Zainstalowano: $("$APP/venv/bin/pip" freeze | grep -iE '^(fastapi|uvicorn|mutagen|pillow|numpy)==' | tr '\n' ' ')"

msg_info "Podmiana aplikacji"
if [[ "$MODE" == "update" ]]; then
  rm -rf "$APP/.old"; mkdir -m 700 "$APP/.old"; OLD="$APP/.old"
  systemctl stop melodex 2>/dev/null || true
  # Przed podmianą, bo start nowej wersji migruje bazę. Bez kopii nie aktualizujemy.
  backup_db || { msg_error "Aktualizacja przerwana: bez kopii bazy nic nie zmieniam (sprawdź wolne miejsce: df -h)"; exit 1; }
  if [[ -f /etc/systemd/system/melodex.service ]]; then cp /etc/systemd/system/melodex.service "$OLD/"; fi
  for f in VERSION requirements.lock; do if [[ -f "$APP/$f" ]]; then cp "$APP/$f" "$OLD/"; fi; done
  for f in backend web; do if [[ -d "$APP/$f" ]]; then mv "$APP/$f" "$OLD/"; fi; done
fi
rm -rf "$APP/backend" "$APP/web"
cp -a "$STAGE/backend" "$APP/backend"
if [[ -d "$STAGE/web" ]]; then cp -a "$STAGE/web" "$APP/web"; else mkdir -p "$APP/web"; fi
cp "$STAGE/VERSION" "$APP/VERSION" 2>/dev/null || true
install -m 755 "$STAGE/install/update.sh" /usr/bin/update   # polecenie „update” w konsoli kontenera
"$APP/venv/bin/pip" freeze > "$APP/requirements.lock"   # dokładne wersje — do diagnozy i cofnięcia aktualizacji
msg_ok "Aplikacja w $APP"

if [[ ! -f "$APP/melodex.env" ]]; then
  cat > "$APP/melodex.env" <<EOF
# Wartości startowe — po pierwszym uruchomieniu foldery i interwał zmienia się w UI (Ustawienia).
MELODEX_MUSIC_DIR=$MUSIC_DIR
MELODEX_ALLOWED_ROOTS=/music:/mnt:/media
MELODEX_DATA_DIR=$APP/data
MELODEX_WEB_DIR=$APP/web
MELODEX_SCAN_INTERVAL=60
MELODEX_PORT=$PORT
EOF
fi
mkdir -p "$MUSIC_DIR"
chown -R melodex:melodex "$APP/data"
chown root:melodex "$APP/melodex.env"; chmod 640 "$APP/melodex.env"

cat > /usr/local/bin/melodex-cli <<'EOF'
#!/bin/sh
# Uruchamia CLI jako użytkownik usługi, z tą samą konfiguracją co serwer.
set -a; . /opt/melodex/melodex.env; set +a
cd /opt/melodex/backend
exec runuser -u melodex -- /opt/melodex/venv/bin/python -m melodex.cli "$@"
EOF
chmod 755 /usr/local/bin/melodex-cli

if [[ -n "$ADMIN_PASSWORD" ]]; then
  msg_info "Ustawianie hasła administratora"
  printf '%s\n' "$ADMIN_PASSWORD" | /usr/local/bin/melodex-cli set-password >/dev/null
  unset ADMIN_PASSWORD
  msg_ok "Hasło administratora ustawione"
fi

msg_info "Usługa systemd"
cat > /etc/systemd/system/melodex.service <<EOF
[Unit]
Description=Melodex — katalog muzyki
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=melodex
Group=melodex
EnvironmentFile=$APP/melodex.env
WorkingDirectory=$APP/backend
ExecStart=$APP/venv/bin/uvicorn melodex.main:create_app --factory --host 0.0.0.0 --port \${MELODEX_PORT} --proxy-headers --no-server-header
Restart=on-failure
RestartSec=3
# Utwardzenie: zapis tylko do katalogu danych oraz /mnt, /media i /music: folder na pliki tonacji, na wgrane utwory i (po włączeniu) poprawki w plikach.
# O zapisie w tych folderach decydują montowanie (ro) i prawa na hoście. Minus: brak folderu nie blokuje startu.
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$APP/data -/mnt -/media -/music
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q melodex   # bez --now: podwójny start przerywałby migrację bazy
systemctl restart melodex
msg_ok "Usługa melodex uruchomiona"

msg_info "Sprawdzanie działania"
wait_api || { journalctl -u melodex -n 30 --no-pager; msg_error "API nie odpowiada"; exit 1; }
if [[ -n "$OLD" ]]; then rm -rf "$OLD"; OLD=""; fi
msg_ok "API odpowiada: $(curl -fsS "http://127.0.0.1:$PORT/api/health")"

# Aktualizacja z panelu. Usługa strony nie ma praw roota: zostawia plik, a systemd uruchamia `update --auto`.
cat > /etc/systemd/system/melodex-update.service <<'EOF'
[Unit]
Description=Aktualizacja Melodexa

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=/usr/bin/update --auto
EOF
cat > /etc/systemd/system/melodex-update.path <<EOF
[Unit]
Description=Aktualizacja Melodexa: prośba z panelu

[Path]
PathExists=$APP/data/update-now

[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/melodex-update.timer <<'EOF'
[Unit]
Description=Automatyczna aktualizacja Melodexa (gdy włączono ją w Ustawieniach, o wybranej tam godzinie)

[Timer]
# Godzinę sprawdza dopiero `update --auto`: usługa strony nie ma praw, żeby zmienić ten plik.
OnCalendar=*-*-* *:00/30
RandomizedDelaySec=10m

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable -q melodex-update.path melodex-update.timer
systemctl restart melodex-update.path melodex-update.timer

if ! runuser -u melodex -- test -r "$MUSIC_DIR" -a -x "$MUSIC_DIR"; then
  printf ' %s⚠️  Użytkownik melodex nie ma prawa odczytu %s — sprawdź uprawnienia folderu na hoście (others: r-x).%s\n' "$YW" "$MUSIC_DIR" "$CL"
fi

msg_info "Sprzątanie"
apt-get -y -qq autoremove >/dev/null; apt-get -y -qq autoclean >/dev/null
rm -f "$SRC"
msg_ok "Gotowe"
if [[ -n "$BACKUP" ]]; then printf ' Kopia bazy sprzed aktualizacji: %s\n Przywracanie w konsoli kontenera: update --restore\n' "$BACKUP"; fi
