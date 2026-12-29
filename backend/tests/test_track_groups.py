"""Utwory tylko dla grup kont: widzą je członkowie i administrator, a żadna zmiana (usunięta grupa, wypisane konto, nowy plik, premiera) nie pokazuje ich reszcie."""
from __future__ import annotations

import pytest

from melodex import db, visibility
from test_accounts import admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import by_title, client, library, tracks  # noqa: F401 — fixtures
from test_helpers import KASIA
from test_share import EWA
from test_visibility import SECRET, SET, add_file, everywhere, later, run, scan, set_to, shop, words_in  # noqa: F401 — fixtures

G = "/api/settings/groups"
NAME = "Zażółć Przyjaciele"   # tej nazwy klient nie może zobaczyć nigdzie


def new_group(c, name=NAME, **rules) -> int:
    r = c.post(G, json={"name": name, **rules})
    assert r.status_code == 201, r.text
    return r.json()["items"][-1]["id"]


def put_in(c, user, group):
    r = c.patch(f"/api/users/{user.user['id']}", json={"group_id": group})
    assert r.status_code == 200, r.text


def sees(c, t) -> bool:
    code, found = c.get(f"/api/tracks/{t}").status_code, t in [x["id"] for x in tracks(c, limit=500)["items"]]
    assert found == (code == 200)
    return found


@pytest.fixture()
def group(shop):
    return new_group(shop, can_download=True)


@pytest.fixture()
def member(shop, group):
    c = make_user(shop, KASIA)
    put_in(shop, c, group)
    return c


def test_member_has_it_everywhere_and_nobody_else(shop, everywhere, group, member):
    t, stranger = shop.secret, everywhere
    assert set_to(shop, [t], "groups", groups=[group]) == {"changed": 1, "premiere": None} and set_to(shop, [t], "groups", groups=[group])["changed"] == 0
    assert [sees(c, t) for c in (member, stranger, other(shop), shop)] == [True, False, False, True]
    for url in ("/api/tracks?q=skarbiec", "/api/tracks?q=sezamowe", "/api/genres", "/api/artists", f"/api/packs/{stranger.pack}", f"/api/shared/{stranger.token}", "/api/home", f"/u/{t}"):
        assert words_in(member.get(url).content) and not words_in(stranger.get(url).content), url
    assert member.get(f"/api/tracks/{t}/download").status_code == 200 and stranger.get(f"/api/tracks/{t}/download").status_code == 404
    assert member.put(f"/api/me/favorites/{t}").status_code == 204 and member.post(f"/api/tracks/{t}/play").status_code == 204
    assert stranger.get(f"/api/lists/{stranger.list['id']}").json()["unavailable"] == 1


def test_member_does_not_learn_whose_it_is(shop, group, member):
    t, second = shop.secret, new_group(shop, "Zażółć Drudzy")
    set_to(shop, [t], "groups", groups=[second, group])
    assert shop.get(f"/api/tracks/{t}").json()["groups"] == [{"id": group, "name": NAME}, {"id": second, "name": "Zażółć Drudzy"}]
    for url in (f"/api/tracks/{t}", "/api/tracks", "/api/home", "/api/auth/me", "/api/me/library"):
        r = member.get(url)
        assert r.status_code == 200 and "Zażółć" not in r.text and "groups" not in str(r.json().get("items", r.json())), url
    assert member.get(SET).status_code == 403


def test_account_changes_group(shop, everywhere, group, member):
    """Wejście do grupy i wyjście z niej działa od następnego żądania, także na liście, której wynik jest trzymany w pamięci."""
    ola, t = everywhere, shop.secret
    other_group = new_group(shop, "Inni", can_download=True)
    set_to(shop, [t], "groups", groups=[group])
    live = lambda: t in {i["track"]["id"] for i in ola.get(f"/api/lists/{ola.live['id']}").json()["items"]}  # noqa: E731
    assert not sees(ola, t) and not live()
    for where, expected in ((group, True), (other_group, False), (group, True), (None, False)):
        put_in(shop, ola, where)
        assert sees(ola, t) == live() == expected
    assert sees(member, t)


def test_deleted_group_hides_its_tracks(shop, group, member):
    """Najgorszy możliwy błąd: usunięcie grupy pokazuje jej utwory wszystkim. Dotyczy to też utworu z premierą i takiego, którego pliku akurat nie ma."""
    (a, b, c, *_), t, away = shop.rest, shop.secret, shop.path.with_suffix(".schowany")
    second = new_group(shop, "Drudzy")
    set_to(shop, [a, t], "groups", groups=[group])
    set_to(shop, [b], "groups", groups=[group, second])
    set_to(shop, [c], "premiere", later(hours=2), groups=[group])
    shop.path.rename(away)
    scan(shop)
    assert [g["tracks"] for g in shop.get(G).json()["items"]] == [3, 1]
    assert shop.delete(f"{G}/{group}").status_code == 204
    away.rename(shop.path)
    scan(shop)
    run(shop, "UPDATE hidden_tracks SET until = '2026-01-01T00:00:00Z' WHERE until IS NOT NULL")
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert visibility.publish_due(conn) == 0
    for who in (member, other(shop)):
        assert not any(sees(who, i) for i in (a, b, c, t))
    assert [shop.get(f"/api/tracks/{i}").json().get("hidden") for i in (a, c, t)] == [{"premiere": None, "waiting": False}] * 3
    assert [g["name"] for g in shop.get(f"/api/tracks/{b}").json()["groups"]] == ["Drudzy"]
    put_in(shop, member, second)
    assert sees(member, b)
    assert query(shop, "SELECT COUNT(*) FROM track_groups WHERE group_id = ?", group)[0][0] == 0


