"""Wersje bez perkusji i bez basu: dodatek, który domyślnie jest wyłączony i nie zmienia rozdzielania na wokal i podkład."""
from __future__ import annotations

from urllib.parse import unquote

from test_accounts import me
from test_api import library, login  # noqa: F401 — fixture library
from test_stems import AUDIO, Handler, client, env, first  # noqa: F401 — fixture client


def switch(c, on: bool):
    return c.put("/api/settings/processing", json={"features": {"instruments": on}}).json()["features"]["instruments"]


def test_off_by_default_then_whole_cycle(client):  # noqa: F811
    t = first(client)
    url = f"/api/tracks/{t['id']}/instruments"
    login(client)
    assert client.get("/api/settings/processing").json()["features"]["instruments"] is False and "instruments" not in me(client)["features"]
    assert client.get(url).status_code == client.post(url).status_code == client.get(f"{url}/no_bass/stream").status_code == 404
    client.post(f"/api/tracks/{t['id']}/stems")
    Handler.state["ready"] = True
    before = client.get(f"/api/tracks/{t['id']}/stems").json()

    assert switch(client, True) is True and "instruments" in me(client)["features"]
    assert Handler.state["models"] == ["/models/scformer"]      # włączenie od razu pobiera model
    d = client.get(url).json()
    assert d["status"] == "none" and d["worker"] == {"state": "outdated"} and d["can_order"] is True
    r = client.post(url)
    assert r.status_code == 409 and "Zaktualizuj" in r.json()["detail"]     # stary kontener nie zna tego adresu
    Handler.state["status"] = {"instruments": False, "models": [{"id": "scformer", "download": {"active": True, "progress": 0.4, "error": None}}]}
    assert client.get(url).json()["worker"] == {"state": "downloading", "download": 0.4}
    Handler.state["status"]["models"][0]["download"] = None
    assert client.get(url).json()["worker"]["state"] == "model"

    Handler.state.update(instruments={}, status={"instruments": True}, ready=False)
    assert client.get(url).json()["worker"] == {"state": "ready"}
    assert client.post(url).status_code == 202 and "title=" in Handler.state["query"] and client.get(url).json()["status"] == "queued"
    Handler.state["ready"] = True
    d = client.get(url).json()
    assert [(v["id"], v["label"]) for v in d["versions"]] == [("no_drums", "Bez perkusji"), ("no_bass", "Bez basu")]
    assert client.get(d["versions"][1]["stream_url"]).content == AUDIO and Handler.state["served"] == "instruments/no_bass"
    part = client.get(d["versions"][0]["stream_url"], headers={"Range": "bytes=5-9"})
    assert part.status_code == 206 and part.content == AUDIO[5:10]
    file = client.get(d["versions"][0]["download_url"])
    assert file.status_code == 200 and "(bez perkusji).mp3" in unquote(file.headers["content-disposition"])
    assert client.get(f"{url}/vocals/stream").status_code == client.get(f"/api/tracks/{t['id']}/stems/no_bass/stream").status_code == 404
    assert client.get(f"/api/tracks/{t['id']}/stems").json() == before      # wokal i podkład bez zmian
    assert switch(client, False) is False and client.get(url).status_code == 404


def test_without_container(env):  # noqa: F811
    c, _ = env
    login(c)
    assert switch(c, True) is True      # brak kontenera nie blokuje włączenia
    d = c.get(f"/api/tracks/{first(c)['id']}/instruments").json()
    assert d["worker"] == {"state": "offline"} and d["versions"] == [] and c.post(f"/api/tracks/{first(c)['id']}/instruments").status_code == 503
