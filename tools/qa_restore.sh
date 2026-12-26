#!/usr/bin/env bash
# Test "update --restore". Uruchamiać w JEDNORAZOWYM kontenerze ze świeżym Melodexem:
# zakłada konta, podmienia bazę i dodaje celowo zepsute kopie.
# shellcheck disable=SC2034,SC2016  # zmienne i warunki czyta eval w ok()
export LC_ALL=C.UTF-8
H=http://localhost:8080; J='Content-Type: application/json'; B=/opt/melodex/data/backups; D=/opt/melodex/data/melodex.db
bledy=0
ok() { if eval "$2"; then echo "OK   $1"; else echo "BLAD $1"; bledy=$((bledy+1)); fi; }
users() { python3 -c "import sqlite3;print(','.join(r[0] for r in sqlite3.connect('file:$D?mode=ro',uri=True).execute('select name from users order by id')))"; }
mk() { runuser -u melodex -- python3 -c "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);c.executescript(sys.argv[2]);c.commit();c.close()" "$1" "$2"; }
zdrowy() { for _ in $(seq 30); do curl -fs $H/api/health >/dev/null && return 0; sleep 1; done; return 1; }
[ -z "$(users)" ] || { echo "STOP: ten Melodex ma już konta"; exit 1; }
curl -s -o /dev/null -X POST -H "$J" -d '{"email":"a@example.com","password":"haslo-a1","name":"A"}' $H/api/auth/setup
[ "$(users)" = A ] || { echo "STOP: nie udało się założyć konta (instalacja bez hasła administratora?)"; exit 1; }
update --force >/tmp/u.log 2>&1; ok "update --force" "[ $? = 0 ]"; K=$(ls $B | tail -1); echo "     kopia $K"
curl -s -o /dev/null -X POST -H "$J" -d '{"email":"b@example.com","password":"haslo-b1","name":"B"}' $H/api/auth/register
ok "przed: konta A,B" '[ "$(users)" = A,B ]'
echo nie | update --restore "$K" >/tmp/o 2>&1; ok "odmowa nic nie zmienia" '[ "$(users)" = A,B ] && grep -q Anulowano /tmp/o'
echo tak | update --restore nie-ma.db >/tmp/o 2>&1; ok "nieistniejaca kopia odrzucona" 'grep -q "Nie ma takiej kopii" /tmp/o'
echo tak | update --restore "$K" >/tmp/o 2>&1; r=$?; ok "przywrocenie po nazwie" '[ $r = 0 ] && [ "$(users)" = A ]'; tail -2 /tmp/o
printf '1\ntak\n' | update --restore >/tmp/o 2>&1; ok "z listy, nr 1 = stan sprzed przywrocenia" '[ "$(users)" = A,B ]'; grep -E '^ +[0-9]+\)' /tmp/o
c1=melodex-1.2.1-20250101-000001.db; c2=melodex-1.2.1-20250101-000002.db; c3=melodex-1.2.1-20250101-000003.db
for c in $c1 $c2 $c3; do runuser -u melodex -- cp $B/$K $B/$c; done
python3 - $B/$c1 <<'P'
import sys
f=open(sys.argv[1],'r+b'); f.seek(4096); f.write(b'\xff'*40000)
P
mk $B/$c2 'PRAGMA user_version=9999;'
mk $B/$c3 'DROP TABLE settings; CREATE TABLE settings(x);'
echo tak | update --restore $c1 >/tmp/o 2>&1; ok "uszkodzona odrzucona" '[ "$(users)" = A,B ] && grep -q uszkodzona /tmp/o'
echo tak | update --restore $c2 >/tmp/o 2>&1; ok "nowszy schemat odrzucony" '[ "$(users)" = A,B ] && grep -q nowszej /tmp/o'
s=$(date +%s); echo tak | update --restore $c3 >/tmp/o 2>&1; r=$?; ok "baza, z ktora nie wstaje: powrot (kod $r, $(( $(date +%s)-s )) s)" '[ $r != 0 ] && [ "$(users)" = A,B ]'; tail -3 /tmp/o
ok "usluga dziala" 'zdrowy && systemctl is-active -q melodex'
ok "logowanie B po powrocie" '[ "$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "$J" -d "{\"email\":\"b@example.com\",\"password\":\"haslo-b1\"}" $H/api/auth/login)" = 200 ]'
curl -s $H/api/health; echo; ls -la $B | tail -n +4; ls -A /opt/melodex/data
[ $bledy = 0 ] && echo "WYNIK OK" || { echo "BLEDOW $bledy"; exit 1; }
