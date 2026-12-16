"""MdHabits: values/, penalties/, rewards/, tasks/, theme/<year>.md and weeks/<weekId>.md.

Frontmatter values are JSON literals. Points are *derived* from the ledger kept in the week notes:
``balance = last closed week's pointsAtWeekEnd + sum(ledger deltas of the weeks after it)``.
"""
from __future__ import annotations

import json
import re
import secrets
import string
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .common import (BadRequest, Doc, NotFound, jlit, md_files, parse_doc, read_text, write_atomic)

RECURRENCES = ("ADHOC", "DAILY", "WEEKLY", "DAYS_OF_WEEK", "MONTHLY", "HABIT")
SOURCES = ("TASK", "OBJECTIVE", "PENALTY", "REWARD", "ADJUSTMENT", "HABIT_MISS", "DEADLINE_MISS")
DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
HEALTH, INSTANCES, LEDGER = "## Health", "## Instances", "## Ledger"
SECTIONS = (HEALTH, INSTANCES, LEDGER)
_ALPHA = string.ascii_lowercase + string.digits
_CHECK = re.compile(r"-\s*\[\s*([xX]?)\s*]\s*(.*)")


def new_id(prefix: str) -> str:
    return prefix + "-" + "".join(secrets.choice(_ALPHA) for _ in range(8))


def week_id(d: Optional[date] = None) -> str:
    y, w, _ = (d or date.today()).isocalendar()
    return f"{y}-W{w:02d}"


def week_range(wid: str):
    m = re.fullmatch(r"(\d{4})-W(\d{2})", wid)
    if not m:
        raise BadRequest("week id must look like 2026-W41")
    start = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    return start, start + timedelta(days=6)


def _link(root: str, dir_: str, target: str, alias: str) -> str:
    prefix = (root.strip().strip("/") + "/") if root and root.strip().strip("/") else ""
    alias = (alias or "").replace("]]", "] ]").replace("\n", " ")
    return f"[[{prefix}{dir_}/{target}|{alias}]]" if alias else f"[[{prefix}{dir_}/{target}]]"


def _parse_link(link: str):
    link = link.strip()
    if not (link.startswith("[[") and link.endswith("]]")):
        return None
    inner = link[2:-2]
    path, _, name = inner.partition("|")
    file = path.rsplit("/", 1)[-1]
    ident = file.split("#", 1)[1] if "#" in file else (file[:-3] if file.endswith(".md") else file)
    return (ident.strip(), name) if ident.strip() else None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


