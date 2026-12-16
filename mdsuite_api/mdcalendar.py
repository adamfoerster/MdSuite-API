"""MdCalendar: one event = one ``<yyyy-MM-dd>_<slug>__<id>.md`` file in a flat folder."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from .common import (BadRequest, NotFound, Doc, fold_accents, md_files, new_id, parse_doc,
                     read_text, write_atomic)

CATEGORIES = ("work", "family", "study", "personal")
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?\s*(?:Z|[+-]\d{2}:?\d{2})?$")
_TITLE = re.compile(r"^#\s+(.+)$")


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", fold_accents(title).lower()).strip("-")
    return s[:40] or "evento"


def id_from_file(name: str) -> str:
    while name.endswith(".md"):
        name = name[:-3]
    return name.rsplit("__", 1)[-1]


def _parse_dt(raw: str):
    m = _DATE.match(raw.strip())
    if not m:
        return None
    y, mo, d, h, mi = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0)), h is None
    except ValueError:
        return None


def _fmt(dt: datetime, date_only: bool) -> str:
    return dt.strftime("%Y-%m-%d") if date_only else dt.strftime("%Y-%m-%dT%H:%M")


class CalendarStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    # ------------------------------------------------------------------ decode
    def _decode(self, path: Path) -> Optional[dict]:
        try:
            doc = parse_doc(read_text(path))
        except OSError:
            return None
        start_raw = doc.get("start")
        parsed = _parse_dt(start_raw) if start_raw else None
        if not parsed:
            return None  # (legacy bullet format is not supported by the API: skipped like an unreadable note)
        start, date_only = parsed
        all_day = doc.get_bool("allDay")
        if all_day is None:
            all_day = date_only
        end_p = _parse_dt(doc.get("end") or "")
        title, desc = None, []
        lines = doc.body.split("\n")
        for i, ln in enumerate(lines):
            m = _TITLE.match(ln)
            if m:
                title = m.group(1).strip()
                desc = lines[i + 1:]
                break
        if not title:
            return None
        if all_day:
            end = end_p[0] if end_p and end_p[0].date() >= start.date() else None
            end_s = _fmt(end, True) if end and end.date() > start.date() else None
            start_s = _fmt(start, True)
        else:
            end = end_p[0] if end_p and end_p[0] >= start else start + timedelta(hours=1)
            start_s, end_s = _fmt(start, False), _fmt(end, False)
        cat = (doc.get("category") or "").strip().lower() or None
        return {
            "id": id_from_file(path.name),
            "title": title,
            "start": start_s,
            "end": end_s,
            "all_day": bool(all_day),
            "location": (doc.get("location") or "").strip() or None,
            "category": cat,
            "description": "\n".join(desc).strip() or None,
            "file": path.name,
        }

    def _all(self) -> list:
        out = []
        for p in md_files(self.root):
            ev = self._decode(p)
            if ev:
                out.append(ev)
        return out

    def _path_of(self, event_id: str) -> Path:
        for p in md_files(self.root):
            if id_from_file(p.name) == event_id:
                return p
        raise NotFound(f"event {event_id}")

    # ------------------------------------------------------------------ queries
    @staticmethod
    def _span(ev: dict):
        s = datetime.fromisoformat(ev["start"])
        if ev["all_day"]:
            last = datetime.fromisoformat(ev["end"]) if ev["end"] else s
            return s, last + timedelta(days=1)
        return s, datetime.fromisoformat(ev["end"])

    def list(self, start: Optional[str] = None, end: Optional[str] = None, category: Optional[str] = None,
             q: Optional[str] = None) -> list:
        """Events overlapping [start, end] (dates ``YYYY-MM-DD``, end inclusive), sorted by start."""
        lo = datetime.fromisoformat(start) if start else None
        hi = datetime.fromisoformat(end) + timedelta(days=1) if end else None
        res = []
        for ev in self._all():
            s, e = self._span(ev)
            if lo and e <= lo and not (s == e == lo):
                continue
            if hi and s >= hi:
                continue
            if category and ev["category"] != category:
                continue
            if q:
                hay = fold_accents(" ".join(filter(None, [ev["title"], ev["location"], ev["description"]]))).lower()
                if fold_accents(q).lower() not in hay:
                    continue
            res.append(ev)
        return sorted(res, key=lambda e: (e["start"], e["title"].lower()))

    def get(self, event_id: str) -> dict:
        ev = self._decode(self._path_of(event_id))
        if not ev:
            raise NotFound(f"event {event_id}")
        return ev

    # ------------------------------------------------------------------ writes
    def _validate(self, data: dict) -> dict:
        title = (data.get("title") or "").strip()
        if not title:
            raise BadRequest("title is required")
        sp = _parse_dt(str(data.get("start", "")))
        if not sp:
            raise BadRequest("start must be YYYY-MM-DD or YYYY-MM-DDTHH:mm")
        all_day = data.get("all_day")
        if all_day is None:
            all_day = sp[1]
        ep = _parse_dt(str(data["end"])) if data.get("end") else None
        if data.get("end") and not ep:
            raise BadRequest("end must be YYYY-MM-DD or YYYY-MM-DDTHH:mm")
        cat = data.get("category")
        if cat and cat not in CATEGORIES:
            raise BadRequest(f"category must be one of {', '.join(CATEGORIES)}")
        return {"title": title, "start": sp[0], "end": ep[0] if ep else None, "all_day": bool(all_day),
                "location": (data.get("location") or "").strip() or None, "category": cat or None,
                "description": (data.get("description") or "").strip() or None}

    def _apply(self, doc: Doc, v: dict) -> None:
        for k in ("start", "end", "allDay", "location", "category"):
            doc.set_raw(k, None)
        known = []
        if v["all_day"]:
            known.append(("start", _fmt(v["start"], True)))
            if v["end"] and v["end"].date() > v["start"].date():
                known.append(("end", _fmt(v["end"], True)))
            known.append(("allDay", "true"))
        else:
            end = v["end"] if v["end"] and v["end"] >= v["start"] else v["start"] + timedelta(hours=1)
            known += [("start", _fmt(v["start"], False)), ("end", _fmt(end, False))]
        if v["location"]:
            known.append(("location", json.dumps(v["location"], ensure_ascii=False)))
        if v["category"]:
            known.append(("category", v["category"]))
        # known keys first (as the app writes them), unknown ones kept after
        doc.blocks = [(k, [f"{k}: {raw}"]) for k, raw in known] + doc.blocks
        body = f"# {v['title']}"
        if v["description"]:
            body += "\n\n" + v["description"]
        doc.body, doc.tight = body, True

    def _filename(self, v: dict, event_id: str) -> str:
        return f"{v['start']:%Y-%m-%d}_{slugify(v['title'])}__{event_id}.md"

    def create(self, data: dict) -> dict:
        v = self._validate(data)
        eid = new_id()
        doc = Doc(had_frontmatter=True)
        self._apply(doc, v)
        write_atomic(self.root / self._filename(v, eid), doc.render())
        return self.get(eid)

    def update(self, event_id: str, data: dict) -> dict:
        path = self._path_of(event_id)
        cur = self.get(event_id)
        merged = {**cur, **{k: val for k, val in data.items() if k in cur and k not in ("id", "file")}}
        v = self._validate(merged)
        doc = parse_doc(read_text(path))
        self._apply(doc, v)
        target = path.with_name(self._filename(v, event_id))
        write_atomic(target, doc.render())
        if target != path:
            path.unlink()
        return self.get(event_id)

    def delete(self, event_id: str) -> None:
        self._path_of(event_id).unlink()

    # ------------------------------------------------------------------ .ics import
    def import_ics(self, text: str) -> dict:
        events, errors = parse_ics(text)
        existing = {(e["title"], e["start"]) for e in self._all()}
        created, skipped = [], 0
        for raw in events:
            key = (raw["title"], raw["start"])
            if key in existing:
                skipped += 1
                continue
            created.append(self.create(raw)["id"])
            existing.add(key)
        return {"imported": len(created), "skipped_duplicates": skipped, "errors": errors, "ids": created}


# ---------------------------------------------------------------------- minimal iCalendar parser
def _ics_dt(value: str, params: str):
    """-> (datetime, date_only). UTC (Z) values are converted to the local zone, as the app does."""
    value = value.strip()
    if "VALUE=DATE" in params.upper() or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d"), True
    if value.endswith("Z"):
        from datetime import timezone
        dt = datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().replace(tzinfo=None), False
    return datetime.strptime(value[:15], "%Y%m%dT%H%M%S"), False


def _ics_text(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text: str):
    text = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))  # unfold
    events, errors, cur = [], [], None
    for line in text.split("\n"):
        line = line.strip()
        up = line.upper()
        if up == "BEGIN:VEVENT":
            cur = {}
            continue
        if up == "END:VEVENT":
            if cur is not None:
                if "start" not in cur:
                    errors.append("VEVENT without DTSTART ignored")
                else:
                    s, s_only = cur["start"]
                    e = cur.get("end")
                    ev = {"title": cur.get("title") or "(sem título)", "all_day": s_only,
                          "location": cur.get("location"), "description": cur.get("description"),
                          "category": cur.get("category")}
                    if s_only:
                        ev["start"] = s.strftime("%Y-%m-%d")
                        if e:  # DTEND of a DATE event is exclusive
                            last = e[0] - timedelta(days=1)
                            if last.date() > s.date():
                                ev["end"] = last.strftime("%Y-%m-%d")
                    else:
                        ev["start"] = s.strftime("%Y-%m-%dT%H:%M")
                        ev["end"] = (e[0] if e else s + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
                    events.append(ev)
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        left, value = line.split(":", 1)
        name, _, params = left.partition(";")
        name = name.upper()
        try:
            if name == "SUMMARY":
                cur["title"] = _ics_text(value).strip()
            elif name == "LOCATION":
                cur["location"] = _ics_text(value).strip() or None
            elif name == "DESCRIPTION":
                cur["description"] = _ics_text(value).strip() or None
            elif name == "DTSTART":
                cur["start"] = _ics_dt(value, params)
            elif name == "DTEND":
                cur["end"] = _ics_dt(value, params)
            elif name == "CATEGORIES":
                label = _ics_text(value).split(",")[0].strip().lower()
                if label in CATEGORIES:
                    cur["category"] = label
        except ValueError:
            errors.append(f"unreadable {name}: {value}")
    return events, errors
