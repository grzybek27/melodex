#!/usr/bin/env bash
# Melodex — katalog muzyki z odsłuchem i pobieraniem (LXC dla Proxmox VE 8/9)
# Styl skryptów community-scripts.org: uruchamiasz na HOŚCIE Proxmox jako root.
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/grzybek27/melodex/main/ct/melodex.sh)"
#   … -- update <CTID>              # to samo z dopiskiem: aktualizacja bez pytań
#   bash melodex.sh [update <CTID>] # z pobranego pliku
# W konsoli kontenera z Melodexem to samo polecenie aktualizuje aplikację.
# Aktualizacja instaluje najnowszy kod z gałęzi main (MELODEX_BRANCH=gałąź ją zmienia), także zmiany jeszcze niewydane.
#
# Źródła nowej instalacji, w tej kolejności: MELODEX_SRC (ścieżka .tar.gz), melodex.tar.gz obok skryptu,
# MELODEX_SRC_URL, a domyślnie najnowsze wydanie z GitHuba (MELODEX_REPO=właściciel/repo zmienia repozytorium).
#
# Tryb nieinteraktywny (automatyzacja/testy) — wszystkie dialogi zastępują zmienne:
#   MELODEX_NONINTERACTIVE=1 MELODEX_HOST_MUSIC=/ścieżka|none
#   [MELODEX_CTID MELODEX_HOSTNAME MELODEX_STORAGE MELODEX_BRIDGE MELODEX_IP=dhcp|1.2.3.4/24
#    MELODEX_GW MELODEX_CORES MELODEX_RAM MELODEX_DISK MELODEX_MUSIC_RO=1 MELODEX_ADMIN_PASSWORD=…]
# Bez MELODEX_ADMIN_PASSWORD hasło administratora ustawia się na stronie przy pierwszym wejściu.
set -Eeuo pipefail
umask 022  # przy umask 077 na hoście kontener nie powstaje, a usługa nie czyta swoich plików

APP="Melodex"
TAG="melodex"
PITCH_DIR="melodex-tonacje"  # jak CACHE_DIRNAME w backend/melodex/pitch.py
UPLOAD_DIR="melodex-wgrane"
REPO="${MELODEX_REPO:-grzybek27/melodex}"
BRANCH="${MELODEX_BRANCH:-main}"  # skąd biorą się aktualizacje; nowa instalacja używa najnowszego wydania
# Uruchomiony z pliku czy przez bash -c "$(curl …)"? W drugim przypadku nie ma katalogu skryptu ani $0.
if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; SELF="bash $0"
else
  SCRIPT_DIR=""; SELF="bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/$REPO/main/ct/melodex.sh)\" --"
fi
NI="${MELODEX_NONINTERACTIVE:-0}"
BT="Melodex — instalator LXC"

YW=$'\033[33m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'; BL=$'\033[36m'; BD=$'\033[1m'; CL=$'\033[m'
msg_info()  { printf ' %s⏳%s %s...\n' "$YW" "$CL" "$1"; }
msg_ok()    { printf ' %s✔️ %s %s\n' "$GN" "$CL" "$1"; }
msg_error() { printf ' %s✖️ %s %s\n' "$RD" "$CL" "$1" >&2; }
die()       { msg_error "$1"; exit 1; }
trap 'msg_error "Błąd w linii $LINENO: $BASH_COMMAND"' ERR

header() {
  if [[ "$NI" != 1 && -t 1 && -n "${TERM:-}" ]]; then clear || true; fi
  cat <<'EOF'
    __  ___     __          __
   /  |/  /__  / /___  ____/ /__  _  __
  / /|_/ / _ \/ / __ \/ __  / _ \| |/_/
 / /  / /  __/ / /_/ / /_/ /  __/>  <
/_/  /_/\___/_/\____/\__,_/\___/_/|_|
EOF
  printf '%s  Katalog muzyki • odsłuch • pobieranie%s\n\n' "$BL" "$CL"
}

