"""MdPrayer: ``items/<id>.md`` (one prayer each), ``log/<yyyy-MM>.md`` and ``settings.md``."""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from .common import (BadRequest, Doc, NotFound, inline_list, md_files, new_id, parse_doc, quote,
                     read_text, slug, write_atomic)

TYPES = ("topic", "declaration", "request")
KINDS = ("one-time", "period", "persistent")
VERDICTS = ("positive", "negative", "reconsider")
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]  # written Sunday-first
ALL_DAYS = list(DAYS)
_UPDATE = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2})\s*:\s*(.*)$")
_LOG = re.compile(r"^-\s*(\d{4}-\d{2}-\d{2})\s*(?:[—\-–]\s*(\d+)\s*/\s*(\d+))?")
UPDATES = "## Updates"
ANSWER = "## Answer"


def _iso(v) -> Optional[str]:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise BadRequest(f"invalid date: {v}")


def _fold(text: str) -> str:
    return " ".join(str(text).split())  # frontmatter is line-based


class PrayerStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.items_dir = self.root / "items"
        self.log_dir = self.root / "log"

    # ------------------------------------------------------------------ decode / encode
    def _decode(self, path: Path) -> Optional[dict]:
        doc = parse_doc(read_text(path))
        body = doc.body
        title = doc.get("title")
        if not title:
            m = re.search(r"^\s*#\s+(.+)$", body, re.M)
            title = m.group(1).strip() if m else None
        if not title:
            return None
        typ = (doc.get("type") or "topic").strip().lower()
        typ = typ if typ in TYPES else "topic"
        kind = None
        if typ == "request":
            kind = (doc.get("kind") or "one-time").strip().lower()
            kind = kind if kind in KINDS else "one-time"
        lines = body.split("\n")
        updates = []
        at = max((i for i, ln in enumerate(lines) if ln.strip() == UPDATES), default=-1)
        if at != -1:
            parsed = []
            ok = True
            for ln in lines[at + 1:]:
                if not ln.strip():
                    continue
                m = _UPDATE.match(ln.strip())
                if not m:
                    ok = False
                    break
                parsed.append({"date": m.group(1), "text": m.group(2).strip()})
            if ok:
                updates, lines = parsed, lines[:at]
        legacy_answer = ""
        text = "\n".join(l for l in lines if l.strip() != f"# {title}")
        if ANSWER in text:
            i = text.index(ANSWER)
            legacy_answer = text[i + len(ANSWER):].strip()
            text = text[:i]
        verdict = (doc.get("verdict") or "").strip().lower() or None
        days = [d[:3].lower() for d in doc.get_list("days")]
        order = doc.get_int("order")
        return {
            "id": doc.get("id") or path.stem,
            "type": typ,
            "title": title,
            "kind": kind,
            "reference": doc.get("reference") or "",
            "awaiting": doc.get("awaiting") or "",
            "until": doc.get("until"),
            "days": [d for d in DAYS if d in days],
            "order": order,
            "created": doc.get("created") or "2020-01-01",
            "done": doc.get("done"),
            "answer": doc.get("answer") or legacy_answer,
            "answered": doc.get("answered"),
            "verdict": verdict if verdict in VERDICTS else None,
            "note": text.strip(),
            "updates": updates,
            "file": path.name,
        }

    def _encode(self, it: dict, existing: Optional[Doc] = None) -> str:
        doc = existing or Doc(had_frontmatter=True)
        managed = ["id", "type", "title", "kind", "reference", "awaiting", "until", "days", "order",
                   "created", "done", "answer", "answered", "verdict"]
        values = {"id": it["id"], "type": it["type"], "title": it["title"]}
        if it["type"] == "request":
            values["kind"] = it["kind"]
        if it["type"] == "declaration":
            values["reference"] = it["reference"]
        if it["kind"] == "persistent":
            values["awaiting"] = it["awaiting"]
        if it["kind"] == "period":
            values["until"] = it["until"]
        values["order"] = str(it["order"]) if it["order"] is not None else None
        values["created"] = it["created"]
        if it["kind"] == "one-time":
            values["done"] = it["done"]
        values["answer"] = _fold(it["answer"]) if it["answer"] else None
        values["answered"] = it["answered"]
        if it["answered"]:
            values["verdict"] = it["verdict"]
        old = {k: ls for k, ls in doc.blocks}
        for k in managed:
            doc.set_raw(k, None)
        new_blocks = []
        for k in managed:
            if k == "days":
                if it["days"]:
                    new_blocks.append(("days", [f"days: {inline_list(it['days'])}"]))
            elif values.get(k):
                new_blocks.append((k, [f"{k}: {quote(str(values[k]))}"]))
        doc.blocks = new_blocks + doc.blocks
        body = f"# {it['title']}\n"
        if it["note"].strip():
            body += "\n" + it["note"].strip() + "\n"
        if it["updates"]:
            body += f"\n{UPDATES}\n\n" + "\n".join(f"- {u['date']}: {u['text']}" for u in it["updates"]) + "\n"
        doc.body = body
        return doc.render()

    # ------------------------------------------------------------------ queries
    def _paths(self) -> dict:
        res = {}
        for p in md_files(self.items_dir):
            it = self._decode(p)
            if it:
                res[it["id"]] = (p, it)
        return res

    def list(self, type: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None) -> list:
        """status: open | answered | done | all(default)."""
        out = []
        for _, it in self._paths().values():
            if type and it["type"] != type:
                continue
            if status == "answered" and not it["answered"]:
                continue
            if status == "done" and not it["done"]:
                continue
            if status == "open" and (it["answered"] or it["done"]):
                continue
            if q and q.lower() not in (it["title"] + " " + it["note"] + " " + it["reference"]).lower():
                continue
            out.append(it)
        grp = {"topic": 0, "declaration": 1, "request": 2}
        return sorted(out, key=lambda i: (i["order"] is None, i["order"] or 0, grp[i["type"]], i["created"], i["title"].lower()))

    def get(self, item_id: str) -> dict:
        try:
            return self._paths()[item_id][1]
        except KeyError:
            raise NotFound(f"prayer item {item_id}")

    def today(self, day: Optional[str] = None) -> list:
        """Items to pray on *day* (default today): scheduled that weekday, not answered/done/expired."""
        d = date.fromisoformat(day) if day else date.today()
        name = DAYS[(d.weekday() + 1) % 7]
        res = []
        for it in self.list():
            if it["answered"] or it["done"] or name not in it["days"]:
                continue
            if it["kind"] == "period" and it["until"] and it["until"] < d.isoformat():
                continue
            res.append(it)
        return res

    # ------------------------------------------------------------------ writes
    def _clean(self, data: dict, base: Optional[dict] = None) -> dict:
        it = dict(base) if base else {
            "type": "topic", "title": "", "kind": None, "reference": "", "awaiting": "", "until": None,
            "days": list(ALL_DAYS), "order": None, "created": date.today().isoformat(), "done": None,
            "answer": "", "answered": None, "verdict": None, "note": "", "updates": []}
        for k in ("type", "title", "kind", "reference", "awaiting", "until", "days", "order", "done",
                  "answer", "answered", "verdict", "note", "created"):
            if k in data:
                it[k] = data[k]
        it["title"] = str(it["title"]).strip()
        if not it["title"]:
            raise BadRequest("title is required")
        if it["type"] not in TYPES:
            raise BadRequest(f"type must be one of {', '.join(TYPES)}")
        if it["type"] == "request":
            it["kind"] = it["kind"] or "one-time"
            if it["kind"] not in KINDS:
                raise BadRequest(f"kind must be one of {', '.join(KINDS)}")
        else:
            it["kind"] = None
        days = [str(d)[:3].lower() for d in it["days"]]
        if any(d not in DAYS for d in days):
            raise BadRequest("days must be among " + ", ".join(DAYS))
        it["days"] = [d for d in DAYS if d in days]
        for k in ("until", "done", "answered", "created"):
            it[k] = _iso(it[k])
        if it["verdict"] and it["verdict"] not in VERDICTS:
            raise BadRequest(f"verdict must be one of {', '.join(VERDICTS)}")
        if it["order"] is not None:
            it["order"] = int(it["order"])
        return it

    def create(self, data: dict) -> dict:
        it = self._clean(data)
        base = slug(it["title"])
        existing = {i for i in self._paths()} | {p.stem for p in md_files(self.items_dir)}
        iid, n = base, 2
        while iid in existing:
            iid, n = f"{base}-{n}", n + 1
        it["id"] = iid
        write_atomic(self.items_dir / f"{iid}.md", self._encode(it))
        return self.get(iid)

    def update(self, item_id: str, data: dict) -> dict:
        path, cur = self._paths().get(item_id) or (None, None)
        if not path:
            raise NotFound(f"prayer item {item_id}")
        it = self._clean({k: v for k, v in data.items() if k != "id"}, cur)
        it["updates"] = cur["updates"]
        write_atomic(path, self._encode(it, parse_doc(read_text(path))))
        return self.get(item_id)

    def delete(self, item_id: str) -> None:
        path = self._paths().get(item_id)
        if not path:
            raise NotFound(f"prayer item {item_id}")
        path[0].unlink()

    def answer(self, item_id: str, text: str, verdict: Optional[str] = None, on: Optional[str] = None) -> dict:
        """Close a request with an answer (moves it to the Answers tab)."""
        if not str(text).strip():
            raise BadRequest("answer text is required")
        cur = self.get(item_id)
        if cur["type"] != "request":
            raise BadRequest("only requests can be answered")
        return self.update(item_id, {"answer": text, "answered": on or date.today().isoformat(), "verdict": verdict})

    def reopen(self, item_id: str) -> dict:
        return self.update(item_id, {"answer": "", "answered": None, "verdict": None, "done": None})

    def add_update(self, item_id: str, text: str, on: Optional[str] = None) -> dict:
        path, cur = self._paths().get(item_id) or (None, None)
        if not path:
            raise NotFound(f"prayer item {item_id}")
        if cur["answered"]:
            raise BadRequest("updates are for open requests")
        if not str(text).strip():
            raise BadRequest("text is required")
        cur["updates"].append({"date": _iso(on) or date.today().isoformat(), "text": _fold(text)})
        write_atomic(path, self._encode(cur, parse_doc(read_text(path))))
        return self.get(item_id)

    def mark_done(self, item_id: str, on: Optional[str] = None) -> dict:
        """One-time request prayed: writes ``done`` (it leaves the list without becoming an answer)."""
        if self.get(item_id)["kind"] != "one-time":
            raise BadRequest("only one-time requests are marked done")
        return self.update(item_id, {"done": on or date.today().isoformat()})

    def reorder(self, ids: list) -> list:
        """Persist the given id order as ``order: 1..n`` (as dragging cards does)."""
        known = self._paths()
        for i in ids:
            if i not in known:
                raise NotFound(f"prayer item {i}")
        for n, i in enumerate(ids, 1):
            self.update(i, {"order": n})
        return self.list()

    # ------------------------------------------------------------------ log
    def _log_path(self, month: str) -> Path:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise BadRequest("month must be YYYY-MM")
        return self.log_dir / f"{month}.md"

    def log(self, month: str) -> list:
        p = self._log_path(month)
        if not p.exists():
            return []
        res = []
        for ln in read_text(p).split("\n"):
            m = _LOG.match(ln.strip())
            if m:
                res.append({"date": m.group(1), "prayed": int(m.group(2) or 0), "total": int(m.group(3) or 0)})
        return res

    def set_log(self, day: str, prayed: int, total: int) -> list:
        day = _iso(day)
        month = day[:7]
        entries = {e["date"]: e for e in self.log(month)}
        entries[day] = {"date": day, "prayed": int(prayed), "total": int(total)}
        y, m = int(month[:4]), int(month[5:])
        title = datetime(y, m, 1).strftime("%B %Y")
        body = "\n".join(f"- {d} — {e['prayed']}/{e['total']}" for d, e in sorted(entries.items()))
        text = f"---\ntype: prayer-log\nmonth: {month}\n---\n\n# {title}\n\n{body}\n"
        write_atomic(self._log_path(month), text)
        return self.log(month)

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict:
        p = self.root / "settings.md"
        doc = parse_doc(read_text(p)) if p.exists() else Doc()
        return {
            "language": doc.get("language") or "en",
            "week_start": "monday" if (doc.get("week_start") or "").lower() == "monday" else "sunday",
            "focus_by_default": bool(doc.get_bool("focus_by_default")),
            "onboarding_complete": bool(doc.get_bool("onboarding_complete")),
        }

    def update_settings(self, data: dict) -> dict:
        s = {**self.settings(), **{k: v for k, v in data.items() if k in self.settings()}}
        if s["language"] not in ("en", "pt", "es"):
            raise BadRequest("language must be en, pt or es")
        if s["week_start"] not in ("sunday", "monday"):
            raise BadRequest("week_start must be sunday or monday")
        p = self.root / "settings.md"
        doc = parse_doc(read_text(p)) if p.exists() else Doc(had_frontmatter=True)
        doc.set_raw("language", s["language"])
        doc.set_raw("week_start", s["week_start"])
        doc.set_raw("focus_by_default", str(bool(s["focus_by_default"])).lower())
        doc.set_raw("onboarding_complete", str(bool(s["onboarding_complete"])).lower())
        if not doc.body.strip():
            doc.body = "# Prayer settings\n\nEdited by the app; safe to read."
        write_atomic(p, doc.render())
        return self.settings()