def test_premiere_for_a_group(shop, group, member):
    t, at, guest = shop.secret, later(hours=2), other(shop)
    assert set_to(shop, [t], "premiere", at, groups=[group]) == {"changed": 1, "premiere": at}
    look = shop.get(f"/api/tracks/{t}").json()
    assert (look["hidden"]["premiere"], look["groups"][0]["id"]) == (at, group) and not sees(member, t) and not sees(guest, t)
    run(shop, "UPDATE hidden_tracks SET until = ?", later(minutes=-1))
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        assert visibility.publish_due(conn) == 1
    assert sees(member, t) and not sees(guest, t)
    assert set_to(shop, [t], "premiere", at)["changed"] == 1 and "groups" not in shop.get(f"/api/tracks/{t}").json()    # premiera bez grup jest dla wszystkich
    set_to(shop, [t], "groups", groups=[group])
    assert set_to(shop, [t], "hidden")["changed"] == 1 and not sees(member, t)
    assert set_to(shop, [t], "visible")["changed"] == 1 and sees(member, t) and sees(guest, t)


def test_news_only_for_those_who_did_not_know_it(shop, group):
    old, new = shop.secret, shop.rest[0]
    run(shop, "UPDATE tracks SET added_at = '2026-01-01T00:00:00Z' WHERE id = ?", old)
    run(shop, "UPDATE tracks SET added_at = ? WHERE id = ?", later(hours=-5), new)
    set_to(shop, [old, new], "groups", groups=[group])
    run(shop, "UPDATE tracks SET added_at = '2026-02-01T00:00:00Z' WHERE id = ?", new)      # od tamtej pory minęło dużo czasu
    set_to(shop, [new], "hidden")
    set_to(shop, [new], "groups", groups=[group])
    run(shop, "UPDATE tracks SET added_at = '2026-02-01T00:00:00Z' WHERE id = ?", new)
    assert set_to(shop, [old, new], "visible")["changed"] == 2 and set_to(shop, [old, new], "visible")["changed"] == 0
    added = [shop.get(f"/api/tracks/{i}").json()["added_at"] for i in (old, new)]
    assert added[0] == "2026-01-01T00:00:00Z" and added[1] >= later(minutes=-1)


@pytest.mark.parametrize("scan_between", [False, True])
def test_better_file_stays_in_the_group(shop, group, member, scan_between):
    set_to(shop, [shop.secret], "groups", groups=[group])
    shop.path.unlink()
    if scan_between:
        scan(shop)
    add_file(shop, "skarbiec-master.mp3", **{**SECRET, "title": "Skarbiec Zaklęty (Master)"})
    add_file(shop, "cudzy.mp3", title=SECRET["title"], artist="Zupełnie Kto Inny")
    scan(shop)
    new, foreign = by_title(shop, "Skarbiec Zaklęty (Master)"), next(t for t in tracks(shop, q="skarbiec", limit=50)["items"] if t["artist"] == "Zupełnie Kto Inny")
    assert new["groups"][0]["id"] == group and "hidden" not in new and "groups" not in foreign
    assert sees(member, new["id"]) and not sees(other(shop), new["id"]) and sees(other(shop), foreign["id"])


def test_new_files_wait_also_in_a_group(shop, group, member):
    set_to(shop, [shop.secret], "groups", groups=[group])
    shop.put(SET, json={"hide_new": True})
    add_file(shop, "skarbiec-2.mp3", **{**SECRET, "title": "Skarbiec Zaklęty (Remix)"})
    scan(shop)
    new = by_title(shop, "Skarbiec Zaklęty (Remix)")
    assert new["hidden"]["waiting"] and new["groups"][0]["id"] == group and not sees(member, new["id"])


def test_cover_is_not_kept_by_a_proxy(shop, group, member):
    t = next(x["id"] for x in tracks(shop, limit=500)["items"] if x["has_cover"])
    url = shop.get(f"/api/tracks/{t}").json()["cover_url"]
    assert "public" in member.get(url).headers["cache-control"]
    set_to(shop, [t], "groups", groups=[group])
    for u in (url, f"/api/tracks/{t}/waveform"):
        assert member.get(u).headers["cache-control"] == "private, no-store", u
    assert other(shop).get(url).status_code == 404