# --- dialogi (whiptail; w trybie NI zwracają wartość domyślną) -------------------------
ask_input() {  # ask_input "tytuł" "pytanie" "domyślna" -> stdout
  if [[ "$NI" == 1 ]]; then printf '%s' "$3"; return 0; fi
  whiptail --backtitle "$BT" --title "$1" --inputbox "$2" 10 70 "$3" 3>&1 1>&2 2>&3
}
ask_yesno() {
  [[ "$NI" == 1 ]] && return 0
  whiptail --backtitle "$BT" --title "$1" --yesno "$2" 12 70
}
ask_password() {  # dwukrotne wpisanie + walidacja
  local p1 p2
  while true; do
    p1=$(whiptail --backtitle "$BT" --title "Hasło administratora" --passwordbox \
      "Hasło administratora Melodexa (min. 6 znaków)." 11 70 3>&1 1>&2 2>&3) || return 1
    p2=$(whiptail --backtitle "$BT" --title "Hasło administratora" --passwordbox "Powtórz hasło" 9 70 3>&1 1>&2 2>&3) || return 1
    if [[ ${#p1} -lt 6 ]]; then whiptail --backtitle "$BT" --msgbox "Hasło jest za krótkie (min. 6 znaków)." 8 60 >&2  # >&2: funkcja jest w $(...) — inaczej okno rysuje się do zmiennej
    elif [[ "$p1" != "$p2" ]]; then whiptail --backtitle "$BT" --msgbox "Hasła się różnią." 8 60 >&2
    else printf '%s' "$p1"; return 0; fi
  done
}

# Przeglądarka folderów hosta w whiptail: wejście w folder, ".." w górę, wybór, wpisanie ręczne, brak.
browse_host_dir() {  # browse_host_dir "start" "tytuł" "opis" -> stdout: ścieżka | "none"
  local cur="${1:-/}" title="$2" desc="$3" choice
  [[ -d "$cur" ]] || cur=/
  while true; do
    local items=("[WYBIERZ]" "✔ Użyj: $cur" "[WPISZ]" "✎ Wpisz ścieżkę ręcznie" "[BRAK]" "— Bez folderu (dodam później)")
    [[ "$cur" != "/" ]] && items+=(".." "↑ Folder nadrzędny")
    local d n=0
    while IFS= read -r -d '' d; do
      local name="${d##*/}"
      [[ "$name" == .* || "$name" == "proc" || "$name" == "sys" || "$name" == "dev" ]] && continue
      local cnt
      cnt=$(find "$d" -maxdepth 1 -type f \( -iname '*.mp3' -o -iname '*.flac' -o -iname '*.m4a' -o -iname '*.ogg' -o -iname '*.opus' -o -iname '*.wav' \) 2>/dev/null | wc -l)
      items+=("$name/" "$( ((cnt > 0)) && printf '♪ %s plików audio' "$cnt" || printf ' ')")
      n=$((n + 1)); ((n >= 300)) && break
    done < <(find "$cur" -mindepth 1 -maxdepth 1 -type d -print0 2>/dev/null | sort -z)
    choice=$(whiptail --backtitle "$BT" --title "$title" --menu "Bieżący folder: $cur\n$desc" \
      22 78 12 "${items[@]}" 3>&1 1>&2 2>&3) || return 1
    case "$choice" in
      "[WYBIERZ]") printf '%s' "$cur"; return 0 ;;
      "[BRAK]") printf 'none'; return 0 ;;
      "[WPISZ]")
        local typed
        typed=$(ask_input "$title" "Pełna ścieżka na hoście Proxmox:" "$cur") || continue
        if [[ -d "$typed" ]]; then cur="$(realpath "$typed")"
        else whiptail --backtitle "$BT" --msgbox "Folder nie istnieje:\n$typed" 9 70 >&2; fi ;;
      "..") cur="$(dirname "$cur")" ;;
      *) cur="$(realpath "$cur/${choice%/}")" ;;
    esac
  done
}

