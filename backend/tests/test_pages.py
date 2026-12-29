"""Własne podstrony: szkice, adresy, stopka i zakładanie konta, włącznik, kolejność."""
from __future__ import annotations

from melodex import pages
from test_accounts import admin, make_user, other  # noqa: F401 — fixtures
from test_api import client, library  # noqa: F401 — fixtures

SET = "/api/settings/pages"


def page(title="Regulamin", slug="regulamin", body="## Zasady\n\nTreść.", visible=True, **more) -> dict:
    return {"title": title, "slug": slug, "body": body, "visible": visible, **more}


def add(c, *args, **kw) -> dict:
    r = c.post(SET, json=page(*args, **kw))
    assert r.status_code == 201, r.text
    return r.json()["page"]


def links(c) -> list[str]:
    return [p["slug"] for p in c.get("/api/pages").json()["items"]]


def test_nothing_until_the_administrator_writes_something(admin):
    assert admin.get(SET).json() == {"on": True, "items": []} and other(admin).get("/api/pages").json() == {"items": [], "consents": []}


def test_draft_and_visible_page(admin):
    guest, ola = other(admin), make_user(admin)
    p = add(admin, visible=False, signup=True)
    assert (p["visible"], p["footer"], p["signup"]) == (False, True, True)
    for c in (guest, ola):
        assert links(c) == [] and c.get("/api/pages/regulamin").status_code == 404 and c.get("/api/pages/regulamin").json() == c.get("/api/pages/nie-ma").json()
    assert admin.get("/api/pages/regulamin").json()["visible"] is False
    assert admin.put(f"{SET}/{p['id']}", json=page(signup=True)).status_code == 200
    assert guest.get("/api/pages").json() == {"items": [{"slug": "regulamin", "title": "Regulamin", "footer": True, "signup": True, "consent": False}], "consents": []}
    assert guest.get("/api/pages/regulamin").json()["body"] == "## Zasady\n\nTreść."


def test_text_is_kept_as_text(admin):
    body = "<script>alert(1)</script>\r\n[klik](javascript:alert(1)) \u202eodwrotnie"
    add(admin, " O\u200b nas ", "o-nas", body)
    r = other(admin).get("/api/pages/o-nas")
    assert r.headers["content-type"] == "application/json" and r.json()["title"] == "O nas"
    assert r.json()["body"] == "<script>alert(1)</script>\n[klik](javascript:alert(1)) odwrotnie"   # budową elementów i linkami zajmuje się strona


def test_wrong_values(admin):
    first = add(admin)
    for bad in (page(title=" "), page(title="x" * 101), page(slug=""), page(slug="Regulamin"), page(slug="o nas"), page(slug="../x"), page(slug="żółw"), page(slug="-a"),
                page(slug="a" * 61), page(body=" "), page(slug="inna", body="x" * 50_001), page(slug="inna", obce=1), page(slug="inna", footer="tak"), {"title": "Bez adresu"}):
        assert admin.post(SET, json=bad).status_code == 422, bad
    assert admin.post(SET, json=page("Drugi")).status_code == 409
    other_ = add(admin, "Kontakt", "kontakt", "", visible=False)   # pusty szkic jest w porządku
    assert admin.put(f"{SET}/{other_['id']}", json=page("Kontakt")).status_code == 409
    assert admin.put(f"{SET}/{other_['id']}", json=page("Kontakt", "kontakt", "")).status_code == 422
    assert admin.put(f"{SET}/999", json=page(slug="inna")).status_code == 404 and admin.delete(f"{SET}/999").status_code == 404
    assert [p["id"] for p in admin.get(SET).json()["items"]] == [first["id"], other_["id"]]


def test_order_limit_and_delete(admin, monkeypatch):
    a, b, c = (add(admin, x, x, "Treść")["id"] for x in ("a", "b", "c"))
    assert links(other(admin)) == ["a", "b", "c"]
    assert admin.put(f"{SET}/order", json={"ids": [c, a, b]}).status_code == 200 and links(other(admin)) == ["c", "a", "b"]
    assert admin.put(f"{SET}/order", json={"ids": [c, a]}).status_code == 409
    monkeypatch.setattr(pages, "MAX_PAGES", 3)
    assert admin.post(SET, json=page()).status_code == 422
    assert [p["slug"] for p in admin.delete(f"{SET}/{a}").json()["items"]] == ["c", "b"] and other(admin).get("/api/pages/a").status_code == 404


def test_switch_hides_everything_and_loses_nothing(admin):
    guest = other(admin)
    add(admin)
    assert admin.put(SET, json={"on": False}).json()["on"] is False
    assert links(guest) == [] and guest.get("/api/pages/regulamin").status_code == 404 and admin.get("/api/pages/regulamin").json()["on"] is False
    assert len(admin.get(SET).json()["items"]) == 1
    admin.put(SET, json={"on": True})
    assert links(guest) == ["regulamin"] and guest.get("/api/pages/regulamin").status_code == 200


def test_only_the_administrator(admin):
    p = add(admin)
    for c, code in ((other(admin), 401), (make_user(admin), 403)):
        for method, path, body in (("GET", SET, None), ("PUT", SET, {"on": False}), ("POST", SET, page(slug="moja")), ("PUT", f"{SET}/{p['id']}", page("Zmiana")),
                                   ("PUT", f"{SET}/order", {"ids": [p["id"]]}), ("DELETE", f"{SET}/{p['id']}", None)):
            assert c.request(method, path, json=body).status_code == code, (method, path)