def test_preview_example_and_merged_copies(shop, group, member):
    look = lambda: shop.get("/api/settings/link-preview").json()["example"]["id"]  # noqa: E731
    first = look()
    set_to(shop, [first], "groups", groups=[group])
    assert look() != first
    keep, copy = [i for i in (shop.secret, *shop.rest) if i != first][:2]
    assert shop.post("/api/settings/merges", json={"keep": keep, "copies": [copy]}).status_code in (200, 201, 204)
    listed = lambda c: copy in [x["id"] for x in tracks(c, limit=500)["items"]]  # noqa: E731 — link do kopii otwiera utwór główny, więc liczy się lista
    assert not listed(member) and not listed(shop) and sees(member, first) and not sees(other(shop), first)
    assert set_to(shop, [first], "visible")["changed"] == 1 and sees(other(shop), first) and not listed(other(shop))


def test_answer_reaches_only_members(shop, group, member):
    """Odpowiedź na zgłoszenie wskazuje utwór dla grupy: członek dostaje ją od razu, pozostali dalej czekają."""
    ewa = make_user(shop, EWA)
    rid = ewa.post("/api/requests", json={"title": SECRET["title"], "artist": SECRET["artist"]}).json()["id"]
    assert member.put(f"/api/requests/{rid}/vote").status_code == 204
    set_to(shop, [shop.secret], "groups", groups=[group])
    assert shop.patch(f"/api/requests/{rid}", json={"status": "added", "track_id": shop.secret, "reply": "Już jest!"}).status_code == 204
    status = lambda c: c.get("/api/me/requests").json()["items"][0]["status"]  # noqa: E731
    assert (status(member), status(ewa), me(member)["news"]["requests"], me(ewa)["news"]["requests"]) == ("added", "talks", 1, 0)
    assert shop.get("/api/requests").json()["items"][0]["track"]["groups"] == [{"id": group, "name": NAME}]
    set_to(shop, [shop.secret], "visible")
    assert (status(ewa), me(ewa)["news"]["requests"]) == ("added", 1)


def test_settings_list_with_groups(shop, group):
    second, ids = new_group(shop, "Drudzy"), [shop.secret, *shop.rest][:4]
    set_to(shop, ids[:1], "hidden")
    set_to(shop, ids[1:2], "premiere", later(days=2), groups=[group])
    set_to(shop, ids[2:3], "groups", groups=[group])
    set_to(shop, ids[3:4], "groups", groups=[group, second])
    d = shop.get(SET).json()
    assert (d["total"], d["planned"], d["limited"], d["items"][0]["id"]) == (4, 1, 2, ids[1])
    d = shop.get(SET, params={"group": second}).json()
    assert (d["total"], d["limited"], [x["id"] for x in d["items"]]) == (1, 1, [ids[3]])
    assert shop.get(SET, params={"group": group, "limit": 2, "offset": 2}).json()["total"] == 3 and [g["tracks"] for g in shop.get(G).json()["items"]] == [3, 1]


def test_wrong_requests(shop, group):
    t = shop.secret
    for body in ({"state": "groups"}, {"state": "groups", "groups": []}, {"state": "groups", "groups": ["x"]}, {"state": "visible", "groups": [group]}, {"state": "hidden", "groups": [group]},
                 {"state": "groups", "groups": [0]}, {"state": "groups", "groups": list(range(1, 102))}):
        assert shop.post("/api/visibility", json={"ids": [t], **body}).status_code == 422, body
    set_to(shop, [t], "hidden")
    for body in ({"state": "groups", "groups": [group, 9999]}, {"state": "premiere", "at": later(days=1), "groups": [9999]}):
        r = shop.post("/api/visibility", json={"ids": [t], **body})
        assert r.status_code == 409 and "grupy" in r.json()["detail"], body
    assert shop.post("/api/visibility", json={"ids": [t, 99999], "state": "groups", "groups": [group]}).status_code == 409
    assert shop.get(f"/api/tracks/{t}").json()["hidden"] == {"premiere": None, "waiting": False} and query(shop, "SELECT COUNT(*) FROM track_groups")[0][0] == 0


def test_view_follows_the_given_account(shop, group, member):
    """Jedna funkcja ustala, co widzi dane konto. Można ją wołać kolejno dla różnych kont na tym samym połączeniu, a w razie wątpliwości ukrywa."""
    set_to(shop, [shop.secret], "groups", groups=[group])
    n = len(shop.rest)
    with db.closing(db.connect(shop.app_settings.db_path)) as conn:
        row = lambda **w: conn.execute("SELECT * FROM users WHERE " + " AND ".join(f"{k} = ?" for k in w), tuple(w.values())).fetchone()  # noqa: E731
        for account, expected in ((None, n), (row(id=member.user["id"]), n + 1), (None, n), (visibility.ADMIN, n + 1), (row(role="admin"), n + 1), (None, n)):
            visibility.only_visible(conn, account)
            assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == expected
            assert bool(visibility.groups_of(conn, [shop.secret])) == (account is visibility.ADMIN or bool(account and account["role"] == "admin"))
