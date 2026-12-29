"""Strona główna: kolejność sekcji, półka z listy administratora i ogłoszenie, z podziałem na odbiorców."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from melodex import db, home
from test_accounts import admin, make_user, me, other  # noqa: F401 — fixtures
from test_api import client, library, tracks  # noqa: F401 — fixtures
from test_panel import EWA

URL, NOTICE = "/api/settings/home", "/api/settings/notice"
DEFAULT = ["featured", "new", "recent", "foryou", "label", "collection", "genre", "decade"]


def shop(c) -> dict:
    r = c.get("/api/home")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store", r.text
    return r.json()


def layout(*on, **more) -> dict:
    rest = [s for s in home.SECTIONS if s not in on]
    return {"sections": [{"id": s, "on": True} for s in on] + [{"id": s, "on": False} for s in rest], **more}


def new_list(c, name, ids) -> int:
    i = c.post("/api/lists", json={"name": name}).json()["id"]
    assert c.post(f"/api/lists/{i}/items", json={"track_ids": ids}).status_code == 200
    return i


def test_default_looks_like_before(admin):
    assert shop(other(admin)) == {"sections": DEFAULT, "picked": None, "packs": None, "notice": None, "hint": False}
    s = admin.get(URL).json()
    assert [x["id"] for x in s["sections"]] == list(home.SECTIONS) and s["notice"] is None and s["title"] == home.TITLE


def test_order_and_hidden_sections(admin):
    r = admin.put(URL, json=layout("genre", "popular", "new"))
    assert r.status_code == 200, r.text
    assert shop(other(admin))["sections"] == ["genre", "popular", "new"]
    for bad in ({"sections": [{"id": "genre", "on": True}]}, {"sections": layout("new")["sections"] + [{"id": "new", "on": True}]},
                {"sections": [{"id": "obca", "on": True}, *layout("new")["sections"][1:]]}):
        assert admin.put(URL, json=bad).status_code == 422
    assert shop(admin)["sections"] == ["genre", "popular", "new"]


def test_section_added_by_newer_version_goes_last(admin):
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        db.set_setting(conn, "home", {"sections": [{"id": "decade", "on": True}, {"id": "usunieta", "on": True}, {"id": "new", "on": False}]})
        got = home.load(conn)["sections"]
    assert got[:3] == [{"id": "decade", "on": True}, {"id": "new", "on": False}, {"id": "featured", "on": True}] and len(got) == len(home.SECTIONS)


def test_picked_shelf(admin):
    ids = [t["id"] for t in tracks(admin)["items"]][:3]
    mine = new_list(admin, "Prywatna nazwa", ids[::-1])
    assert admin.put(URL, json=layout("picked", "new")).status_code == 422   # włączona bez listy
    assert admin.put(URL, json=layout("picked", "new", list_id=mine, title=" Hity\u202e tygodnia ")).status_code == 200
    guest = other(admin)
    p = shop(guest)["picked"]
    assert p["title"] == "Hity tygodnia" and [t["id"] for t in p["items"]] == ids[::-1] and p["href"] is None
    assert "Prywatna nazwa" not in guest.get("/api/home").text and "path" not in p["items"][0]
    admin.patch(f"/api/lists/{mine}/share", json={"visibility": "public"})
    href = shop(guest)["picked"]["href"]
    assert guest.get("/api/shared/" + href.removeprefix("#/shared/")).status_code == 200
    admin.patch(f"/api/lists/{mine}/share", json={"visibility": "link"})     # adres listy „z linkiem” zna tylko ten, kto go dostał
    assert shop(guest)["picked"]["href"] is None
    admin.put(URL, json=layout("new", list_id=mine))
    assert shop(guest)["picked"] is None                                      # ukryta sekcja nie wysyła utworów
    admin.put(URL, json=layout("picked", list_id=mine))
    assert admin.delete(f"/api/lists/{mine}").status_code == 200
    assert shop(guest)["picked"] is None and admin.get(URL).json()["list_id"] is None


def test_other_peoples_lists_stay_private(admin):
    ola = make_user(admin)
    ids = [t["id"] for t in tracks(admin)["items"]][:2]
    hers = new_list(ola, "Tajna lista Oli", ids)
    assert admin.put(URL, json=layout("picked", list_id=hers)).status_code == 422
    assert "Tajna" not in admin.get(URL).text and shop(other(admin))["picked"] is None
    # Drugi administrator może zostawić listę wybraną przez pierwszego.
    ewa = make_user(admin, EWA, role="admin")
    mine = new_list(admin, "Od Anny", ids)
    assert ewa.put(URL, json=layout("picked", list_id=mine)).status_code == 422
    assert admin.put(URL, json=layout("picked", list_id=mine)).status_code == 200
    assert ewa.put(URL, json=layout("picked", "new", list_id=mine)).status_code == 200
    assert {"id": mine, "name": "Od Anny", "count": 2} in ewa.get(URL).json()["lists"]


def test_notice_audience(admin):
    ola, ewa, guest = make_user(admin), make_user(admin, EWA, can_download=True), other(admin)
    people = {"guest": guest, "limited": ola, "full": ewa, "admin": admin}
    for audience, sees in {"all": set(people), "guests": {"guest"}, "users": {"limited", "full", "admin"}, "limited": {"limited"}}.items():
        assert admin.put(NOTICE, json={"text": "Promocja", "audience": audience}).status_code == 200
        assert {k for k, c in people.items() if shop(c)["notice"]} == sees, audience
    assert "audience" not in shop(ola)["notice"]


def test_notice_changes_and_ends(admin, monkeypatch):
    today = date.today()
    body = {"text": "Przerwa\r\nw sobotę", "kind": "important", "link": "#/lists", "label": "Zobacz", "until": today.isoformat()}
    s = admin.put(NOTICE, json=body).json()
    first = shop(admin)["notice"]
    assert first == {"id": first["id"], "text": "Przerwa\nw sobotę", "kind": "important", "link": "#/lists", "label": "Zobacz"} and s["notice_active"] is True
    admin.put(NOTICE, json={**body, "until": (today + timedelta(days=3)).isoformat()})
    assert shop(admin)["notice"]["id"] == first["id"]                          # sam termin nie otwiera zamkniętego od nowa
    admin.put(NOTICE, json={**body, "text": "Inna treść"})
    assert shop(admin)["notice"]["id"] != first["id"]

    class Later(date):
        @classmethod
        def today(cls):
            return cls.fromordinal(today.toordinal() + 1)
    monkeypatch.setattr(home, "date", Later)
    s = admin.get(URL).json()
    assert shop(admin)["notice"] is None and s["notice"]["text"] == "Inna treść" and s["notice_active"] is False
    assert admin.delete(NOTICE).json()["notice"] is None


@pytest.mark.parametrize("change", [
    {"text": "  \u200b "}, {"text": "x" * 301}, {"link": "javascript:alert(1)"}, {"link": "//zly.pl"}, {"link": "https://"}, {"link": "https://a.pl/ b"},
    {"link": "data:text/html,x"}, {"label": "x" * 31}, {"until": "2020-01-01"}, {"until": "jutro"}, {"kind": "inny"}, {"audience": "ola"}, {"obce": 1}])
def test_bad_notice(admin, change):
    assert admin.put(NOTICE, json={"text": "Dobra treść", **change}).status_code == 422
    assert shop(admin)["notice"] is None


def test_layout_and_notice_do_not_overwrite_each_other(admin):
    admin.put(NOTICE, json={"text": "Zostaje"})
    admin.put(URL, json=layout("genre"))
    assert shop(admin)["notice"]["text"] == "Zostaje"
    admin.put(NOTICE, json={"text": "Nowe"})
    assert shop(admin)["sections"] == ["genre"]


# ---------- strona utworu ----------
TRACK_PAGE = "/api/settings/track-page"


def track_page(*order, off=()) -> list[dict]:
    return [{"id": key, "on": key not in off} for key in order or home.TRACK_SECTIONS]


def test_track_page_order_and_hidden_sections(admin):
    tid = tracks(admin)["items"][0]["id"]
    sections = lambda c: c.get(f"/api/tracks/{tid}").json()["sections"]  # noqa: E731
    default, guest = list(home.TRACK_SECTIONS), other(admin)
    assert admin.get(TRACK_PAGE).json() == {"sections": track_page(), "default": track_page()} and sections(guest) == default
    mine = track_page("comments", *default[:-1], off=("artist", "lyrics"))
    r = admin.put(TRACK_PAGE, json={"sections": mine})
    assert r.status_code == 200 and r.json() == {"sections": mine, "default": track_page()} == admin.get(TRACK_PAGE).json()
    shown = [s for s in ("comments", *default[:-1]) if s not in ("artist", "lyrics")]
    assert sections(guest) == shown == sections(admin)   # ukryta sekcja znika wszystkim, także administratorowi
    for bad in (mine[1:], [*mine, {"id": "pitch", "on": True}], [{"id": "obca", "on": True}, *mine[1:]], [], default, [{"id": "comments", "on": "tak"}, *mine[1:]]):
        assert admin.put(TRACK_PAGE, json={"sections": bad}).status_code == 422
    assert guest.put(TRACK_PAGE, json={"sections": track_page()}).status_code == 401 and make_user(admin, EWA).put(TRACK_PAGE, json={"sections": track_page()}).status_code == 403
    assert sections(guest) == shown
    assert "sections" not in tracks(admin)["items"][0]   # tylko na stronie utworu
    assert admin.put(TRACK_PAGE, json={"sections": track_page(off=default)}).status_code == 200 and sections(guest) == []


def test_track_page_saved_by_older_version(admin):
    default = list(home.TRACK_SECTIONS)
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        db.set_setting(conn, home.TRACK_SETTING, ["comments", "usunieta", "pitch", *[s for s in default if s not in ("comments", "pitch", "arrange", "stems", "listen")]])
        got = home.track_sections(conn)
        assert got[:5] == ["listen", "comments", "pitch", "arrange", "stems"] and sorted(got) == sorted(default)   # nowe sekcje są widoczne, na swoich miejscach
        assert admin.put(TRACK_PAGE, json={"sections": track_page(*got, off=("pitch",))}).status_code == 200
        assert db.get_setting(conn, home.TRACK_SETTING, None) == got   # sama kolejność, więc odczyta ją też wersja bez ukrywania


def test_guest_is_not_bound_by_a_switch_in_a_hidden_section(admin):
    guest, ewa = other(admin), make_user(admin, EWA)
    has_clean = lambda c: "clean" in me(c)["features"]  # noqa: E731
    assert has_clean(guest) and has_clean(ewa) and has_clean(admin)
    admin.put(TRACK_PAGE, json={"sections": track_page(off=("clean",))})
    assert not has_clean(guest) and has_clean(ewa) and has_clean(admin)   # konto ma ten sam przełącznik w swoich ustawieniach
    admin.put(TRACK_PAGE, json={"sections": track_page()})
    assert has_clean(guest)
