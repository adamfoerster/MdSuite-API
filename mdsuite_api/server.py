"""HTTP layer (standard library only): a tiny router over the five stores, JSON in / JSON out."""
from __future__ import annotations

import contextlib
import hmac
import json
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .bible import BibleStore
from .common import BadRequest, Conflict, NotFound
from .habits import HabitsStore
import threading

from .mdcalendar import CalendarStore
from .money import MoneyStore
from .prayer import PrayerStore

APPS = {"bible": BibleStore, "calendar": CalendarStore, "habits": HabitsStore, "money": MoneyStore,
        "prayer": PrayerStore}


class Suite:
    """Holds one store per configured app folder."""

    def __init__(self, paths: dict):
        self.stores = {}
        for app, path in paths.items():
            if app not in APPS:
                raise ValueError(f"unknown app: {app}")
            if path:
                self.stores[app] = APPS[app](Path(path))

    def store(self, app: str):
        try:
            return self.stores[app]
        except KeyError:
            raise NotFound(f"app '{app}' is not configured (start the server with --{app} <folder>)")


class Req:
    def __init__(self, suite: Suite, params: dict, query: dict, body: dict, raw: bytes):
        self.suite, self.p, self.q, self.body, self.raw = suite, params, query, body, raw

    def qs(self, key: str, default=None):
        return self.q.get(key, [default])[0]

    def qi(self, key: str, default=None):
        v = self.qs(key)
        try:
            return int(v) if v not in (None, "") else default
        except ValueError:
            raise BadRequest(f"{key} must be an integer")

    def qb(self, key: str):
        v = self.qs(key)
        return None if v is None else v.lower() in ("1", "true", "yes")


_WRITE_LOCK = threading.Lock()  # the stores are plain files: serialise writes
ROUTES: list = []  # (method, regex, handler, doc)


def route(method: str, pattern: str, doc: str = ""):
    rx = re.compile("^" + re.sub(r"\{(\w+)(:path)?\}", lambda m: f"(?P<{m.group(1)}>{'.+' if m.group(2) else '[^/]+'})",
                                 pattern) + "$")

    def deco(fn: Callable):
        ROUTES.append((method, rx, fn, pattern, doc))
        return fn
    return deco


def S(r: Req, app: str):
    return r.suite.store(app)


# =============================================================================== meta
@route("GET", "/api", "Index of apps and routes")
def index(r: Req):
    return {"name": "MdSuite API", "version": __version__, "apps": sorted(r.suite.stores),
            "routes": [{"method": m, "path": p, "doc": d} for m, _, _, p, d in ROUTES]}


# =============================================================================== calendar
@route("GET", "/api/calendar/events", "?start=YYYY-MM-DD&end=YYYY-MM-DD&category=&q=")
def cal_list(r):
    return S(r, "calendar").list(r.qs("start"), r.qs("end"), r.qs("category"), r.qs("q"))


@route("POST", "/api/calendar/events", "{title,start,end?,all_day?,location?,category?,description?}")
def cal_create(r):
    return S(r, "calendar").create(r.body)


@route("GET", "/api/calendar/events/{id}")
def cal_get(r):
    return S(r, "calendar").get(r.p["id"])


@route("PATCH", "/api/calendar/events/{id}")
def cal_update(r):
    return S(r, "calendar").update(r.p["id"], r.body)


@route("DELETE", "/api/calendar/events/{id}")
def cal_delete(r):
    S(r, "calendar").delete(r.p["id"])


@route("POST", "/api/calendar/import-ics", "body: raw .ics text (Content-Type: text/calendar) or {ics}")
def cal_import(r):
    text = r.body.get("ics") if r.body else r.raw.decode("utf-8", "replace")
    return S(r, "calendar").import_ics(text or "")


# =============================================================================== prayer
@route("GET", "/api/prayer/items", "?type=topic|declaration|request&status=open|answered|done&q=")
def pr_list(r):
    return S(r, "prayer").list(r.qs("type"), r.qs("status"), r.qs("q"))


@route("POST", "/api/prayer/items", "{title,type,kind?,days?,reference?,awaiting?,until?,note?}")
def pr_create(r):
    return S(r, "prayer").create(r.body)


@route("GET", "/api/prayer/today", "?date=YYYY-MM-DD — what to pray today")
def pr_today(r):
    return S(r, "prayer").today(r.qs("date"))


@route("PUT", "/api/prayer/order", "{ids:[...]} persists the list order")
def pr_order(r):
    return S(r, "prayer").reorder(r.body.get("ids") or [])


