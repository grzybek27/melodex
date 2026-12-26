#!/usr/bin/env bash
# Melodex — instalacja WEWNĄTRZ kontenera (Debian 12/13).
# Wywoływany przez ct/melodex.sh. Można też uruchomić ręcznie:
#   MELODEX_SRC=/root/melodex.tar.gz bash melodex-install.sh
# Hasło administratora ustawia się na stronie przy pierwszym wejściu. Można je też podać na stdin
# (jedna linia) — nie trafia wtedy do argumentów procesu.
#
# Tryby: install (domyślnie) | update  (update zachowuje bazę, cache i ustawienia)
set -Eeuo pipefail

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

msg_info "Rozpakowywanie aplikacji"
STAGE=$(mktemp -d)
tar -xzf "$SRC" -C "$STAGE"
[[ -d "$STAGE/backend/melodex" && -f "$STAGE/backend/requirements.txt" ]] || { msg_error "Uszkodzona paczka"; exit 1; }
[[ "$MODE" == "update" ]] && systemctl stop melodex 2>/dev/null || true
mkdir -p "$APP/data"
rm -rf "$APP/backend" "$APP/web"
cp -a "$STAGE/backend" "$APP/backend"
if [[ -d "$STAGE/web" ]]; then cp -a "$STAGE/web" "$APP/web"; else mkdir -p "$APP/web"; fi
cp "$STAGE/VERSION" "$APP/VERSION" 2>/dev/null || true
install -m 755 "$STAGE/install/update.sh" /usr/bin/update   # polecenie „update” w konsoli kontenera
rm -rf "$STAGE"
msg_ok "Aplikacja w $APP"

msg_info "Środowisko Python (venv + pip)"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/backend/requirements.txt"
"$APP/venv/bin/pip" freeze > "$APP/requirements.lock"   # dokładne wersje — do diagnozy
msg_ok "Zainstalowano: $(grep -iE '^(fastapi|uvicorn|mutagen|pillow)==' "$APP/requirements.lock" | tr '\n' ' ')"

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
# Utwardzenie: zapis tylko do katalogu danych oraz /mnt i /media, gdzie można wybrać folder na pliki tonacji.
# O zapisie w tych folderach decydują montowanie (ro) i prawa na hoście. Minus: brak folderu nie blokuje startu.
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$APP/data -/mnt -/media
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q --now melodex
systemctl restart melodex
msg_ok "Usługa melodex uruchomiona"

msg_info "Sprawdzanie działania"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null || { journalctl -u melodex -n 30 --no-pager; msg_error "API nie odpowiada"; exit 1; }
msg_ok "API odpowiada: $(curl -fsS "http://127.0.0.1:$PORT/api/health")"

if ! runuser -u melodex -- test -r "$MUSIC_DIR" -a -x "$MUSIC_DIR"; then
  printf ' %s⚠️  Użytkownik melodex nie ma prawa odczytu %s — sprawdź uprawnienia folderu na hoście (others: r-x).%s\n' "$YW" "$MUSIC_DIR" "$CL"
fi

msg_info "Sprzątanie"
apt-get -y -qq autoremove >/dev/null; apt-get -y -qq autoclean >/dev/null
rm -f "$SRC"
msg_ok "Gotowe"
