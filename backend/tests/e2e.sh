#!/usr/bin/env bash
# Test E2E przez HTTP na działającej instancji (z zewnątrz kontenera).
#   bash e2e.sh http://192.168.1.50:8080 [hasło-admina]
# Nie modyfikuje plików muzyki. Zwiększa liczniki plays/downloads (to zamierzone).
set -uo pipefail
H="${1:?Podaj adres, np. http://192.168.1.50:8080}"; PW="${2:-}"
PASS=0; FAIL=0; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
ok()   { PASS=$((PASS+1)); printf '  \033[32m✔\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); printf '  \033[31m✖ %s\033[0m\n' "$1"; }
check(){ if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
J()    { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)" 2>/dev/null || py -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

echo "== Podstawy"
check "health 200"            '[[ $(code "$H/api/health") == 200 ]]'
N=$(curl -s "$H/api/health" | J 'd["tracks"]')
check "biblioteka niepusta ($N)" '[[ $N -gt 0 ]]'
check "UI pod / (index.html)"  '[[ $(code "$H/") == 200 ]]'
check "OpenAPI dostępne"       '[[ $(code "$H/api/openapi.json") == 200 ]]'

echo "== Lista / wyszukiwanie"
curl -s "$H/api/tracks?limit=500&sort=title" > "$T/all.json"
check "lista zwraca total=$N"  '[[ $(J "d[\"total\"]" < "$T/all.json") == "$N" ]]'
check "paginacja: offset=$((N-1)) daje 1 element" '[[ $(curl -s "$H/api/tracks?limit=50&offset=$((N-1))" | J "len(d[\"items\"])") == 1 ]]'
check "szukanie bez polskich znaków ('zycie')" '[[ $(curl -s "$H/api/tracks?q=zycie" | J "d[\"total\"]") -ge 1 ]]'
check "wrogi input w q nie psuje (\"NEAR(*)\")" '[[ $(code "$H/api/tracks?q=%22NEAR(*)") == 200 ]]'
check "zły sort -> 422"        '[[ $(code "$H/api/tracks?sort=evil") == 422 ]]'

ID=$(J 'next(t["id"] for t in d["items"] if t["has_cover"])' < "$T/all.json")
SIZE=$(curl -s "$H/api/tracks/$ID" | J 'd["size"]')
echo "== Strumień (utwór $ID, $SIZE B)"
curl -s -D "$T/h" -o "$T/full" "$H/api/tracks/$ID/stream"
check "200 + pełny rozmiar"    '[[ $(stat -c %s "$T/full" 2>/dev/null || wc -c < "$T/full") -eq $SIZE ]]'
check "Accept-Ranges: bytes"   'grep -qi "^accept-ranges: bytes" "$T/h"'
check "Content-Type audio/*"   'grep -qi "^content-type: audio/" "$T/h"'
check "Range 0-1023 -> 206"    '[[ $(code -H "Range: bytes=0-1023" "$H/api/tracks/$ID/stream") == 206 ]]'
curl -s -H "Range: bytes=1000-1999" -o "$T/part" "$H/api/tracks/$ID/stream"
check "Range: poprawne bajty"  'cmp -s "$T/part" <(tail -c +1001 "$T/full" | head -c 1000)'
check "Range poza plikiem -> 416" '[[ $(code -H "Range: bytes=$SIZE-" "$H/api/tracks/$ID/stream") == 416 ]]'

echo "== Pobieranie"
curl -s -D "$T/dh" -o "$T/dl" "$H/api/tracks/$ID/download"
check "Content-Disposition: attachment" 'grep -qi "^content-disposition: attachment" "$T/dh"'
check "filename* UTF-8"        'grep -qi "filename\*=UTF-8" "$T/dh"'
check "plik identyczny ze strumieniem" 'cmp -s "$T/dl" "$T/full"'
check "nieistniejący utwór -> 404" '[[ $(code "$H/api/tracks/99999999/download") == 404 ]]'

echo "== Okładka / waveform"
check "okładka 200 image/jpeg" '[[ $(curl -s -o /dev/null -w "%{http_code} %{content_type}" "$H/api/tracks/$ID/cover?size=300") == "200 image/jpeg" ]]'
W=$(J 'd["items"][len(d["items"])//2]["id"]' < "$T/all.json")
t0=$(date +%s%N); curl -s "$H/api/tracks/$W/waveform" > "$T/w1"; t1=$(date +%s%N)
curl -s "$H/api/tracks/$W/waveform" > "$T/w2"; t2=$(date +%s%N)
check "waveform: 200 punktów w [0,1]" '[[ $(J "len(d[\"peaks\"])==200 and all(0<=p<=1 for p in d[\"peaks\"])" < "$T/w1") == True ]]'
echo "     waveform: pierwszy raz $(( (t1-t0)/1000000 )) ms, z cache $(( (t2-t1)/1000000 )) ms"
check "waveform z cache identyczny" 'cmp -s "$T/w1" "$T/w2"'

echo "== ZIP"
IDS=$(J '",".join(str(t["id"]) for t in d["items"][:3])' < "$T/all.json")
curl -s -o "$T/z.zip" -X POST -H 'Content-Type: application/json' -d "{\"ids\":[$IDS]}" "$H/api/download/zip"
check "ZIP (JSON) poprawny, 3 pliki" '[[ $(python3 -c "import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);print(z.testzip() is None and len(z.namelist()))" "$T/z.zip" 2>/dev/null || py -c "import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);print(z.testzip() is None and len(z.namelist()))" "$T/z.zip") == 3 ]]'
check "ZIP (formularz) 200"    '[[ $(code -X POST --data "ids=$IDS" "$H/api/download/zip") == 200 ]]'
check "ZIP > 200 utworów -> 422" '[[ $(code -X POST --data "ids=$(seq -s, 1 201)" "$H/api/download/zip") == 422 ]]'

echo "== Statystyki / wykonawcy"
check "stats: tracks == $N"    '[[ $(curl -s "$H/api/stats" | J "d[\"tracks\"]") == "$N" ]]'
check "artists niepuste"       '[[ $(curl -s "$H/api/artists" | J "len(d[\"items\"])") -gt 0 ]]'

echo "== Administracja"
check "settings bez sesji -> 401" '[[ $(code "$H/api/settings") == 401 ]]'
check "scan POST bez sesji -> 401" '[[ $(code -X POST "$H/api/scan") == 401 ]]'
check "fs bez sesji -> 401"    '[[ $(code "$H/api/fs") == 401 ]]'
check "złe hasło -> 401"       '[[ $(code -X POST -H "Content-Type: application/json" -d "{\"password\":\"zle-haslo\"}" "$H/api/admin/login") == 401 ]]'
if [[ -n "$PW" ]]; then
  curl -s -c "$T/jar" -o /dev/null -X POST -H 'Content-Type: application/json' -d "{\"password\":\"$PW\"}" "$H/api/admin/login"
  check "logowanie -> sesja"   '[[ $(curl -s -b "$T/jar" "$H/api/admin/me" | J "d[\"authenticated\"]") == True ]]'
  check "settings z sesją 200" '[[ $(code -b "$T/jar" "$H/api/settings") == 200 ]]'
  check "fs: /etc zabronione -> 422" '[[ $(code -b "$T/jar" "$H/api/fs?path=/etc") == 422 ]]'
  check "fs: /music listuje"   '[[ $(code -b "$T/jar" "$H/api/fs?path=/music") == 200 ]]'
  check "settings: folder poza dozwolonymi -> 422" '[[ $(code -b "$T/jar" -X PUT -H "Content-Type: application/json" -d "{\"library_dirs\":[\"/etc\"],\"scan_interval\":60}" "$H/api/settings") == 422 ]]'
  curl -s -b "$T/jar" -o /dev/null -X POST "$H/api/admin/logout"
fi

echo "== Obciążenie: 50 równoległych żądań listy + 20 strumieni"
t0=$(date +%s%N)
# Każde żądanie do WŁASNEGO pliku: wspólny plik (">" + ">>") gubił linie przez wyścig zapisów.
mkdir -p "$T/par.d"
for i in $(seq 1 50); do curl -s -o /dev/null -w '%{http_code}\n' "$H/api/tracks?q=a&limit=100" > "$T/par.d/l$i" & done
for i in $(seq 1 20); do curl -s -o /dev/null -w '%{http_code}\n' -H "Range: bytes=0-262143" "$H/api/tracks/$ID/stream" > "$T/par.d/s$i" & done
wait; t1=$(date +%s%N); cat "$T"/par.d/* > "$T/par"
check "70/70 odpowiedzi OK"    '[[ $(grep -cE "^(200|206)$" "$T/par") == 70 ]]'
echo "     czas: $(( (t1-t0)/1000000 )) ms"

echo; echo "Wynik: $PASS zaliczonych, $FAIL niezaliczonych"
[[ $FAIL -eq 0 ]]