@route("GET", "/api/prayer/items/{id}")
def pr_get(r):
    return S(r, "prayer").get(r.p["id"])


@route("PATCH", "/api/prayer/items/{id}")
def pr_update(r):
    return S(r, "prayer").update(r.p["id"], r.body)


@route("DELETE", "/api/prayer/items/{id}")
def pr_delete(r):
    S(r, "prayer").delete(r.p["id"])


@route("POST", "/api/prayer/items/{id}/answer", "{answer,verdict?,date?}")
def pr_answer(r):
    return S(r, "prayer").answer(r.p["id"], r.body.get("answer", ""), r.body.get("verdict"), r.body.get("date"))


@route("POST", "/api/prayer/items/{id}/reopen")
def pr_reopen(r):
    return S(r, "prayer").reopen(r.p["id"])


@route("POST", "/api/prayer/items/{id}/updates", "{text,date?} — progress on an open request")
def pr_update_add(r):
    return S(r, "prayer").add_update(r.p["id"], r.body.get("text", ""), r.body.get("date"))


@route("POST", "/api/prayer/items/{id}/done", "{date?} — a one-time request was prayed")
def pr_done(r):
    return S(r, "prayer").mark_done(r.p["id"], (r.body or {}).get("date"))


@route("GET", "/api/prayer/log/{month}", "month=YYYY-MM")
def pr_log(r):
    return S(r, "prayer").log(r.p["month"])


@route("PUT", "/api/prayer/log/day", "{date,prayed,total}")
def pr_log_set(r):
    b = r.body
    return S(r, "prayer").set_log(b.get("date"), b.get("prayed", 0), b.get("total", 0))


@route("GET", "/api/prayer/settings")
def pr_settings(r):
    return S(r, "prayer").settings()


@route("PATCH", "/api/prayer/settings")
def pr_settings_set(r):
    return S(r, "prayer").update_settings(r.body)


# =============================================================================== habits
for _kind in ("values", "penalties", "rewards"):
    def _mk(kind):
        @route("GET", f"/api/habits/{kind}")
        def lst(r):
            return S(r, "habits").list_simple(kind)

        @route("POST", f"/api/habits/{kind}", "{name,description?" + (",cost}" if kind != "values" else "}"))
        def create(r):
            return S(r, "habits").save_simple(kind, r.body)

        @route("GET", f"/api/habits/{kind}/{{id}}")
        def get(r):
            return S(r, "habits").get_simple(kind, r.p["id"])

        @route("PATCH", f"/api/habits/{kind}/{{id}}")
        def upd(r):
            return S(r, "habits").save_simple(kind, r.body, r.p["id"])

        @route("DELETE", f"/api/habits/{kind}/{{id}}")
        def dele(r):
            S(r, "habits").delete_simple(kind, r.p["id"])
    _mk(_kind)


@route("GET", "/api/habits/tasks", "?active=true|false&recurrence=")
def hb_tasks(r):
    return S(r, "habits").list_tasks(r.qb("active"), r.qs("recurrence"))


@route("POST", "/api/habits/tasks", "{title,points,recurrence,days?,values?,objectives?,due?,reminder?}")
def hb_task_create(r):
    return S(r, "habits").save_task(r.body)


@route("GET", "/api/habits/tasks/{id}")
def hb_task(r):
    return S(r, "habits").get_task(r.p["id"])


@route("PATCH", "/api/habits/tasks/{id}")
def hb_task_upd(r):
    return S(r, "habits").save_task(r.body, r.p["id"])


@route("DELETE", "/api/habits/tasks/{id}")
def hb_task_del(r):
    S(r, "habits").delete_task(r.p["id"])


@route("POST", "/api/habits/tasks/{id}/complete", "{date?} — checks off and credits the points")
def hb_complete(r):
    return S(r, "habits").complete_task(r.p["id"], (r.body or {}).get("date"))


@route("POST", "/api/habits/tasks/{id}/uncomplete", "{date?}")
def hb_uncomplete(r):
    return S(r, "habits").complete_task(r.p["id"], (r.body or {}).get("date"), undo=True)


@route("GET", "/api/habits/themes")
def hb_themes(r):
    return S(r, "habits").list_themes()


@route("GET", "/api/habits/themes/{year}")
def hb_theme(r):
    return S(r, "habits").get_theme(int(r.p["year"]))


