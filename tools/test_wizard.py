"""Test interaktywnego kreatora ct/melodex.sh: wirtualny terminal + naciskanie klawiszy w whiptail.

Na hoście Proxmox:  PYTHONPATH=<pexpect> python3 test_wizard.py <katalog> <folder-muzyki> <podfolder> <hasło> [folder-na-wgrane]
Folder na wgrane leży poza folderem z muzyką; bez niego menu 7 jest pominięte.
Tworzy NOWY kontener (pierwsze wolne ID) i drukuje "WIZARD_CTID=<id>". Usunięcie CT należy do wywołującego.
"""
import os
import re
import subprocess
import sys
import time

import pexpect

DIR, MUSIC, SUBDIR, PW = sys.argv[1:5]
UPLOADS = sys.argv[5] if len(sys.argv) > 5 else ""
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


def upload_folder(folder, end):
    """Menu 7 aż do wybrania folderu; `end`: czym ma się skończyć."""
    c = spawn()
    step(c, "Co zrobi", DOWN * 6 + ENTER, "menu: 7 = folder na wgrane utwory")
    pick_ct(c)
    step(c, "Folder na wgrane", DOWN + ENTER, "[WPISZ]")
    step(c, "Pełna ścieżka", BKSP * 5 + folder + ENTER, f"wpisano {folder}")
    step(c, "Bie..cy folder: " + re.escape(folder), ENTER, "[WYBIERZ]")
    if end == "restart":
        step(c, "restartu", ENTER, "potwierdzenie restartu: Tak")
        end = "zaznacz"
    c.expect(end, timeout=180)
    text = c.before + c.after
    c.expect(pexpect.EOF, timeout=30)
    text += c.before
    c.close()
    return c.exitstatus, text


if UPLOADS:
    print("== Menu 7: folder na wgrane utwory")
    code, text = upload_folder(MUSIC, "Wybierz miejsce poza nim")
    assert code == 1 and not os.path.exists(f"{MUSIC}/melodex-wgrane"), "folder z muzyką przyjęty"
    print("  ✔ folder z muzyką odrzucony, nic w nim nie powstało", flush=True)
    code, text = upload_folder(UPLOADS, "restart")
    assert code == 0 and "/mnt/melodex-wgrane" in text, (code, text[-500:])
    inside = subprocess.run(["pct", "exec", ctid, "--", "runuser", "-u", "melodex", "--", "sh", "-c", "cd /mnt/melodex-wgrane && touch a && ln a b && rm a b"])
    assert inside.returncode == 0, "melodex nie zapisze w /mnt/melodex-wgrane"
    print("  ✔ podfolder zamontowany, melodex w nim zapisuje (kod 0)", flush=True)