class HabitsStore:
    def __init__(self, root: Path, link_root: Optional[str] = None):
        self.root = Path(root)
        self.link_root = link_root if link_root is not None else self._infer_link_root()

    def _infer_link_root(self) -> str:
        """The vault-relative folder the app puts in wikilinks, learned from the newest week note."""
        for p in sorted(md_files(self.root / "weeks"), reverse=True)[:5]:
            m = re.search(r"\[\[(.*?)/?(?:tasks|penalties|rewards|theme)/", read_text(p))
            if m:
                return m.group(1).rstrip("/")
        return self.root.name

    # ------------------------------------------------------------------ generic note entities
    def _dir(self, name: str) -> Path:
        return self.root / name

    def _read_dir(self, name: str, decode) -> list:
        out = []
        for p in md_files(self._dir(name)):
            try:
                v = decode(read_text(p))
            except Exception:
                v = None
            if v:
                out.append(v)
        return out

    def _find(self, name: str, ident: str, decode) -> dict:
        for v in self._read_dir(name, decode):
            if v["id"] == ident:
                return v
        raise NotFound(f"{name[:-1] if name.endswith('s') else name} {ident}")

    @staticmethod
    def _need(data: dict, key: str, typ=str):
        v = data.get(key)
        if v is None or (typ is str and not str(v).strip()):
            raise BadRequest(f"{key} is required")
        if typ is int:
            try:
                return int(v)
            except (TypeError, ValueError):
                raise BadRequest(f"{key} must be an integer")
        return str(v).strip() if typ is str else v

    # -- values / penalties / rewards ---------------------------------------------------------
    def _simple_decode(self, with_cost: bool):
        def decode(text: str):
            d = parse_doc(text)
            ident, name = d.get_json("id"), d.get_json("name")
            if not ident or not name:
                return None
            r = {"id": str(ident), "name": str(name), "description": d.body}
            if with_cost:
                c = d.get_json("cost")
                if not isinstance(c, int):
                    return None
                r["cost"] = c
            return r
        return decode

    def _simple_write(self, dir_: str, item: dict, with_cost: bool) -> None:
        d = Doc(had_frontmatter=True)
        d.set_raw("id", jlit(item["id"]))
        d.set_raw("name", jlit(item["name"]))
        if with_cost:
            d.set_raw("cost", jlit(item["cost"]))
        d.body = item["description"]
        write_atomic(self._dir(dir_) / f"{item['id']}.md", d.render())

    _SIMPLE = {"values": ("v", False), "penalties": ("p", True), "rewards": ("r", True)}

    def list_simple(self, kind: str) -> list:
        return sorted(self._read_dir(kind, self._simple_decode(self._SIMPLE[kind][1])), key=lambda i: i["name"].lower())

    def get_simple(self, kind: str, ident: str) -> dict:
        return self._find(kind, ident, self._simple_decode(self._SIMPLE[kind][1]))

    def save_simple(self, kind: str, data: dict, ident: Optional[str] = None) -> dict:
        prefix, cost = self._SIMPLE[kind]
        cur = self.get_simple(kind, ident) if ident else {"id": new_id(prefix), "name": "", "description": ""}
        item = {**cur, **{k: data[k] for k in ("name", "description") if k in data}}
        item["name"] = self._need(item, "name")
        if cost:
            item["cost"] = self._need({"cost": data.get("cost", cur.get("cost"))}, "cost", int)
            if item["cost"] < 0:
                raise BadRequest("cost must be >= 0")
        self._simple_write(kind, item, cost)
        return item

    def delete_simple(self, kind: str, ident: str) -> None:
        self.get_simple(kind, ident)
        (self._dir(kind) / f"{ident}.md").unlink()

    # -- tasks ---------------------------------------------------------------------------------
    @staticmethod
    def _decode_task(text: str):
        d = parse_doc(text)
        ident, title, pts = d.get_json("id"), d.get_json("title"), d.get_json("points")
        if not ident or not title or not isinstance(pts, int):
            return None
        rec = d.get_json("recurrence") or "WEEKLY"
        rec = "ADHOC" if rec == "ONCE" else rec
        if rec not in RECURRENCES:
            rec = "WEEKLY"
        hg = d.get_json("health_goal")
        return {
            "id": str(ident), "title": str(title), "points": pts, "recurrence": rec,
            "days": [x for x in (d.get_json("days") or []) if x in DAY_NAMES],
            "values": d.get_json("values") or [], "objectives": d.get_json("objectives") or [],
            "active": d.get_json("active") is not False,
            "habit_since": d.get_json("habit_since"), "done_on": d.get_json("done_on"),
            "reminder": d.get_json("reminder"), "due": d.get_json("due"),
            "due_missed": d.get_json("due_missed"),
            "health_goal": hg if isinstance(hg, dict) else None,
        }

    def list_tasks(self, active: Optional[bool] = None, recurrence: Optional[str] = None) -> list:
        res = self._read_dir("tasks", self._decode_task)
        if active is not None:
            res = [t for t in res if t["active"] == active]
        if recurrence:
            res = [t for t in res if t["recurrence"] == recurrence]
        return sorted(res, key=lambda t: t["title"].lower())

    def get_task(self, ident: str) -> dict:
        return self._find("tasks", ident, self._decode_task)

    def save_task(self, data: dict, ident: Optional[str] = None) -> dict:
        cur = self.get_task(ident) if ident else {
            "id": new_id("t"), "title": "", "points": None, "recurrence": "WEEKLY", "days": [], "values": [],
            "objectives": [], "active": True, "habit_since": None, "done_on": None, "reminder": None,
            "due": None, "due_missed": None, "health_goal": None}
        t = {**cur, **{k: v for k, v in data.items() if k in cur and k != "id"}}
        t["title"] = self._need(t, "title")
        t["points"] = self._need(t, "points", int)
        if t["recurrence"] not in RECURRENCES:
            raise BadRequest("recurrence must be one of " + ", ".join(RECURRENCES))
        t["days"] = [str(x).lower() for x in t["days"]]
        if any(x not in DAY_NAMES for x in t["days"]):
            raise BadRequest("days must be among " + ", ".join(DAY_NAMES))
        if t["recurrence"] == "DAYS_OF_WEEK" and not t["days"]:
            raise BadRequest("days is required for DAYS_OF_WEEK")
        if t["recurrence"] in ("DAILY", "DAYS_OF_WEEK", "HABIT") and not t["habit_since"] and not ident:
            t["habit_since"] = date.today().isoformat()
        for k in ("habit_since", "done_on", "due", "due_missed"):
            if t[k]:
                try:
                    date.fromisoformat(str(t[k]))
                except ValueError:
                    raise BadRequest(f"{k} must be YYYY-MM-DD")
        d = Doc(had_frontmatter=True)
        d.set_raw("id", jlit(t["id"]))
        d.set_raw("title", jlit(t["title"]))
        d.set_raw("points", jlit(t["points"]))
        d.set_raw("recurrence", jlit(t["recurrence"]))
        if t["days"]:
            d.set_raw("days", jlit([x for x in DAY_NAMES if x in t["days"]]))
        d.set_raw("values", jlit(list(t["values"])))
        d.set_raw("objectives", jlit(list(t["objectives"])))
        d.set_raw("active", jlit(bool(t["active"])))
        for key, k in (("habit_since", "habit_since"), ("health_goal", "health_goal"), ("done_on", "done_on"),
                       ("reminder", "reminder"), ("due", "due"), ("due_missed", "due_missed")):
            if t[k]:
                d.set_raw(key, jlit(t[k]))
        # keep keys we do not manage
        path = self._dir("tasks") / f"{t['id']}.md"
        if path.exists():
            old = parse_doc(read_text(path))
            for k, ls in old.blocks:
                if not d.has(k):
                    d.blocks.append((k, ls))
        write_atomic(path, d.render())
        return self.get_task(t["id"])

    def delete_task(self, ident: str) -> None:
        self.get_task(ident)
        (self._dir("tasks") / f"{ident}.md").unlink()

    # -- annual theme -------------------------------------------------------------------------
    @staticmethod
    def _decode_theme(text: str):
        d = parse_doc(text)
        ident, year, name = d.get_json("id"), d.get_json("year"), d.get_json("name")
        if not ident or not isinstance(year, int) or not name:
            return None
        objs = []
        for o in d.get_json("objectives") or []:
            if isinstance(o, dict) and o.get("id") and o.get("title") is not None:
                objs.append({"id": o["id"], "title": o["title"], "points": int(o.get("points", 0)),
                             "achieved": bool(o.get("achieved", False)), "achievedOn": o.get("achievedOn")})
        return {"id": str(ident), "year": year, "name": str(name), "description": d.body, "objectives": objs}

    def list_themes(self) -> list:
        return sorted(self._read_dir("theme", self._decode_theme), key=lambda t: t["year"])

    def get_theme(self, year: int) -> dict:
        for t in self.list_themes():
            if t["year"] == int(year):
                return t
        raise NotFound(f"theme {year}")

    def save_theme(self, year: int, data: dict) -> dict:
        year = int(year)
        try:
            cur = self.get_theme(year)
        except NotFound:
            cur = {"id": new_id("th"), "year": year, "name": "", "description": "", "objectives": []}
        t = {**cur, **{k: data[k] for k in ("name", "description", "objectives") if k in data}}
        t["name"] = self._need(t, "name")
        objs = []
        for o in t["objectives"]:
            if not str(o.get("title", "")).strip():
                raise BadRequest("every objective needs a title")
            objs.append({"id": o.get("id") or new_id("o"), "title": o["title"].strip(),
                         "points": int(o.get("points", 0)), "achieved": bool(o.get("achieved", False)),
                         "achievedOn": o.get("achievedOn")})
        if len(objs) > 3:
            raise BadRequest("a theme has exactly three objectives (at most 3 here)")
        t["objectives"] = objs
        d = Doc(had_frontmatter=True)
        d.set_raw("id", jlit(t["id"]))
        d.set_raw("year", jlit(year))
        d.set_raw("name", jlit(t["name"]))
        d.set_raw("objectives", jlit([{k: v for k, v in o.items() if not (k == "achievedOn" and v is None)}
                                      for o in objs]))
        d.body = t["description"]
        write_atomic(self._dir("theme") / f"{year}.md", d.render())
        return self.get_theme(year)

    def achieve_objective(self, year: int, objective_id: str, on: Optional[str] = None) -> dict:
        """Mark an objective achieved and credit its points to the ledger (once)."""
        theme = self.get_theme(year)
        obj = next((o for o in theme["objectives"] if o["id"] == objective_id), None)
        if not obj:
            raise NotFound(f"objective {objective_id}")
        if obj["achieved"]:
            raise BadRequest("objective already achieved")
        day = on or date.today().isoformat()
        obj["achieved"], obj["achievedOn"] = True, day
        self.save_theme(year, {"objectives": theme["objectives"]})
        self._add_event("OBJECTIVE", f"{year}#{obj['id']}", obj["title"], obj["points"], on_day=day)
        return self.get_theme(year)

    # ------------------------------------------------------------------ week notes
    def _week_path(self, wid: str) -> Path:
        week_range(wid)
        return self._dir("weeks") / f"{wid}.md"

    def week_ids(self) -> list:
        return sorted(p.stem for p in md_files(self._dir("weeks")) if re.fullmatch(r"\d{4}-W\d{2}", p.stem))

    def _load_week(self, wid: str, create: bool = False):
        """-> (Doc, sections) where sections maps None/heading -> list of raw lines."""
        path = self._week_path(wid)
        if path.exists():
            doc = parse_doc(read_text(path))
        elif create:
            doc = Doc(had_frontmatter=True)
            doc.set_raw("week", wid)
            doc.set_raw("closed", "false")
            prev = [w for w in self.week_ids() if w < wid]
            if prev or self.week_ids():
                doc.set_raw("pointsAtWeekStart", str(self.balance(before_week=wid)["balance"]))
        else:
            raise NotFound(f"week {wid}")
        sections: dict = {None: []}
        cur = None
        for ln in doc.body.split("\n"):
            if ln.strip() in SECTIONS:
                cur = ln.strip()
                sections.setdefault(cur, [])
            else:
                sections.setdefault(cur, []).append(ln)
        return doc, sections

    def _save_week(self, wid: str, doc: Doc, sections: dict) -> None:
        parts = []
        journal = "\n".join(sections.get(None, [])).strip()
        if journal:
            parts.append(journal)
        for h in SECTIONS:
            lines = [l for l in sections.get(h, []) if l.strip()]
            if lines:
                parts.append(h + "\n\n" + "\n".join(lines))
        doc.body = "\n\n".join(parts)
        write_atomic(self._week_path(wid), doc.render())

    def _decode_instance(self, line: str, wid: str):
        m = _CHECK.fullmatch(line.strip())
        if not m:
            return None
        rest = m.group(2)
        first = rest.find("|")
        second = rest.find("|", first + 1) if first >= 0 else -1
        last = rest.rfind("|")
        if first < 0 or second < 0 or last <= second:
            return None
        link = _parse_link(rest[second + 1:last])
        if not link:
            return None
        try:
            dates = [str(x) for x in json.loads(rest[last + 1:].strip())]
        except ValueError:
            dates = []
        completed_on = rest[:first].strip() or None
        return {"task_id": link[0], "title": link[1], "planned": rest[first + 1:second].strip() == "true",
                "completed": bool(m.group(1)), "completed_on": completed_on,
                "completed_dates": dates or ([completed_on] if completed_on and m.group(1) else [])}

    @staticmethod
    def _decode_event(line: str, wid: str):
        s = line.strip()
        if not s.startswith("- "):
            return None
        parts = s[2:].split(" | ")
        if len(parts) < 5:
            return None
        ref = " | ".join(parts[2:-2]).strip()
        if ref.startswith("[["):
            end = ref.find("]]")
            if end < 0:
                return None
            lk = _parse_link(ref[:end + 2])
            if not lk:
                return None
            ref_id, label = lk[0] + ref[end + 2:].strip(), lk[1]
        else:
            ref_id, label = ref, ""
        try:
            delta = int(parts[-2].strip())
        except ValueError:
            return None
        if parts[1].strip() not in SOURCES:
            return None
        return {"id": parts[-1].strip(), "timestamp": parts[0].strip(), "week": wid, "source": parts[1].strip(),
                "ref_id": ref_id, "label": label, "delta": delta}

    @staticmethod
    def _decode_health(line: str):
        s = line.strip()
        if not s.startswith("- "):
            return None
        parts = [p.strip() for p in s[2:].split("|")]
        try:
            day = date.fromisoformat(parts[0]).isoformat()
        except ValueError:
            return None
        vals = {p.split(":", 1)[0].strip(): p.split(":", 1)[1].strip() for p in parts[1:] if ":" in p}
        out = {"date": day, "steps": None, "sleep_min": None, "weight_kg": None}
        for k, cast in (("steps", int), ("sleep_min", int), ("weight_kg", float)):
            try:
                out[k] = cast(vals[k]) if k in vals else None
            except ValueError:
                pass
        return out

    def get_week(self, wid: str, full: bool = True) -> dict:
        doc, sec = self._load_week(wid)
        closed = doc.get_json("closed") is True and doc.get_int("pointsAtWeekEnd") is not None
        review = None
        if any(doc.has(k) for k in ("planned", "submittedAt", "feeling", "progress", "stats", "ratings")) \
                or "\n".join(sec.get(None, [])).strip():
            review = {"journal": "\n".join(sec.get(None, [])).strip(), "feeling": doc.get_json("feeling") or "",
                      "planned": doc.get_json("planned") or [], "progress": doc.get_json("progress") or {},
                      "stats": doc.get_json("stats"), "submitted_at": doc.get_json("submittedAt")}
        res = {"week": wid, "closed": closed, "points_at_week_start": doc.get_int("pointsAtWeekStart"),
               "points_at_week_end": doc.get_int("pointsAtWeekEnd") if closed else None, "review": review}
        if full:
            res["instances"] = [i for i in (self._decode_instance(l, wid) for l in sec.get(INSTANCES, [])) if i]
            res["ledger"] = [e for e in (self._decode_event(l, wid) for l in sec.get(LEDGER, [])) if e]
            res["health"] = [h for h in (self._decode_health(l) for l in sec.get(HEALTH, [])) if h]
        return res

    def list_weeks(self) -> list:
        return [self.get_week(w, full=False) for w in self.week_ids()]

    # ------------------------------------------------------------------ points
    def ledger(self, week: Optional[str] = None, source: Optional[str] = None) -> list:
        weeks = [week] if week else self.week_ids()
        events = []
        for w in weeks:
            events += self.get_week(w)["ledger"]
        if source:
            events = [e for e in events if e["source"] == source]
        return sorted(events, key=lambda e: e["timestamp"])

    def balance(self, before_week: Optional[str] = None) -> dict:
        """Derived balance: closed-week checkpoint + the ledger of the weeks after it."""
        ids = [w for w in self.week_ids() if before_week is None or w < before_week]
        base, since = 0, None
        for w in reversed(ids):
            wk = self.get_week(w, full=False)
            if wk["closed"] and wk["points_at_week_end"] is not None:
                base, since = wk["points_at_week_end"], w
                break
        total = base
        for w in ids:
            if since and w <= since:
                continue
            total += sum(e["delta"] for e in self.get_week(w)["ledger"])
        return {"balance": total, "checkpoint_week": since, "checkpoint": base}

    def _add_event(self, source: str, ref_id: str, label: str, delta: int, on_day: Optional[str] = None,
                   dir_: Optional[str] = None) -> dict:
        day = on_day or date.today().isoformat()
        wid = week_id(date.fromisoformat(day))
        doc, sec = self._load_week(wid, create=True)
        if doc.get_json("closed") is True and doc.get_int("pointsAtWeekEnd") is not None:
            raise BadRequest(f"week {wid} is closed (read-only)")
        eid = new_id("L")
        dirs = {"TASK": "tasks", "HABIT_MISS": "tasks", "DEADLINE_MISS": "tasks", "PENALTY": "penalties",
                "REWARD": "rewards", "OBJECTIVE": "theme"}
        d = dirs.get(source)
        if d:
            base, _, suffix = ref_id.partition("@")
            if source == "OBJECTIVE":
                reference = _link(self.link_root, d, base, label)
            else:
                reference = _link(self.link_root, d, base, label) + (f"@{suffix}" if suffix else "")
        else:
            reference = ref_id
        sec.setdefault(LEDGER, []).append(f"- {_now()} | {source} | {reference} | {delta} | {eid}")
        self._save_week(wid, doc, sec)
        return {"id": eid, "week": wid, "source": source, "ref_id": ref_id, "label": label, "delta": delta}

    def adjust(self, delta: int, note: str, on: Optional[str] = None) -> dict:
        if not str(note).strip():
            raise BadRequest("note is required")
        return self._add_event("ADJUSTMENT", str(note).strip().replace("\n", " "), "", int(delta), on)

    def redeem_reward(self, reward_id: str, on: Optional[str] = None) -> dict:
        r = self.get_simple("rewards", reward_id)
        if self.balance()["balance"] < r["cost"]:
            raise BadRequest("not enough points")
        return self._add_event("REWARD", r["id"], r["name"], -r["cost"], on)

    def apply_penalty(self, penalty_id: str, on: Optional[str] = None) -> dict:
        p = self.get_simple("penalties", penalty_id)
        return self._add_event("PENALTY", p["id"], p["name"], -p["cost"], on)

    # ------------------------------------------------------------------ completing tasks
    def complete_task(self, task_id: str, on: Optional[str] = None, undo: bool = False) -> dict:
        """Check a task off for *on* (default today) and credit its points; ``undo`` reverses it."""
        t = self.get_task(task_id)
        day = on or date.today().isoformat()
        try:
            dd = date.fromisoformat(day)
        except ValueError:
            raise BadRequest("date must be YYYY-MM-DD")
        wid = week_id(dd)
        doc, sec = self._load_week(wid, create=not undo)
        if doc.get_json("closed") is True and doc.get_int("pointsAtWeekEnd") is not None:
            raise BadRequest(f"week {wid} is closed (read-only)")
        per_day = t["recurrence"] in ("DAILY", "DAYS_OF_WEEK", "HABIT")
        lines = sec.setdefault(INSTANCES, [])
        idx = next((i for i, l in enumerate(lines)
                    if (inst := self._decode_instance(l, wid)) and inst["task_id"] == task_id), None)
        inst = self._decode_instance(lines[idx], wid) if idx is not None else {
            "task_id": task_id, "title": t["title"], "planned": False, "completed": False,
            "completed_on": None, "completed_dates": []}
        dates = list(inst["completed_dates"])
        if undo:
            if per_day:
                if day not in dates:
                    raise BadRequest("task was not completed that day")
                dates.remove(day)
            elif not inst["completed"]:
                raise BadRequest("task is not completed")
            else:
                dates = []
            inst["completed"] = bool(dates) if per_day else False
        else:
            if day in dates and per_day or (not per_day and inst["completed"]):
                raise BadRequest("task already completed")
            dates.append(day)
            inst["completed"] = True
        inst["completed_dates"] = sorted(dates)
        inst["completed_on"] = inst["completed_dates"][-1] if inst["completed_dates"] else None
        box = "[x]" if inst["completed"] else "[ ]"
        on_part = f"{inst['completed_on']} " if inst["completed_on"] else ""
        line = (f"- {box} {on_part}| {str(inst['planned']).lower()} | "
                f"{_link(self.link_root, 'tasks', task_id, t['title'])} | {json.dumps(inst['completed_dates'], separators=(',', ':'))}")
        if idx is None:
            lines.append(line)
        else:
            lines[idx] = line
        if undo:
            led = sec.get(LEDGER, [])
            for i in range(len(led) - 1, -1, -1):
                e = self._decode_event(led[i], wid)
                if e and e["source"] == "TASK" and e["ref_id"] == task_id:
                    del led[i]
                    break
            self._save_week(wid, doc, sec)
            return {"task": task_id, "date": day, "completed": inst["completed"], "points": -t["points"]}
        self._save_week(wid, doc, sec)
        ev = self._add_event("TASK", task_id, t["title"], t["points"], day)
        if t["recurrence"] in ("ADHOC", "MONTHLY") and not undo:
            self.save_task({"done_on": day}, task_id)
        return {"task": task_id, "date": day, "completed": True, "points": t["points"], "event": ev}

    # ------------------------------------------------------------------ review / journal
    def save_review(self, wid: str, data: dict) -> dict:
        doc, sec = self._load_week(wid, create=True)
        if doc.get_json("closed") is True and doc.get_int("pointsAtWeekEnd") is not None:
            raise BadRequest(f"week {wid} is closed (read-only)")
        if "journal" in data:
            sec[None] = str(data["journal"]).strip().split("\n")
        if "feeling" in data:
            doc.set_raw("feeling", jlit(data["feeling"]) if data["feeling"] else None)
        if "planned" in data:
            doc.set_raw("planned", jlit(list(data["planned"])))
        if "progress" in data:
            doc.set_raw("progress", jlit(dict(data["progress"])))
        if data.get("submit"):
            doc.set_raw("submittedAt", jlit(_now()))
        self._save_week(wid, doc, sec)
        return self.get_week(wid)

    def add_health(self, day: str, steps: Optional[int] = None, sleep_min: Optional[int] = None,
                   weight_kg: Optional[float] = None) -> dict:
        d = date.fromisoformat(day).isoformat()
        wid = week_id(date.fromisoformat(d))
        doc, sec = self._load_week(wid, create=True)
        rows = {h["date"]: h for h in (self._decode_health(l) for l in sec.get(HEALTH, [])) if h}
        row = rows.get(d, {"date": d, "steps": None, "sleep_min": None, "weight_kg": None})
        for k, v in (("steps", steps), ("sleep_min", sleep_min), ("weight_kg", weight_kg)):
            if v is not None:
                row[k] = v
        rows[d] = row

        def fmt(r):
            parts = [r["date"]]
            if r["steps"] is not None:
                parts.append(f"steps: {r['steps']}")
            if r["sleep_min"] is not None:
                parts.append(f"sleep_min: {r['sleep_min']}")
            if r["weight_kg"] is not None:
                w = r["weight_kg"]
                parts.append(f"weight_kg: {int(w) if float(w).is_integer() else w}")
            return "- " + " | ".join(parts)
        sec[HEALTH] = [fmt(r) for _, r in sorted(rows.items())]
        self._save_week(wid, doc, sec)
        return row