@route("PUT", "/api/habits/themes/{year}", "{name,description?,objectives:[{title,points}]} (max 3)")
def hb_theme_put(r):
    return S(r, "habits").save_theme(int(r.p["year"]), r.body)


@route("POST", "/api/habits/themes/{year}/objectives/{oid}/achieve", "{date?}")
def hb_achieve(r):
    return S(r, "habits").achieve_objective(int(r.p["year"]), r.p["oid"], (r.body or {}).get("date"))


@route("GET", "/api/habits/points", "Derived balance (closed-week checkpoint + later ledger)")
def hb_points(r):
    return S(r, "habits").balance()


@route("GET", "/api/habits/ledger", "?week=2026-W41&source=TASK")
def hb_ledger(r):
    return S(r, "habits").ledger(r.qs("week"), r.qs("source"))


@route("POST", "/api/habits/adjustments", "{delta,note,date?}")
def hb_adjust(r):
    return S(r, "habits").adjust(r.body.get("delta", 0), r.body.get("note", ""), r.body.get("date"))


@route("POST", "/api/habits/rewards/{id}/redeem", "{date?}")
def hb_redeem(r):
    return S(r, "habits").redeem_reward(r.p["id"], (r.body or {}).get("date"))


@route("POST", "/api/habits/penalties/{id}/apply", "{date?}")
def hb_penalty(r):
    return S(r, "habits").apply_penalty(r.p["id"], (r.body or {}).get("date"))


@route("GET", "/api/habits/weeks")
def hb_weeks(r):
    return S(r, "habits").list_weeks()


@route("GET", "/api/habits/weeks/{week}")
def hb_week(r):
    return S(r, "habits").get_week(r.p["week"])


@route("PUT", "/api/habits/weeks/{week}/review", "{journal?,feeling?,planned?,progress?,submit?}")
def hb_review(r):
    return S(r, "habits").save_review(r.p["week"], r.body)


@route("PUT", "/api/habits/health", "{date,steps?,sleep_min?,weight_kg?}")
def hb_health(r):
    b = r.body
    return S(r, "habits").add_health(b.get("date"), b.get("steps"), b.get("sleep_min"), b.get("weight_kg"))


# =============================================================================== money
@route("GET", "/api/money/accounts")
def mo_accounts(r):
    return S(r, "money").accounts()


@route("POST", "/api/money/accounts", "{name,title?}")
def mo_account_create(r):
    return S(r, "money").create_account(r.body.get("name", ""), r.body.get("title"))


@route("GET", "/api/money/categories")
def mo_cats(r):
    return S(r, "money").categories()


@route("POST", "/api/money/categories", "{name,title?} — created only when missing")
def mo_cat_create(r):
    return S(r, "money").ensure_category(r.body.get("name", ""), r.body.get("title"))


@route("PUT", "/api/money/accounts/{account}/opening-balance/{year}", "{amount}")
def mo_initial(r):
    return S(r, "money").set_opening_balance(r.p["account"], int(r.p["year"]), float(r.body.get("amount", 0)))


@route("GET", "/api/money/accounts/{account}/{year}/summary", "Balance + monthly totals")
def mo_summary(r):
    return S(r, "money").summary(r.p["account"], int(r.p["year"]))


@route("GET", "/api/money/accounts/{account}/{year}/lines", "?month=1-12")
def mo_lines(r):
    return S(r, "money").lines(r.p["account"], int(r.p["year"]), r.qi("month"))


@route("GET", "/api/money/accounts/{account}/{year}/report", "Spending per category")
def mo_report(r):
    return S(r, "money").report(r.p["account"], int(r.p["year"]))


@route("GET", "/api/money/accounts/{account}/notes", "?year=")
def mo_notes(r):
    return S(r, "money").notes(r.p["account"], r.qi("year"))


@route("POST", "/api/money/accounts/{account}/items", "{title,year,type,category,amount?,months?}")
def mo_item(r):
    return S(r, "money").create_item(r.p["account"], r.body)


@route("PATCH", "/api/money/accounts/{account}/items/{path:path}", "{month,amount?,paid?}")
def mo_set_month(r):
    b = r.body
    return S(r, "money").set_month(r.p["account"], unquote(r.p["path"]), b.get("month"), b.get("amount"), b.get("paid"))


@route("DELETE", "/api/money/accounts/{account}/items/{path:path}")
def mo_del(r):
    S(r, "money").delete_note(r.p["account"], unquote(r.p["path"]))


