"""Test interaktywnego kreatora ct/melodex.sh: wirtualny terminal + naciskanie klawiszy w whiptail.

Na hoście Proxmox:  PYTHONPATH=<pexpect> python3 test_wizard.py <katalog> <folder-muzyki> <podfolder> <hasło>
Tworzy NOWY kontener (pierwsze wolne ID) i drukuje "WIZARD_CTID=<id>". Usunięcie CT należy do wywołującego.
"""
import os
import re
import subprocess
import sys
import time

import pexpect

DIR, MUSIC, SUBDIR, PW = sys.argv[1:5]
DOWN, ENTER, BKSP = "\x1b[B", "\r", "\x7f"
ENV = {"TERM": "xterm", "LC_ALL": "C.UTF-8", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}
ctid = os.environ.get("REUSE_CTID") or subprocess.check_output(["pvesh", "get", "/cluster/nextid"], text=True).strip()
print(f"WIZARD_CTID={ctid}", flush=True)
log = open("/root/melodex-test/wizard.log", "w")


def spawn():
    c = pexpect.spawn("bash", [f"{DIR}/melodex.sh"], cwd=DIR, encoding="utf-8", timeout=60,
                      env=ENV, dimensions=(40, 120))
    c.logfile_read = log
    return c


def step(c, pattern, keys, label):
    c.expect(pattern)
    time.sleep(0.5)  # whiptail kończy rysowanie
    c.send(keys)
    print(f"  ✔ {label}", flush=True)


def pick_ct(c):
    """Menu wyboru CT: przewiń do pozycji z nowym ID."""
    c.expect("Który kontener")
    time.sleep(0.5)
    # Ta sama kolejność co w skrypcie: glob /etc/pve/lxc/*.conf (posortowany leksykograficznie).
    mel = subprocess.check_output(
        ["bash", "-c", r'for f in /etc/pve/lxc/*.conf; do grep -qE "^tags:[[:space:]]*(.*[;, ])?melodex([;, ].*)?$" "$f" && basename "$f" .conf; done; true'],
        text=True).split()
    c.send(DOWN * mel.index(ctid) + ENTER)
    print(f"  ✔ wybrano CT {ctid} z {mel}", flush=True)


def install():
    print("== Instalacja przez kreator")
    c = spawn()
    step(c, "Co zrobi", ENTER, "menu: 1 = nowa instalacja")
    step(c, "ustawie", ENTER, "ustawienia domyślne: Tak")
    step(c, "Gdzie utworzy", ENTER, "magazyn: pierwszy (najwięcej wolnego miejsca)")
    step(c, "Folder z muzyk", DOWN + ENTER, "przeglądarka folderów: [WPISZ]")
    step(c, "Pełna ścieżka", BKSP * 5 + "/nie/ma/takiego" + ENTER, "wpisano nieistniejący folder")
    step(c, "nie istnieje", ENTER, "komunikat: folder nie istnieje ✔ widoczny")
    step(c, "Folder z muzyk", DOWN + ENTER, "[WPISZ] ponownie")
    step(c, "Pełna ścieżka", BKSP * 5 + MUSIC + ENTER, f"wpisano {MUSIC}")
    step(c, re.escape(MUSIC), ENTER, "[WYBIERZ] bieżący folder")
    step(c, "TYLKO DO ODCZYTU", ENTER, "tylko do odczytu: Tak")
    step(c, "Utworzy", ENTER, "podsumowanie: Tak (bez pytania o hasło)")
    c.expect("gotowy", timeout=900)
    c.expect("Ustaw teraz hasło")
    c.expect(pexpect.EOF, timeout=30)
    c.close()
    assert c.exitstatus == 0, f"kod wyjścia {c.exitstatus}"
    print("  ✔ instalacja zakończona (kod 0)", flush=True)


if os.environ.get("REUSE_CTID"):
    print("== Instalacja pominięta (REUSE_CTID)")
else:
    install()

print("== Menu 5: reset hasła")
c = spawn()
step(c, "Co zrobi", DOWN * 4 + ENTER, "menu: 5 = reset hasła")
pick_ct(c)
step(c, "min\\. 6", "abc" + ENTER, "hasło za krótkie (abc)")
step(c, "Powt", "abc" + ENTER, "powtórzenie")
step(c, "za kr", ENTER, "komunikat: hasło za krótkie ✔ widoczny")
step(c, "min\\. 6", PW + ENTER, "hasło")
step(c, "Powt", PW + "x" + ENTER, "powtórzenie RÓŻNE")
step(c, "si. r", ENTER, "komunikat: hasła się różnią ✔ widoczny")
step(c, "min\\. 6", PW + ENTER, "hasło")
step(c, "Powt", PW + ENTER, "powtórzenie zgodne")
c.expect("Hasło zmienione")
c.expect(pexpect.EOF, timeout=30)
c.close()
assert c.exitstatus == 0
print("  ✔ hasło zmienione (kod 0)", flush=True)

print("== Menu 4: dodanie folderu")
c = spawn()
step(c, "Co zrobi", DOWN * 3 + ENTER, "menu: 4 = dodaj folder")
pick_ct(c)
step(c, "Folder z muzyk", DOWN + ENTER, "[WPISZ]")
step(c, "Pełna ścieżka", BKSP * 5 + SUBDIR + ENTER, f"wpisano {SUBDIR}")
step(c, "Bie..cy folder", ENTER, "[WYBIERZ]")
step(c, "Tylko do odczytu", ENTER, "tylko do odczytu: Tak")
step(c, "restartu", ENTER, "potwierdzenie restartu: Tak")
c.expect("Ustawienia", timeout=180)
c.expect(pexpect.EOF, timeout=30)
c.close()
assert c.exitstatus == 0
print("  ✔ folder dodany (kod 0)", flush=True)
