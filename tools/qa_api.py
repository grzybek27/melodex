"""Test świeżej instalacji przez API: konto, odtwarzanie, blokady gościa, tonacja, a z "stems" też separacja i tekst.

Tylko na jednorazowym kontenerze z dokładnie trzema utworami i bez konta administratora.

    MELODEX_ADMIN_PASSWORD=... python3 tools/qa_api.py http://ADRES:8080 [stems]
"""
import http.cookiejar, json, os, sys, time, urllib.error, urllib.request
H = sys.argv[1]; PW = os.environ["MELODEX_ADMIN_PASSWORD"]
adm = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())); guest = urllib.request.build_opener()
def q(m, p, b=None, o=None, raw=False):
    r = urllib.request.Request(H + p, method=m, data=json.dumps(b).encode() if b is not None else None, headers={"Content-Type": "application/json"})
    try:
        with (o or adm).open(r, timeout=60) as x: c, d = x.status, x.read()
    except urllib.error.HTTPError as e: c, d = e.code, e.read()
    if raw: return c, d
    try: return c, json.loads(d)
    except ValueError: return c, d
bad = 0
def ok(c, t):
    global bad; bad += not c; print("OK  " if c else "BLAD", t, flush=True)
def wait(p, field, limit):
    t0 = time.time()
    while time.time() - t0 < limit:
        c, j = q("GET", p)
        if j.get("status") not in ("queued", "processing"): break
        time.sleep(3)
    return j, time.time() - t0
c, j = q("GET", "/api/health"); ok(c == 200, f"health {j}")
c, j = q("POST", "/api/auth/setup", {"email": "e2e@example.com", "password": PW, "name": "E2E"}); ok(c == 201, f"konto administratora haslem z instalatora: {c}")
if c != 201: sys.exit("STOP: to nie jest swieza instalacja albo haslo jest inne")
c, j = q("GET", "/api/auth/me"); ok(j["access"] == "full", "administrator ma pelny dostep")
for _ in range(30):
    T = q("GET", "/api/tracks")[1]["items"]
    if len(T) == 3: break
    time.sleep(1)
ok(len(T) == 3, f"utwory: {len(T)}")
t = min(T, key=lambda x: x["duration"] or 1e9); I = t["id"]; print("    utwor", t["title"], t["duration"])
c, d = q("GET", f"/api/tracks/{I}/stream", raw=True); full = len(d); ok(c == 200 and full > 2e6, f"pelny strumien {full} B")
c, _ = q("GET", f"/api/tracks/{I}/download", o=guest, raw=True); ok(c in (401, 403), f"gosc nie pobiera: {c}")
c, _ = q("GET", f"/api/tracks/{I}/lyrics", o=guest); ok(c in (401, 403), f"gosc nie widzi tekstu: {c}")
c, j = q("POST", f"/api/tracks/{I}/pitch", {"semitones": 2}); 
for _ in range(60):
    j = q("GET", f"/api/tracks/{I}/pitch/2")[1]
    if j["status"] in ("ready", "error"): break
    time.sleep(1)
c, d = q("GET", f"/api/tracks/{I}/pitch/2/download", raw=True); ok(c == 200 and len(d) > 1e6, f"tonacja +2: {j['status']}, {len(d)} B")
if "stems" in sys.argv:
    c, j = q("GET", "/api/settings/stems"); ok(j["state"] == "online", f"separacja {j['state']}, wersja {(j['worker'] or {}).get('version')}")
    c, j = q("GET", "/api/settings/lyrics"); ok(j["ready"], f"teksty gotowe: {j}")
    c, j = q("POST", f"/api/tracks/{I}/stems"); ok(c in (200, 202), f"separacja zlecona {c}")
    j, s = wait(f"/api/tracks/{I}/stems", 0, 2400); ok(j["status"] == "ready" and len(j["stems"]) == 2, f"separacja {j['status']} po {s:.0f} s, blad={j['error']}")
    for x in j["stems"]:
        c, d = q("GET", x["download_url"], raw=True); ok(c == 200 and len(d) == x["size"] and d[:4] == b"fLaC", f"  {x['label']}: {len(d)} B FLAC")
    c, j = q("POST", f"/api/tracks/{I}/lyrics"); ok(c == 202, f"tekst zlecony {c}")
    j, s = wait(f"/api/tracks/{I}/lyrics", 0, 1500); l = j["lyrics"]; ok(j["status"] == "none" and l, f"tekst: {j['status']} po {s:.0f} s, linijek {len(l['lines']) if l else 0}")
print("WYNIK", "OK" if not bad else f"BLEDOW {bad}")
sys.exit(bool(bad))