@route("POST", "/api/money/accounts/{account}/purchases", "{date,note,amount,group,category?,income?}")
def mo_purchase(r):
    return S(r, "money").add_purchase(r.p["account"], r.body)


@route("DELETE", "/api/money/accounts/{account}/purchases/{path:path}", "?row=<index>")
def mo_purchase_del(r):
    return S(r, "money").delete_purchase(r.p["account"], unquote(r.p["path"]), r.qi("row", -1))


@route("POST", "/api/money/accounts/{account}/import-lines",
       "{lines:[{date,description,amount,income?}],default_group?,dry_run?} — files by match: patterns")
def mo_import(r):
    b = r.body
    return S(r, "money").file_lines(r.p["account"], b.get("lines") or [], b.get("default_group") or "Geral",
                                    bool(b.get("dry_run")))


# =============================================================================== bible
@route("GET", "/api/bible/books")
def bi_books(r):
    return S(r, "bible").books()


@route("GET", "/api/bible/reference", "?q=João 3.16 — parse any pt/en/es reference")
def bi_ref(r):
    return S(r, "bible").parse_reference(r.qs("q", ""), r.qs("lang", "pt"))


@route("GET", "/api/bible/translations")
def bi_trans(r):
    return S(r, "bible").translations()


@route("GET", "/api/bible/translations/{id}/books/{book}", "Chapters this version has")
def bi_book(r):
    return S(r, "bible").book_chapters(r.p["id"], r.p["book"])


@route("GET", "/api/bible/passage", "?ref=jhn 3:16-18&translation=NAA")
def bi_passage(r):
    return S(r, "bible").passage(r.qs("ref", ""), r.qs("translation"))


@route("GET", "/api/bible/chapter/{book}/{chapter}", "?translation=")
def bi_chapter(r):
    return S(r, "bible").chapter(r.p["book"], int(r.p["chapter"]), r.qs("translation"))


@route("GET", "/api/bible/compare", "?ref=jhn 3:16")
def bi_compare(r):
    return S(r, "bible").compare(r.qs("ref", ""))


@route("GET", "/api/bible/copy", "?ref=jhn 3:16&translation=&plain=true|false")
def bi_copy(r):
    return {"text": S(r, "bible").copy_verse(r.qs("ref", ""), r.qs("translation"), r.qb("plain"))}


@route("GET", "/api/bible/search", "?q=amou o mundo&translation=&book=&limit=")
def bi_search(r):
    return S(r, "bible").search(r.qs("q", ""), r.qs("translation"), r.qs("book"), r.qi("limit", 50))


@route("GET", "/api/bible/footnotes/{book}/{chapter}", "Marginalia + highlights of a chapter")
def bi_fn(r):
    return list(S(r, "bible").chapter_footnotes(r.p["book"], int(r.p["chapter"])).values())


@route("PUT", "/api/bible/footnotes/{book}/{chapter}/{verse}", "{note?, highlight?: yellow|green|blue|pink|null}")
def bi_fn_set(r):
    b = r.body
    kw = {"note": b.get("note")} if "note" in b else {}
    if "highlight" in b:
        kw["highlight"] = b["highlight"]
    return S(r, "bible").set_footnote(r.p["book"], int(r.p["chapter"]), int(r.p["verse"]), **kw)


@route("GET", "/api/bible/notes", "?folder=&tag=&q=&cites=jhn 3:16")
def bi_notes(r):
    return S(r, "bible").list_notes(r.qs("folder"), r.qs("tag"), r.qs("q"), r.qs("cites"))


@route("POST", "/api/bible/notes", "{title,body?,folder?,tags?}")
def bi_note_create(r):
    return S(r, "bible").create_note(r.body)


@route("PUT", "/api/bible/chapter-notebook/{book}/{chapter}", "{body?,translation?} — the chapter's one note")
def bi_notebook(r):
    return S(r, "bible").chapter_notebook(r.p["book"], int(r.p["chapter"]), (r.body or {}).get("translation"),
                                           (r.body or {}).get("body"))


@route("GET", "/api/bible/notes/{id:path}", "id = path under the notes folder, without .md")
def bi_note(r):
    return S(r, "bible").get_note(unquote(r.p["id"]))


@route("PATCH", "/api/bible/notes/{id:path}")
def bi_note_upd(r):
    return S(r, "bible").update_note(unquote(r.p["id"]), r.body)


@route("DELETE", "/api/bible/notes/{id:path}")
def bi_note_del(r):
    S(r, "bible").delete_note(unquote(r.p["id"]))