check_host_dir() {  # check_host_dir ścieżka|none -> zmienna HOST_DIR ("" = brak)
  local sel="$1"
  if [[ "$sel" == "none" ]]; then HOST_DIR=""; return; fi
  [[ "$sel" == /* ]] || die "Ścieżka musi być absolutna: $sel"
  [[ -d "$sel" ]] || die "Folder nie istnieje: $sel"
  sel="$(realpath "$sel")"  # najpierw rozwiąż symlinki, potem sprawdzaj (np. /mnt/x -> /etc)
  case "$sel" in
    /|/etc|/etc/*|/root|/root/*|/proc|/proc/*|/sys|/sys/*|/dev|/dev/*|/boot|/boot/*|/usr|/usr/*|/var/lib/vz|/var/lib/vz/*)
      die "Niedozwolony folder systemowy: $sel" ;;
    *,*) die "Proxmox nie zamontuje folderu z przecinkiem w nazwie: $sel" ;;
  esac
  HOST_DIR="$sel"
}

pick_host_dir() {  # pick_host_dir "start" "tytuł" "opis" -> HOST_DIR
  local sel
  sel=$(browse_host_dir "$@") || die "Anulowano"
  check_host_dir "$sel"
}

pick_music_dir() {  # pick_music_dir "start" ["gdzie w kontenerze"] -> MUSIC_HOST ("" = brak)
  if [[ "$NI" == 1 ]]; then check_host_dir "${MELODEX_HOST_MUSIC:?Ustaw MELODEX_HOST_MUSIC (ścieżka lub none)}"
  else pick_host_dir "${1:-/}" "Folder z muzyką na hoście" "Wybierz folder z utworami (zostanie zamontowany w kontenerze jako ${2:-/music})."; fi
  MUSIC_HOST="$HOST_DIR"
}

# --- źródła -----------------------------------------------------------------------
work_dir() { [[ -n "${WORK:-}" ]] || { WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT; }; }
own_source() { [[ -n "${MELODEX_SRC:-}${MELODEX_SRC_URL:-}" || ( -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/melodex.tar.gz" ) ]]; }   # wskazana paczka zamiast GitHuba
fetch_updater() {  # aktualizacje zawsze z gałęzi main, tym samym skryptem na hoście i w konsoli kontenera
  curl -fsSL --retry 2 "https://raw.githubusercontent.com/$REPO/$BRANCH/install/update.sh" -o "$WORK/update.sh" || die "Nie udało się pobrać skryptu aktualizacji z github.com/$REPO"
}
update_from_main() {  # aktualizuje kontener $CTID
  fetch_updater
  pct push "$CTID" "$WORK/update.sh" /root/melodex-update.sh
  pct exec "$CTID" -- env LC_ALL=C.UTF-8 LANG=C.UTF-8 PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    UPDATE_REPO="$REPO" UPDATE_BRANCH="$BRANCH" bash /root/melodex-update.sh </dev/null || die "Kontener $CTID nie został zaktualizowany (komunikat wyżej)"
  pct exec "$CTID" -- rm -f /root/melodex-update.sh
}

resolve_source() {
  work_dir
  if [[ -n "${MELODEX_SRC:-}" ]]; then SRC="$MELODEX_SRC"
  elif [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/melodex.tar.gz" ]]; then SRC="$SCRIPT_DIR/melodex.tar.gz"
  else
    local url="${MELODEX_SRC_URL:-https://github.com/$REPO/releases/latest/download/melodex.tar.gz}"
    msg_info "Pobieranie paczki aplikacji"
    SRC="$WORK/melodex.tar.gz"
    curl -fsSL "$url" -o "$SRC" || die "Nie udało się pobrać paczki: $url"
    msg_ok "Pobrano paczkę"
  fi
  [[ -f "$SRC" ]] || die "Nie ma pliku: $SRC"
  tar -xzf "$SRC" -C "$WORK" install/melodex-install.sh VERSION 2>/dev/null || die "Paczka nie zawiera install/melodex-install.sh"
  VERSION="$(cat "$WORK/VERSION")"
}

# --- tworzenie ----------------------------------------------------------------------
pick_storage() {
  if [[ -n "${MELODEX_STORAGE:-}" ]]; then STORAGE="$MELODEX_STORAGE"; return; fi
  # Aktywne magazyny obsługujące rootfs kontenerów, od największej wolnej przestrzeni.
  local list
  list=$(pvesm status -content rootdir 2>/dev/null | awk 'NR>1 && $3=="active" {print $1, $6}' | sort -k2 -nr)
  [[ -n "$list" ]] || die "Brak magazynu z obsługą 'rootdir'"
  if [[ "$NI" == 1 ]] || [[ $(wc -l <<<"$list") -eq 1 ]]; then STORAGE=$(head -1 <<<"$list" | cut -d' ' -f1); return; fi
  local items=() name free
  while read -r name free; do items+=("$name" "wolne: $((free / 1024 / 1024)) GiB"); done <<<"$list"
  STORAGE=$(whiptail --backtitle "$BT" --title "Magazyn" --menu "Gdzie utworzyć dysk kontenera?" 16 60 6 "${items[@]}" 3>&1 1>&2 2>&3) || die "Anulowano"
}

ensure_template() {
  local tstore
  tstore=$(pvesm status -content vztmpl 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}')
  [[ -n "$tstore" ]] || die "Brak magazynu na szablony (vztmpl)"
  TEMPLATE=$(pveam list "$tstore" 2>/dev/null | awk '{print $1}' | grep -E 'debian-13-standard_.*_amd64' | sort -V | tail -1 || true)
  if [[ -z "$TEMPLATE" ]]; then
    msg_info "Pobieranie szablonu Debian 13"
    pveam update >/dev/null
    local name
    name=$(pveam available --section system | awk '{print $2}' | grep -E '^debian-13-standard_.*_amd64' | sort -V | tail -1)
    [[ -n "$name" ]] || die "Nie znaleziono szablonu Debian 13"
    pveam download "$tstore" "$name" >/dev/null
    TEMPLATE="$tstore:vztmpl/$name"
  fi
  msg_ok "Szablon: $TEMPLATE"
}

collect_settings() {
  CTID="${MELODEX_CTID:-$(pvesh get /cluster/nextid)}"
  HN="${MELODEX_HOSTNAME:-melodex}"; CORES="${MELODEX_CORES:-2}"; RAM="${MELODEX_RAM:-1024}"
  DISK="${MELODEX_DISK:-8}"; BRIDGE="${MELODEX_BRIDGE:-vmbr0}"; NET_IP="${MELODEX_IP:-dhcp}"; GW="${MELODEX_GW:-}"
  MUSIC_RO="${MELODEX_MUSIC_RO:-1}"
  ADMIN_PW="${MELODEX_ADMIN_PASSWORD:-}"  # puste = hasło ustawia się na stronie
  [[ -z "$ADMIN_PW" || ${#ADMIN_PW} -ge 6 ]] || die "MELODEX_ADMIN_PASSWORD: min. 6 znaków"

  if [[ "$NI" != 1 ]] && ! whiptail --backtitle "$BT" --title "Ustawienia" --yesno \
      "Użyć ustawień domyślnych?\n\n  ID: $CTID   Nazwa: $HN\n  CPU: $CORES   RAM: $RAM MiB   Dysk: $DISK GiB\n  Sieć: $BRIDGE, DHCP\n\n»Nie« = ustawienia zaawansowane." 15 60; then
    CTID=$(ask_input "ID kontenera" "ID kontenera:" "$CTID") || die "Anulowano"
    HN=$(ask_input "Nazwa" "Nazwa hosta:" "$HN") || die "Anulowano"
    CORES=$(ask_input "CPU" "Liczba rdzeni:" "$CORES") || die "Anulowano"
    RAM=$(ask_input "RAM" "Pamięć RAM (MiB):" "$RAM") || die "Anulowano"
    DISK=$(ask_input "Dysk" "Rozmiar dysku (GiB) — baza i cache okładek/waveformów:" "$DISK") || die "Anulowano"
    BRIDGE=$(ask_input "Sieć" "Mostek sieciowy:" "$BRIDGE") || die "Anulowano"
    NET_IP=$(ask_input "Adres IP" "Adres IP w formacie CIDR (np. 192.168.1.50/24) lub dhcp:" "$NET_IP") || die "Anulowano"
    if [[ "$NET_IP" != dhcp ]]; then GW=$(ask_input "Brama" "Brama domyślna:" "$GW") || die "Anulowano"; fi
  fi

  [[ "$CTID" =~ ^[0-9]+$ && "$CTID" -ge 100 ]] || die "Nieprawidłowe ID: $CTID"
  if pct status "$CTID" &>/dev/null || qm status "$CTID" &>/dev/null; then die "ID $CTID jest już zajęte"; fi
  [[ "$HN" =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$ ]] || die "Nieprawidłowa nazwa hosta: $HN"
  [[ "$CORES" =~ ^[0-9]+$ && "$CORES" -ge 1 ]] || die "Nieprawidłowa liczba rdzeni"
  [[ "$RAM" =~ ^[0-9]+$ && "$RAM" -ge 512 ]] || die "RAM: min. 512 MiB"
  [[ "$DISK" =~ ^[0-9]+$ && "$DISK" -ge 4 ]] || die "Dysk: min. 4 GiB"
  ip link show "$BRIDGE" &>/dev/null || die "Mostek $BRIDGE nie istnieje"
  if [[ "$NET_IP" != dhcp ]]; then
    [[ "$NET_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]] || die "Nieprawidłowy adres: $NET_IP"
    [[ -z "$GW" || "$GW" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "Nieprawidłowa brama: $GW"
  fi

  pick_storage
  pick_music_dir "/"
  if [[ -n "$MUSIC_HOST" && "$NI" != 1 ]]; then
    if ask_yesno "Tryb montowania" "Zamontować folder TYLKO DO ODCZYTU?\n\nZalecane. Melodex nie zmienia plików muzyki, dopóki nie włączysz tego w Ustawieniach. Wybierz „Nie”, jeśli ma zapisywać w nich poprawki."; then MUSIC_RO=1; else MUSIC_RO=0; fi
  fi

  if [[ "$NI" != 1 ]]; then
    whiptail --backtitle "$BT" --title "Podsumowanie" --yesno \
      "Utworzyć kontener?\n\n  ID: $CTID   Nazwa: $HN\n  CPU: $CORES   RAM: $RAM MiB   Dysk: $STORAGE ${DISK} GiB\n  Sieć: $BRIDGE, $NET_IP\n  Muzyka: ${MUSIC_HOST:-(brak)} $([[ $MUSIC_RO == 1 ]] && echo '[tylko odczyt]')\n  Wersja: $VERSION" 16 70 || die "Anulowano"
  fi
}

wait_for_network() {

  for _ in $(seq 1 60); do
    if pct exec "$CTID" -- sh -c 'getent hosts deb.debian.org >/dev/null 2>&1'; then return 0; fi
    sleep 1
  done
  die "Kontener nie uzyskał dostępu do sieci (DHCP/DNS?)"
}

ct_ip() { pct exec "$1" -- sh -c "hostname -I | awk '{print \$1}'" 2>/dev/null || true; }

create_ct() {
  local net="name=eth0,bridge=$BRIDGE,ip=$NET_IP"
  [[ -n "$GW" ]] && net+=",gw=$GW"
  local args=(
    --hostname "$HN" --cores "$CORES" --memory "$RAM" --swap 512
    --rootfs "$STORAGE:$DISK" --net0 "$net"
    --unprivileged 1 --features nesting=1 --onboot 1 --ostype debian
    --tags "$TAG;music" --timezone host
    --description "<h2>Melodex</h2><p>Katalog muzyki • odsłuch • pobieranie. Wersja $VERSION.</p><p>Port 8080. CLI w kontenerze: <code>melodex-cli</code>.</p>"
  )
  if [[ -n "$MUSIC_HOST" ]]; then
    local mp="$MUSIC_HOST,mp=/music"; [[ "$MUSIC_RO" == 1 ]] && mp+=",ro=1"
    args+=(--mp0 "$mp")
  fi
  msg_info "Tworzenie kontenera $CTID"
  pct create "$CTID" "$TEMPLATE" "${args[@]}" >/dev/null
  msg_ok "Kontener $CTID utworzony"
  msg_info "Uruchamianie"
  pct start "$CTID"
  wait_for_network
  msg_ok "Kontener działa, sieć OK"
}

run_installer() {  # run_installer CTID install|update [hasło]
  pct push "$1" "$SRC" /root/melodex.tar.gz
  pct push "$1" "$WORK/install/melodex-install.sh" /root/melodex-install.sh
  printf '%s\n' "${3:-}" | pct exec "$1" -- env LC_ALL=C.UTF-8 LANG=C.UTF-8 PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin MELODEX_MUSIC_DIR=/music MELODEX_SRC=/root/melodex.tar.gz bash /root/melodex-install.sh "$2"
  pct exec "$1" -- rm -f /root/melodex-install.sh
}

do_install() {
  collect_settings
  ensure_template
  create_ct
  run_installer "$CTID" install "$ADMIN_PW"
  local ip; ip=$(ct_ip "$CTID"); ip="${ip:-<adres-kontenera>}"
  printf '\n %s%s gotowy!%s\n' "$GN" "$APP" "$CL"
  printf ' Otwórz: %shttp://%s:8080%s\n' "$BD" "$ip" "$CL"
  if [[ -n "$ADMIN_PW" ]]; then
    printf ' Ustawienia (hasło administratora): %shttp://%s:8080/#/settings%s\n\n' "$BD" "$ip" "$CL"
  else
    printf ' %sUstaw teraz hasło administratora:%s %shttp://%s:8080/#/settings%s\n' "$YW" "$CL" "$BD" "$ip" "$CL"
    printf ' Zrób to od razu: do tego czasu hasło może ustawić każdy w Twojej sieci lokalnej.\n\n'
  fi
  printf ' Aktualizacja: %s update %s\n\n' "$SELF" "$CTID"
  unset ADMIN_PW
}

# --- utrzymanie istniejących CT -------------------------------------------------------
melodex_cts() {  # pliki konfiguracyjne zamiast `pct config` w pętli: 0,01 s zamiast ~30 s przy 30 CT
  local f
  for f in /etc/pve/lxc/*.conf; do
    # Pełny tag (rozdzielane ";" lub ","): "melodex" tak, "melodex-old" nie.
    [[ -f "$f" ]] && grep -qE "^tags:[[:space:]]*(.*[;, ])?$TAG([;, ].*)?$" "$f" && basename "$f" .conf
  done
  return 0
}

pick_ct() {
  local ids; ids=$(melodex_cts)
  [[ -n "$ids" ]] || die "Brak kontenerów Melodex (tag: $TAG)"
  if [[ $(wc -l <<<"$ids") -eq 1 ]]; then CTID="$ids"; return; fi
  local items=() id
  for id in $ids; do items+=("$id" "$(pct config "$id" | awk '/^hostname:/ {print $2}')"); done
  CTID=$(whiptail --backtitle "$BT" --title "Kontener" --menu "Który kontener Melodex?" 15 60 6 "${items[@]}" 3>&1 1>&2 2>&3) || die "Anulowano"
}

do_update() {
  [[ -n "${CTID:-}" ]] || pick_ct
  grep -q running <<<"$(pct status "$CTID")" || pct start "$CTID"
  wait_for_network
  local current; current=$(pct exec "$CTID" -- cat /opt/melodex/VERSION 2>/dev/null) || current=""
  if [[ -n "$current" ]] && ! own_source; then update_from_main; return; fi
  # Wskazana paczka albo niedokończona instalacja; starszej wersji nie instalujemy.
  resolve_source
  current="${current:-$VERSION}"
  if [[ "$current" != "$VERSION" && "$(printf '%s\n' "$VERSION" "$current" | sort -V | head -1)" == "$VERSION" ]]; then
    die "Kontener ma wersję $current, a pobrana paczka $VERSION jest starsza. Nic nie zmieniam"
  fi
  msg_info "Aktualizacja $CTID do wersji $VERSION"
  run_installer "$CTID" update
  msg_ok "Zaktualizowano ($VERSION). Baza, liczniki i ustawienia zachowane."
}

# W konsoli kontenera ten sam skrypt aktualizuje aplikację, jak w community-scripts (argumenty są zbędne).
update_here() {
  [[ -d /opt/melodex ]] || die "Tu nie ma Melodexa ani Proxmox VE. Instalacja: uruchom to polecenie w konsoli hosta Proxmox. Aktualizacja: na hoście albo w konsoli kontenera z Melodexem."
  command -v curl >/dev/null || die "Brak programu curl. Zainstaluj go: apt-get update && apt-get install -y curl"
  # Zawsze skrypt z main: ten z wersji 1.2.1 i starszych widzi tylko wydania, a 1.0.0 nie ma go wcale.
  header
  work_dir
  if own_source; then resolve_source; UPDATE_SRC="$SRC"; export UPDATE_SRC; fi
  fetch_updater
  UPDATE_REPO="$REPO" UPDATE_BRANCH="$BRANCH" bash "$WORK/update.sh" || exit 1
}

restart_with() {  # restart_with CTID opis -- pct set args...
  local id="$1" desc="$2"; shift 3
  ask_yesno "Restart" "$desc wymaga krótkiego restartu kontenera $id. Kontynuować?" || die "Anulowano"
  msg_info "Zmiana punktów montowania"
  pct shutdown "$id" --timeout 30 2>/dev/null || pct stop "$id"
  pct set "$id" "$@"
  pct start "$id"
  msg_ok "Gotowe"
}

do_change_folder() {
  pick_ct
  pick_music_dir "$(pct config "$CTID" | sed -n 's/^mp0: \([^,]*\),.*/\1/p' | head -1)"
  if [[ -z "$MUSIC_HOST" ]]; then
    restart_with "$CTID" "Odmontowanie /music" -- --delete mp0
  else
    local mp="$MUSIC_HOST,mp=/music"
    ask_yesno "Tryb montowania" "Tylko do odczytu? (zalecane)\n\nWybierz „Nie”, jeśli Melodex ma zapisywać poprawki w plikach albo folder jest na wgrane utwory." && mp+=",ro=1"
    restart_with "$CTID" "Zmiana folderu /music" -- --mp0 "$mp"
  fi
  printf ' Melodex przeskanuje /music przy starcie.\n'
}

mount_under_mnt() {  # mount_under_mnt "folder hosta" ["opcje, np. ,ro=1"] -> TARGET (/mnt/<nazwa>)
  local cfg n=1 name; cfg=$(pct config "$CTID")
  while grep -q "^mp$n:" <<<"$cfg"; do n=$((n + 1)); done
  name=$(basename "$1" | { iconv -f UTF-8 -t ASCII//TRANSLIT 2>/dev/null || cat; } | tr -c 'A-Za-z0-9._-' '_' | tr -s '_' | sed 's/^_//; s/_$//'); name="${name:-folder$n}"
  # Dwa foldery hosta o tej samej nazwie nie mogą trafić w to samo miejsce.
  if grep -qE "^mp[0-9]+:.*,mp=/mnt/${name//./\\.}(,|$)" <<<"$cfg"; then name+="_$n"; fi
  TARGET="/mnt/$name"
  restart_with "$CTID" "Dodanie folderu $TARGET" -- "--mp$n" "$1,mp=$TARGET${2:-}"
}

do_add_folder() {
  pick_ct
  pick_music_dir "/" "/mnt/…"
  [[ -n "$MUSIC_HOST" ]] || die "Nie wybrano folderu"
  local opts=""
  ask_yesno "Tryb montowania" "Tylko do odczytu? (zalecane)\n\nWybierz „Nie”, jeśli Melodex ma zapisywać poprawki w plikach albo folder jest na wgrane utwory." && opts=",ro=1"
  mount_under_mnt "$MUSIC_HOST" "$opts"
  printf ' Folder widoczny w kontenerze jako %s%s%s — dodaj go w Melodex: Ustawienia → Dodaj folder.\n' "$BD" "$TARGET" "$CL"
}

host_id() {  # host_id uid_map|gid_map PID ID_W_KONTENERZE -> ID na hoście (uwzględnia lxc.idmap)
  awk -v id="$3" 'id >= $1 && id < $1 + $3 { printf "%d", $2 + id - $1; exit }' "/proc/$2/$1"
}

# Tworzy podfolder i oddaje go użytkownikowi melodex z kontenera. Folderu użytkownika nie zmienia.
prepare_own_dir() {  # prepare_own_dir "folder hosta" "podfolder" "co kontener zobaczy: folder albo sam podfolder"
  local sub="$1/$2" seen="$3" pid uid gid new=0 rule="Dysk musi być zapisywalny"
  [[ "${1##*/}" != "$2" ]] || die "Wybierz folder nadrzędny: podfolder $2 powstanie w nim sam"
  pid=$(lxc-info -n "$CTID" -pH) || die "Kontener $CTID nie działa"
  uid=$(host_id uid_map "$pid" "$(pct exec "$CTID" -- id -u melodex)")
  gid=$(host_id gid_map "$pid" "$(pct exec "$CTID" -- id -g melodex)")
  [[ -n "$uid" && -n "$gid" ]] || die "Nie udało się ustalić właściciela plików dla kontenera $CTID"
  # Dowiązanie skierowałoby zmianę właściciela w inne miejsce.
  [[ ! -L "$sub" ]] || die "$sub jest dowiązaniem symbolicznym"
  if [[ ! -e "$sub" ]]; then mkdir -m 755 "$sub" || die "Nie można utworzyć $sub"; new=1; fi
  [[ -d "$sub" ]] || die "$sub nie jest folderem"
  # Sprawdzamy jako melodex, od montowanego folderu w dół: tylko tyle widać w kontenerze.
  if ! chown -h "$uid:$gid" "$sub" ||
     ! (cd "$seen" && setpriv --reuid "$uid" --regid "$gid" --clear-groups test -w ".${sub#"$seen"}" -a -x ".${sub#"$seen"}"); then
    if ((new)); then rmdir "$sub" || true; fi
    [[ "$seen" == "$sub" ]] || rule="Folder $1 musi być przechodni (chmod o+x), a dysk zapisywalny"
    die "Melodex nie może zapisywać w $sub. $rule i z obsługą właścicieli plików."
  fi
  msg_ok "Podfolder $sub gotowy do zapisu"
}

do_add_pitch_folder() {
  pick_ct
  pick_host_dir "/" "Folder na pliki tonacji" "Wybierz folder na zmienione tonacje. Powstanie w nim podfolder $PITCH_DIR."
  [[ -n "$HOST_DIR" ]] || die "Nie wybrano folderu"
  grep -q running <<<"$(pct status "$CTID")" || pct start "$CTID"
  prepare_own_dir "$HOST_DIR" "$PITCH_DIR" "$HOST_DIR"
  mount_under_mnt "$HOST_DIR"
  printf ' W Melodexie otwórz Ustawienia → Pliki zmienionych tonacji → Zmień folder, wybierz %s%s%s i zapisz.\n' "$BD" "$TARGET" "$CL"
}

do_add_upload_folder() {
  pick_ct
  pick_host_dir "/" "Folder na wgrane utwory" "Wybierz miejsce poza folderem z muzyką. Powstanie w nim podfolder $UPLOAD_DIR."
  [[ -n "$HOST_DIR" ]] || die "Nie wybrano folderu"
  local sub="$HOST_DIR/$UPLOAD_DIR" seen="" mp src to
  while IFS= read -r mp; do
    src=$(realpath -m "${mp%%,*}"); to=$(sed -n 's/.*,mp=\([^,]*\).*/\1/p' <<<"$mp")
    [[ "$sub/" == "$src/"* ]] || continue
    # Folderu z muzyką Melodex nie zmienia, a plik widoczny w dwóch miejscach byłby w sklepie dwa razy.
    [[ "$to" != /music && "$mp," != *,ro=1,* ]] || die "Folder $src jest w kontenerze folderem z muzyką albo tylko do odczytu. Wybierz miejsce poza nim, na przykład folder obok."
    if [[ "$to" == /mnt/* || "$to" == /media/* ]]; then seen="$src"; TARGET="$to${sub#"$src"}"; fi
  done < <(pct config "$CTID" | sed -n 's/^mp[0-9]*: \(\/.*\)/\1/p')
  grep -q running <<<"$(pct status "$CTID")" || pct start "$CTID"
  prepare_own_dir "$HOST_DIR" "$UPLOAD_DIR" "${seen:-$sub}"
  [[ -n "$seen" ]] || mount_under_mnt "$sub"  # sam podfolder: reszty wybranego folderu kontener nie musi widzieć
  printf ' W Melodexie otwórz Ustawienia → Biblioteka → Wgrywanie utworów, zaznacz „W innym folderze”, wybierz %s%s%s i zapisz.\n' "$BD" "$TARGET" "$CL"
}

do_reset_password() {
  pick_ct
  # Każdy administrator ma własne konto; pytamy, czyje hasło zmienić, tylko gdy jest ich kilku. Bez kont lista jest pusta.
  local pw email="" emails items=() e
  mapfile -t emails < <(pct exec "$CTID" -- /usr/local/bin/melodex-cli admins 2>/dev/null)
  if (( ${#emails[@]} > 1 )); then
    for e in "${emails[@]}"; do items+=("$e" ""); done
    email=$(whiptail --backtitle "$BT" --title "Reset hasła" --menu "Konto administratora" 18 70 8 "${items[@]}" 3>&1 1>&2 2>&3) || die "Anulowano"
  fi
  pw=$(ask_password) || die "Anulowano"
  printf '%s\n' "$pw" | pct exec "$CTID" -- /usr/local/bin/melodex-cli set-password ${email:+"$email"}
  msg_ok "Hasło zmienione (stare sesje wylogowane)"
}

# --- start ------------------------------------------------------------------------
main() {
  [[ $EUID -eq 0 ]] || die "Uruchom jako root"
  if ! command -v pveversion >/dev/null; then update_here; return; fi
  [[ "$NI" == 1 ]] || command -v whiptail >/dev/null || die "Brak whiptail"
  header
  work_dir
  if [[ "${1:-}" == "update" ]]; then CTID="${2:-}"; [[ -n "$CTID" ]] || NI=0; do_update; return; fi
  resolve_source
  msg_ok "Paczka $APP $VERSION"

  if [[ "$NI" == 1 ]] || [[ -z "$(melodex_cts)" ]]; then do_install; return; fi

  local choice
  choice=$(whiptail --backtitle "$BT" --title "$APP" --menu "Znaleziono istniejący kontener Melodex. Co zrobić?" 18 70 7 \
    "1" "Nowa instalacja (kolejny kontener)" \
    "2" "Aktualizuj aplikację" \
    "3" "Zmień folder biblioteki (/music)" \
    "4" "Dodaj kolejny folder z hosta (/mnt/…)" \
    "5" "Zresetuj hasło administratora" \
    "6" "Dodaj folder na pliki tonacji" \
    "7" "Dodaj folder na wgrane utwory" 3>&1 1>&2 2>&3) || die "Anulowano"
  case "$choice" in
    1) do_install ;; 2) do_update ;; 3) do_change_folder ;; 4) do_add_folder ;; 5) do_reset_password ;;
    6) do_add_pitch_folder ;; 7) do_add_upload_folder ;;
  esac
}

main "$@"
