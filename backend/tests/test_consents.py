"""Zgody na regulamin: wersje treści, zakładanie konta, ponowna zgoda po zmianie, dowód po usunięciu strony."""
from __future__ import annotations

from melodex import accounts, db
from test_accounts import OLA, admin, make_user, me, other, query  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures

SET, MINE = "/api/settings/pages", "/api/me/consents"
EWA = {"email": "ewa@example.com", "name": "Ewa", "password": "haslo-ewy"}


def save(c, page=None, body="Treść pierwsza", **more) -> dict:
    d = {"title": "Regulamin", "slug": "regulamin", "body": body, "visible": True, "consent": True, **more}
    r = c.put(f"{SET}/{page['id']}", json=d) if page else c.post(SET, json=d)
    assert r.status_code in (200, 201), r.text
    return r.json()["page"]


def accept(c, *pairs):
    return c.post(MINE, json={"accepted": [{"id": i, "version": v} for i, v in pairs]})


def sign_up(c, who, *pairs):
    return c.post("/api/auth/register", json={**who, "accepted": [{"id": i, "version": v} for i, v in pairs]})


def test_new_account_must_accept(admin):
    p, guest = save(admin), other(admin)
    assert guest.get("/api/pages").json()["consents"] == [{"id": p["id"], "slug": "regulamin", "title": "Regulamin", "version": 1}]
    for wrong in ((), ((p["id"], 2),), ((99, 1),)):
        assert sign_up(guest, OLA, *wrong).status_code == 422, wrong
    assert guest.post("/api/auth/register", json=OLA).status_code == 422 and not query(admin, "SELECT 1 FROM users WHERE email = ?", OLA["email"])
    assert sign_up(guest, OLA, (p["id"], 1)).status_code == 201
    got = guest.get(MINE).json()
    assert got["due"] == [] and [(x["title"], x["version"]) for x in got["items"]] == [("Regulamin", 1)] and got["items"][0]["at"] and "consents_due" not in me(guest)


def test_new_text_asks_again_unless_told_otherwise(admin):
    ola = make_user(admin)                       # konto starsze niż regulamin
    p = save(admin)
    assert me(ola)["consents_due"] == [{"id": p["id"], "slug": "regulamin", "title": "Regulamin", "version": 1, "again": False}] and "consents_due" not in me(admin)
    assert accept(ola).status_code == 409 and accept(ola, (p["id"], 2)).status_code == 409
    assert accept(ola, (p["id"], 1)).json()["due"] == [] and accept(ola, (p["id"], 1)).status_code == 200
    save(admin, p, title="Regulamin sklepu", footer=False)          # treść ta sama
    assert "consents_due" not in me(ola)
    save(admin, p, "Treść bez literówki", renew=False)
    assert "consents_due" not in me(ola)
    p = save(admin, p, "Treść druga")
    assert p["version"] == 3 and [(d["version"], d["again"]) for d in me(ola)["consents_due"]] == [(3, True)]
    assert accept(ola, (p["id"], 1)).status_code == 409              # stara karta nie zatwierdzi nowej treści
    save(admin, p, "Treść druga, poprawiona", renew=False)           # drobna poprawka nie znosi obowiązku zgody na wersję 3
    assert [d["version"] for d in me(ola)["consents_due"]] == [4]
    assert accept(ola, (p["id"], 4)).status_code == 200
    assert {v["version"] for v in ola.get(MINE).json()["items"]} == {4, 1}
    assert [(v["version"], v["body"], v["accepted"]) for v in admin.get(f"{SET}/{p['id']}/versions").json()["items"]] == [
        (4, "Treść druga, poprawiona", 1), (3, "Treść druga", 0), (2, "Treść bez literówki", 0), (1, "Treść pierwsza", 1)]


def test_only_visible_pages_count(admin):
    ola = make_user(admin)
    p = save(admin, visible=False)
    assert "consents_due" not in me(ola) and admin.get(f"{SET}/{p['id']}/versions").json() == {"items": []}
    save(admin, p)
    assert len(me(ola)["consents_due"]) == 1
    admin.put(SET, json={"on": False})
    assert "consents_due" not in me(ola) and other(admin).get("/api/pages").json()["consents"] == [] and sign_up(other(admin), EWA).status_code == 201
    admin.put(SET, json={"on": True})
    save(admin, p, consent=False)
    assert "consents_due" not in me(ola) and admin.get(SET).json()["items"][0]["consents"] is None
    save(admin, p)
    assert me(ola)["consents_due"][0]["version"] == 1                # ta sama treść to nadal ta sama wersja


def test_proof_stays_and_belongs_to_its_owner(admin):
    ola, ewa = make_user(admin), make_user(admin, EWA)
    p = save(admin)
    assert admin.get(SET).json()["items"][0]["consents"] == {"accepted": 0, "accounts": 2}
    accept(ola, (p["id"], 1))
    assert admin.get(SET).json()["items"][0]["consents"] == {"accepted": 1, "accounts": 2}
    assert [(c["title"], c["version"]) for c in admin.get(f"/api/users/{ola.user['id']}").json()["consents"]] == [("Regulamin", 1)]
    save(admin, p, "Treść druga")
    admin.delete(f"{SET}/{p['id']}")
    text = f"{MINE}/{p['id']}/1"
    assert ola.get(text).json()["body"] == "Treść pierwsza" and ewa.get(text).status_code == 404 and other(admin).get(text).status_code == 401
    assert "consents_due" not in me(ewa) and save(admin)["id"] != p["id"]
    with db.closing(db.connect(admin.app_settings.db_path)) as conn:
        accounts.delete(conn, ola.user["id"])
        assert conn.execute("SELECT COUNT(*) FROM consents").fetchone()[0] == 0


def test_preview_has_nothing_to_accept(admin):
    save(admin)
    assert admin.put("/api/preview", json={"kind": "demo"}).status_code == 200
    assert "consents_due" not in me(admin)