@route("GET", "/api/bible/plans", "?finished=true")
def bi_plans(r):
    return S(r, "bible").list_plans(bool(r.qb("finished")))


@route("POST", "/api/bible/plans", "{title,spans:[\"gen 1-50\"],pace:\"4/day\"|\"by 2027-09-09\",weekdays?,start?}")
def bi_plan_create(r):
    return S(r, "bible").create_plan(r.body)


@route("GET", "/api/bible/today", "Today's reading of the current plan")
def bi_today(r):
    return S(r, "bible").today(r.qs("date"))


@route("GET", "/api/bible/plans/{id}")
def bi_plan(r):
    return S(r, "bible").get_plan(r.p["id"])


@route("DELETE", "/api/bible/plans/{id}")
def bi_plan_del(r):
    S(r, "bible").delete_plan(r.p["id"])


@route("PUT", "/api/bible/plans/{id}/days/{date}", "{done:true|false} or {read:\"gen 5-6\"}")
def bi_plan_day(r):
    s, b = S(r, "bible"), r.body or {}
    if "read" in b:
        return s.mark_read(r.p["id"], r.p["date"], b["read"])
    return s.tick_day(r.p["id"], r.p["date"], bool(b.get("done", True)))


@route("GET", "/api/bible/settings")
def bi_settings(r):
    return S(r, "bible").settings()


@route("PATCH", "/api/bible/settings")
def bi_settings_set(r):
    return S(r, "bible").update_settings(r.body)


# =============================================================================== http
def dispatch(suite: Suite, method: str, target: str, raw: bytes, content_type: str = ""):
    """-> (status, payload). Pure function, so it is testable without a socket."""
    u = urlparse(target)
    path = u.path.rstrip("/") or "/"
    allowed = []
    for m, rx, fn, _, _ in ROUTES:
        mt = rx.match(path)
        if not mt:
            continue
        allowed.append(m)
        if m != method:
            continue
        body: dict = {}
        if raw and ("json" in content_type.lower() or raw.lstrip()[:1] == b"{"):
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                raise BadRequest("invalid JSON body")
            if not isinstance(body, dict):
                raise BadRequest("JSON body must be an object")
        try:
            res = fn(Req(suite, mt.groupdict(), parse_qs(u.query), body, raw))
        except (BadRequest, NotFound, Conflict):
            raise
        except (KeyError, TypeError, ValueError) as e:
            raise BadRequest(f"{type(e).__name__}: {e}")
        return (204, None) if res is None else (200 if method != "POST" else 201, res)
    if allowed:
        return 405, {"error": "method not allowed", "allowed": sorted(set(allowed))}
    raise NotFound(f"no route for {path}")


def make_handler(suite: Suite, token: Optional[str], cors: Optional[str]):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"MdSuiteAPI/{__version__}"

        def _send(self, status: int, payload):
            data = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.end_headers()
            if data and self.command != "HEAD":
                self.wfile.write(data)

        def _handle(self):
            if self.command == "OPTIONS":
                return self._send(204, None)
            if token:
                got = self.headers.get("Authorization", "")
                if not hmac.compare_digest(got.encode(), f"Bearer {token}".encode()):
                    return self._send(401, {"error": "missing or invalid bearer token"})
            n = int(self.headers.get("Content-Length") or 0)
            if n > 20 * 1024 * 1024:
                return self._send(413, {"error": "body too large"})
            raw = self.rfile.read(n) if n else b""
            try:
                with (_WRITE_LOCK if self.command != "GET" else contextlib.nullcontext()):
                    status, payload = dispatch(suite, self.command, self.path, raw,
                                               self.headers.get("Content-Type", ""))
            except BadRequest as e:
                status, payload = 400, {"error": str(e)}
            except NotFound as e:
                status, payload = 404, {"error": str(e)}
            except Conflict as e:
                status, payload = 409, {"error": str(e)}
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                status, payload = 500, {"error": "internal error"}
            self._send(status, payload)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _handle

        def log_message(self, fmt, *args):  # quieter than the default
            print(f"{self.address_string()} {fmt % args}")

    return Handler


def serve(suite: Suite, host: str = "127.0.0.1", port: int = 8765, token: Optional[str] = None,
          cors: Optional[str] = None):
    httpd = ThreadingHTTPServer((host, port), make_handler(suite, token, cors))
    print(f"MdSuite API {__version__} on http://{host}:{port}/api  apps: {', '.join(sorted(suite.stores)) or '-'}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
