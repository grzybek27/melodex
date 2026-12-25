#!/usr/bin/env bash
# Buduje dist/melodex.tar.gz (backend + web + install + VERSION). Testy nie trafiają do paczki.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' backend/melodex/config.py)
[[ -n "$VERSION" ]] || { echo "Brak VERSION w config.py" >&2; exit 1; }
if grep -rIl $'\r' backend install ct web 2>/dev/null | grep -v '\.svg$'; then
  echo "BŁĄD: pliki z końcami linii CRLF (wyżej) — zepsują skrypty na Linuksie" >&2; exit 1
fi
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/backend" dist
cp -R backend/melodex backend/requirements.txt "$STAGE/backend/"
cp -R install "$STAGE/"
[[ -d web ]] && cp -R web "$STAGE/"
printf '%s\n' "$VERSION" > "$STAGE/VERSION"
find "$STAGE" -name '__pycache__' -prune -exec rm -rf {} +
# Jawna lista (bez "./" na początku nazw) — ct/melodex.sh wyciąga konkretne ścieżki.
ENTRIES=(backend install VERSION); [[ -d "$STAGE/web" ]] && ENTRIES+=(web)
tar -czf dist/melodex.tar.gz -C "$STAGE" --owner=0 --group=0 "${ENTRIES[@]}"
cp ct/melodex.sh dist/melodex.sh
echo "dist/melodex.tar.gz ($VERSION, $(du -h dist/melodex.tar.gz | cut -f1))"
