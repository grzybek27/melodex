"""Strona do odsłuchu i oceny refrenów wybranych przez Melodex. Uruchamiać na hoście Proxmox.

    python3 tools/probki_refrenu.py CTID KATALOG

Powstałe pliki zawierają muzykę z biblioteki: nie publikować i nie dodawać do repozytorium.
"""
import json, os, pathlib, subprocess, sys, time, urllib.request
CT,O=sys.argv[1:3]
H="http://"+subprocess.run(f"pct exec {CT} -- hostname -I",shell=True,capture_output=True,text=True).stdout.split()[0]+":8080"
os.makedirs(O,exist_ok=True)
def g(p):
    with urllib.request.urlopen(H+p,timeout=60) as r: return r.status, r.read()
T=json.loads(g("/api/tracks?limit=50")[1])["items"]; res=[]
for t in T:
    t0=time.time()
    while time.time()-t0<200:
        s,d=g(f"/api/tracks/{t['id']}/demo")
        if s==200: break
        time.sleep(1)
    i=json.loads(g(f"/api/tracks/{t['id']}/demo/info")[1]); w=json.loads(g(f"/api/tracks/{t['id']}/waveform")[1])["peaks"]
    open(f"{O}/demo{t['id']}.mp3","wb").write(d)
    c=subprocess.run(["pct","exec",CT,"--","python3","-c",f"import sqlite3;c=sqlite3.connect('file:/opt/melodex/data/melodex.db?mode=ro',uri=True);print(c.execute('select chorus from track_demos where track_id=?',({t['id']},)).fetchone()[0]);print(c.execute('select path from tracks where id=?',({t['id']},)).fetchone()[0])"],capture_output=True,text=True).stdout.split("\n")
    subprocess.run(["pct","exec",CT,"--","ffmpeg","-v","error","-y","-i",c[1],"-map","0:a","-map_metadata","-1","-ac","1","-b:a","64k",f"/tmp/f{t['id']}.mp3"],check=True)
    subprocess.run(["pct","pull",CT,f"/tmp/f{t['id']}.mp3",f"{O}/caly{t['id']}.mp3"],check=True)
    res.append(dict(id=t["id"],artist=t["artist"],title=t["title"],duration=t["duration"],chorus=float(c[0]),peaks=[round(x,2) for x in w],**{k:i[k] for k in("start","source","confidence")},len=i["duration"]))
    r=res[-1]; print(f"{r['artist'][:22]:22} {r['title'][:30]:30} dl={r['duration']:.0f} start={r['start']:.1f} refren={r['chorus']:.1f} pewn={r['confidence']} {r['source']} {time.time()-t0:.0f}s",flush=True)
json.dump(res,open(O+"/dane.json","w",encoding="utf-8"),ensure_ascii=False)
strona=pathlib.Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
dane=json.dumps(res,ensure_ascii=False).replace("<","\\u003c")
pathlib.Path(O,"probki.html").write_text(strona.replace("/*DANE*/",dane),encoding="utf-8")
