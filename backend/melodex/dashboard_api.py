"""Ustawienia → „Pulpit” (/api/settings/dashboard): sprawy do załatwienia i skrót tego, co się dzieje. Tylko administrator.

Niczego nie liczy samodzielnie, tylko pyta pozostałe moduły. Awaria jednego źródła daje dla niego null i wpis w `unavailable`.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from . import db, ending, first_steps, joining, mail, reports, requests, sharing, social, stems, support, update_api, users, visibility
from .stems_queue_api import whole_queue

log = logging.getLogger(__name__)

NEW_DAYS, LATEST = 7, 3
WAIT = 2.0      # tyle razem czekamy na kontener separacji; zawieszony nie może zatrzymać całego pulpitu
# Problem ze „Stanu serwera” -> sprawy pulpitu, które mówią o tym samym.
SAME = {"folder": {"folders"}, "scan": {"folders", "scan", "scan_errors"}, "update": {"update", "update_stems"}}


def register(app: FastAPI) -> None:
    from .main import get_conn, require_admin  # main importuje ten moduł

    path, scanner, client, P = app.state.settings.db_path, app.state.scanner, app.state.stems, app.state.processing
    pool = ThreadPoolExecutor(3, thread_name_prefix="dashboard")

    def accounts_part(conn) -> dict:
        n = users.summary(conn, NEW_DAYS)
        latest = users.page(conn, "", {}, "newest", LATEST, 0)[1]
        return {"total": n["total"], "new": n["new"], "latest": [{"name": u["name"], "created_at": u["created_at"]} for u in latest]}

    def library_part(conn) -> dict:
        return {"tracks": conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], "scan": scanner.state.snapshot()}

    # --- źródła pytające kontener separacji: osobny wątek i własne połączenie z bazą ---

    def queue_part(conn) -> dict:
        if not client.installed:
            return {"state": "not_installed"}
        q = whole_queue(conn, client)
        count = lambda status: sum(x["status"] == status for x in q["items"])  # noqa: E731
        return {"state": "online", "paused": q["paused"], "waiting": count("queued"), "failed": count("error"),
                "now": [{k: x[k] for k in ("kind", "title", "artist", "progress")} for x in q["items"] if x["status"] == "processing"]}

    def processing_part(conn) -> dict:
        run = P.current(conn, bool(db.get_setting(conn, "processing_run")) and P.lyrics.ready())
        last = db.get_setting(conn, "processing_last") or {}
        total = lambda key: sum(x[key] for x in run["progress"].values())  # noqa: E731
        return {"run": run and {"scanning": run["scanning"], "done": total("done") + total("failed"), "left": total("left"),
                                "seconds": run["seconds"], "finish": run["finish"]},
                "next": db.get_setting(conn, "processing_next"), "last_failed": 0 if run else sum(last.get("failed", {}).values()),
                "lyrics_failed": P.lyrics.summary(conn)["errors"]}

    def stems_update_part(_conn) -> dict:
        return {"last": update_api.stems_part(client)["last"] if client.installed else None}

    def own_connection(source):
        with db.closing(db.connect(path)) as conn:
            return source(conn)

    @app.get("/api/settings/dashboard", dependencies=[Depends(require_admin)])
    def get_dashboard(conn=Depends(get_conn)):
        unavailable: list[str] = []

        def ask(name: str, source):
            try:
                return source()
            except (stems.Offline, stems.WorkerError, HTTPException, TimeoutError):
                pass  # kontener wyłączony, zajęty albo w starej wersji
            except Exception as exc:
                log.warning("Pulpit: źródło „%s” niedostępne: %s", name, exc)
            unavailable.append(name)
            return None

        deadline = time.monotonic() + WAIT
        remote = {name: pool.submit(own_connection, source)
                  for name, source in (("queue", queue_part), ("processing", processing_part), ("update_stems", stems_update_part))}

        def answer(name: str):
            future = remote[name]
            try:
                return future.result(max(0.0, deadline - time.monotonic()))
            finally:
                future.cancel()  # niezaczęte nie mogą się zbierać za zawieszonym kontenerem

        accounts = ask("accounts", lambda: accounts_part(conn))
        library = ask("library", lambda: library_part(conn))
        wanted = ask("requests", lambda: requests.page(conn, None, "new", "", "newest", 0, 0)[0])
        asking = ask("access", lambda: joining.waiting(conn))
        writing = ask("support", lambda: support.waiting(conn))
        mistakes = ask("reports", lambda: reports.waiting(conn))
        expiring = ask("ending", lambda: ending.due(conn))
        shared = ask("sharing", lambda: sharing.waiting(conn))
        unseen = ask("visibility", lambda: visibility.waiting(conn))
        reported = ask("comments", lambda: social.reported(conn, None, 1, 0)[0])
        post = ask("mail", lambda: mail.enabled(conn))
        steps = ask("first_steps", lambda: first_steps.look(conn, app))
        update = ask("update", lambda: {"last": update_api.last()})
        monitor = getattr(app.state, "status", None)    # moduł „Stan serwera”; bez niego pulpit pomija tę część
        server = ask("server", lambda: {k: v for k, v in monitor.snapshot(conn).items() if k in ("ok", "problems")}) if monitor else None
        queue, processing, update_stems = (ask(name, lambda name=name: answer(name)) for name in remote)

        todo: list[dict] = []

        def add(kind: str, count: int | None) -> None:
            if count:
                todo.append({"kind": kind, "count": count})

        failed = lambda part: bool(part and part["last"] and part["last"].get("state") == "error")  # noqa: E731
        scan = library["scan"] if library else {"running": True}
        if not scan["running"]:
            if scan["missing"]:
                add("folders", scan["missing"])
            elif scan["errors"]:
                add("scan_errors", scan["errors"])
            else:
                add("scan", int(bool(scan["last_error"])))
        add("update", int(failed(update)))
        add("update_stems", int(failed(update_stems)))
        add("queue", queue and queue.get("failed"))
        add("processing", processing and processing["last_failed"])
        known = {x["kind"] for x in todo}
        for p in server["problems"] if server else []:
            if not known & SAME.get(p["id"], set()):
                todo.append({"kind": "server", "count": 1, "id": p["id"], "title": p["title"], "hint": p["hint"]})
        add("access", asking)
        add("ending", expiring)
        add("sharing", shared)
        add("support", writing)
        add("requests", wanted)
        add("reports", mistakes)
        add("visibility", unseen)
        add("comments", reported)
        if not (steps and steps["on"]):  # w nowym sklepie ta sama sprawa jest już wśród pierwszych kroków
            add("mail", int(post is False))

        if library:
            library["scan"] = {k: scan[k] for k in ("running", "processed", "total", "last_scan")}
        return JSONResponse({"todo": todo, "unavailable": unavailable, "accounts": accounts, "library": library, "processing": processing, "queue": queue, "first_steps": steps,
                             **({"server": server and {"ok": server["ok"], "problems": len(server["problems"])}} if monitor else {})},
                            headers={"Cache-Control": "no-store"})
