"""MdBible: Bible text, marginalia/highlights, notes, reading plans, settings.

Layout (every folder is configurable in ``mdbible-settings.md``)::

    <vault>/bible/<ID>/<NN. Book>/<Sigla NN>.md     text (read-only here, like the app)
    <vault>/bible/footnotes/<book>/<Sigla NN>.md    marginalia + ``highlight::`` colours
    <vault>/notes/**.md                             notes (type: bible-note)
    <vault>/plans/<plan>.md                         reading plans (checkbox lists)
    <vault>/mdbible-settings.md
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import canon
from .common import (BadRequest, Conflict, Doc, NotFound, fold_accents, inline_list, inside, md_files,
                     parse_doc, quote, read_text, safe_filename, write_atomic)

COLORS = {"yellow": "yellow", "amarelo": "yellow", "amarillo": "yellow", "green": "green", "verde": "green",
          "blue": "blue", "azul": "blue", "pink": "pink", "rosa": "pink"}
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_VERSE_PATTERNS = [re.compile(p) for p in (
    r"^\*\*(\d+)\*\*[.)]?\s*(.*)$", r"^(\d+)[.)]\s+(.*)$", r"^(\d+)\s+(\S.*)$", r"^(\d+)$")]
_HEAD_NUM = re.compile(r"^#{3,6}\s*(\d+)\s*$")
_ANCHOR = re.compile(r"\s*\^[\w-]+\s*$")
_FOOTDEF = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
_WIKI = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_PROSE_REF = re.compile(r"(?<![\w])([1-3]?\s?[^\W\d_]+\.?)\s+(\d{1,3})\s*[:.]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?")
_KEEP = "__keep__"


def _chapter_of(stem: str) -> Optional[int]:
    """The chapter is the number at the end of the file name, and nowhere else."""
    m = re.search(r"(\d+)$", stem)
    return int(m.group(1)) if m else None


class BibleStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    # ------------------------------------------------------------------ settings
    @property
    def settings_path(self) -> Path:
        return self.root / "mdbible-settings.md"

    def settings(self) -> dict:
        d = parse_doc(read_text(self.settings_path)) if self.settings_path.exists() else Doc()
        g = lambda k, default=None: d.get(k, default)

        def b(k, default):
            v = d.get_bool(k)
            return default if v is None else v
        return {
            "language": g("language", "pt"), "theme": g("theme", "system"), "translation": g("translation"),
            "plan": g("plan"), "onboarding_complete": b("onboarding_complete", False),
            "last_read": g("last_read"),
            "recent_chapters": [x.strip() for x in (g("recent_chapters") or "").split(",") if x.strip()],
            "font_size": d.get_int("font_size"), "verse_layout": g("verse_layout", "verse"),
            "text_margin": g("text_margin", "medium"), "justify_text": b("justify_text", False),
            "show_verse_numbers": b("show_verse_numbers", True), "show_marginalia": b("show_marginalia", True),
            "show_backlinks": b("show_backlinks", True), "copy_plain_text": b("copy_plain_text", True),
            "reminder_time": g("reminder_time"),
            "bible_folder": g("bible_folder", "bible"), "notes_folder": g("notes_folder", "notes"),
            "plans_folder": g("plans_folder", "plans"), "chapter_notes_folder": g("chapter_notes_folder"),
            "footnotes_folder": g("footnotes_folder"),
        }

    def update_settings(self, data: dict) -> dict:
        """Edit known keys; other keys in the file are kept as found. Folder keys do not move files."""
        cur = self.settings()
        unknown = [k for k in data if k not in cur]
        if unknown:
            raise BadRequest("unknown setting(s): " + ", ".join(unknown))
        d = parse_doc(read_text(self.settings_path)) if self.settings_path.exists() else Doc(had_frontmatter=True)
        for k, v in data.items():
            if v is None or v == "":
                d.set_raw(k, None)
            elif isinstance(v, bool):
                d.set_raw(k, "true" if v else "false")
            elif isinstance(v, list):
                d.set_raw(k, ", ".join(map(str, v)) if v else None)
            elif isinstance(v, int):
                d.set_raw(k, str(v))
            else:
                d.set_raw(k, quote(str(v)) if k == "reminder_time" or ":" in str(v) else str(v))
        if not d.blocks:
            d.set_raw("language", "pt")
        write_atomic(self.settings_path, d.render())
        return self.settings()

    def _folder(self, key: str, default: str) -> Path:
        return inside(self.root, self.root / (self.settings().get(key) or default))

    @property
    def bible_dir(self) -> Path:
        return self._folder("bible_folder", "bible")

    @property
    def notes_dir(self) -> Path:
        return self._folder("notes_folder", "notes")

    @property
    def plans_dir(self) -> Path:
        return self._folder("plans_folder", "plans")

    @property
    def footnotes_dir(self) -> Path:
        f = self.settings().get("footnotes_folder")
        return inside(self.root, self.root / f) if f else self.bible_dir / "footnotes"

    # ------------------------------------------------------------------ canon
    def books(self) -> list:
        return [b.to_dict() for b in canon.BOOKS]

    def parse_reference(self, text: str, lang: str = "pt") -> dict:
        ref = canon.parse_ref(text)
        if not ref:
            raise BadRequest(f"cannot read reference: {text}")
        ref["written"] = canon.format_ref(ref["book"], ref["chapter"], ref["verse_start"], ref["verse_end"],
                                          ref["chapter_end"])
        ref["display"] = canon.display_ref(ref, lang)
        return ref

    # ------------------------------------------------------------------ translations
    def _translation_dir(self, tid: str) -> Path:
        p = inside(self.bible_dir, self.bible_dir / tid)
        if not p.is_dir() or p == self.footnotes_dir:
            raise NotFound(f"translation {tid}")
        return p

    def _chapter_index(self, tdir: Path) -> dict:
        """{(book_code, chapter): Path}. Folder per book or flat; any naming the app accepts."""
        idx: dict = {}
        for p in sorted(tdir.rglob("*.md")):
            if p.name.lower() == "version.md" or ".sync-conflict-" in p.name:
                continue
            ch = _chapter_of(p.stem)
            if ch is None:
                continue
            book = None
            if p.parent != tdir:
                book = canon.find_book(canon.strip_order_prefix(p.parent.name))
            if not book:
                prefix = canon.strip_order_prefix(re.sub(r"\d+$", "", p.stem).strip(" -_"))
                book = canon.find_book(prefix) if prefix else None
            if not book or ch > book.chapters + 10:
                continue
            idx.setdefault((book.code, ch), p)
        return idx

    def translations(self) -> list:
        res = []
        if not self.bible_dir.is_dir():
            return res
        for p in sorted(self.bible_dir.iterdir(), key=lambda p: p.name.lower()):
            if not p.is_dir() or p.name == "footnotes" or p == self.footnotes_dir:
                continue
            idx = self._chapter_index(p)
            if not idx:
                continue
            meta = {}
            vf = p / "version.md"
            if vf.exists():
                d = parse_doc(read_text(vf))
                meta = {k: d.get(k) for k in ("name", "id", "version", "language", "copyright")}
            res.append({"id": p.name, "name": meta.get("name") or p.name, "abbr": meta.get("id") or p.name,
                        "version": meta.get("version"), "language": meta.get("language"),
                        "chapters": len(idx)})
        return res

    def _default_translation(self) -> str:
        t = self.settings().get("translation")
        if t and (self.bible_dir / t).is_dir():
            return t
        ts = self.translations()
        if not ts:
            raise NotFound("no translation in the Bible folder")
        return ts[0]["id"]

    @staticmethod
    def _book(code: str) -> canon.Book:
        b = canon.find_book(code)
        if not b:
            raise NotFound(f"book {code}")
        return b

    def book_chapters(self, tid: str, book: str) -> list:
        """Chapters the version actually has for a book."""
        b = self._book(book)
        idx = self._chapter_index(self._translation_dir(tid))
        return sorted(c for (code, c) in idx if code == b.code)

    # ------------------------------------------------------------------ chapter text
    @staticmethod
    def parse_chapter_text(text: str) -> dict:
        """Forgiving reader: verses numbered ``1.``/``1``/``1)``/``**1**`` or by a small heading."""
        d = parse_doc(text)
        verses: list = []
        notes: dict = {}
        pending_break = False
        for raw in d.body.split("\n"):
            line = raw.rstrip()
            if not line.strip():
                pending_break = True
                continue
            fd = _FOOTDEF.match(line.strip())
            if fd:
                notes[fd.group(1)] = fd.group(2).strip()
                continue
            hn = _HEAD_NUM.match(line.strip())
            if hn:
                verses.append({"number": int(hn.group(1)), "text": "", "paragraph_break": pending_break})
                pending_break = False
                continue
            if re.match(r"^#{1,6}\s", line):
                pending_break = True  # chapter title / section heading
                continue
            m = None
            for pat in _VERSE_PATTERNS:
                m = pat.match(line.strip())
                if m:
                    break
            if m:
                txt = _ANCHOR.sub("", m.group(2) if m.lastindex >= 2 else "")
                verses.append({"number": int(m.group(1)), "text": txt.strip(), "paragraph_break": pending_break})
                pending_break = False
                continue
            if verses:  # a line that starts no verse joins the verse above it
                v = verses[-1]
                add = _ANCHOR.sub("", line.strip())
                v["text"] = (v["text"] + "\n" + add) if v["text"] else add
            pending_break = False
        return {"verses": verses, "footnotes": notes}

    def chapter(self, book: str, chapter: int, translation: Optional[str] = None,
                verse_start: Optional[int] = None, verse_end: Optional[int] = None) -> dict:
        b = self._book(book)
        tid = translation or self._default_translation()
        path = self._chapter_index(self._translation_dir(tid)).get((b.code, int(chapter)))
        if not path:
            raise NotFound(f"{tid} has no {b.code} {chapter}")
        res = self.parse_chapter_text(read_text(path))
        verses = res["verses"]
        if verse_start:
            hi = verse_end or verse_start
            verses = [v for v in verses if verse_start <= v["number"] <= hi]
        marks = self.chapter_footnotes(b.code, int(chapter))
        for v in verses:
            mk = marks.get(v["number"])
            v["highlight"] = mk["highlight"] if mk else None
            v["marginalia"] = mk["note"] if mk and mk["note"] else None
        return {"translation": tid, "book": b.code, "book_name": b.pt, "chapter": int(chapter),
                "file": str(path.relative_to(self.root)).replace("\\", "/"), "verses": verses,
                "footnotes": res["footnotes"]}

    def passage(self, ref: str, translation: Optional[str] = None) -> dict:
        """Fetch ``jhn 3:16-18`` / ``João 3.16`` / ``gen 1-2``."""
        r = canon.parse_ref(ref)
        if not r:
            raise BadRequest(f"cannot read reference: {ref}")
        out = [self.chapter(code, ch, translation, r["verse_start"], r["verse_end"])
               for code, ch in canon.expand_chapters(r)]
        return {"reference": canon.format_ref(r["book"], r["chapter"], r["verse_start"], r["verse_end"],
                                              r["chapter_end"]), "chapters": out}

    def compare(self, ref: str) -> list:
        """The same verse(s) in every version (a missing one says so)."""
        res = []
        for t in self.translations():
            try:
                res.append({"translation": t["id"], "passage": self.passage(ref, t["id"])})
            except NotFound:
                res.append({"translation": t["id"], "passage": None})
        return res

    def copy_verse(self, ref: str, translation: Optional[str] = None, plain: Optional[bool] = None) -> str:
        """The clipboard text: Markdown callout, or plain text with a reference under it."""
        r = canon.parse_ref(ref)
        if not r or not r["verse_start"]:
            raise BadRequest("copy_verse needs a verse reference like jhn 3:16")
        tid = translation or self._default_translation()
        ch = self.chapter(r["book"], r["chapter"], tid, r["verse_start"], r["verse_end"])
        if not ch["verses"]:
            raise NotFound("verse not found")
        if plain is None:
            plain = self.settings()["copy_plain_text"]
        if plain:
            body = " ".join(v["text"].replace("\n", " ") for v in ch["verses"])
            return f"{body}\n— {canon.display_ref(r, self.settings()['language'])} ({tid})"
        b = canon.BY_CODE[r["book"]]
        target = ch["file"].rsplit(".md", 1)[0]
        span = f"{r['verse_start']}" + (f"-{r['verse_end']}" if r["verse_end"] != r["verse_start"] else "")
        lines = [f"> [!bible] [[{target}#{span}|{b.abbr} {r['chapter']}:{span} {tid}]]"]
        multi = len(ch["verses"]) > 1
        for v in ch["verses"]:
            lines.append(("> " + (f"**{v['number']}** " if multi else "") + v["text"]).replace("\n", "\n> "))
        return "\n".join(lines)

    def search(self, q: str, translation: Optional[str] = None, book: Optional[str] = None, limit: int = 50) -> dict:
        """Every word of *q* must be in the verse (case/accents ignored)."""
        words = fold_accents(q).lower().split()
        if not words:
            raise BadRequest("q is required")
        pats = [re.compile(r"(?<!\w)" + re.escape(w) + r"(?!\w)") for w in words]
        tid = translation or self._default_translation()
        idx = self._chapter_index(self._translation_dir(tid))
        want = self._book(book).code if book else None
        order = {b.code: b.order for b in canon.BOOKS}
        hits = []
        for (code, ch), path in sorted(idx.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])):
            if want and code != want:
                continue
            for v in self.parse_chapter_text(read_text(path))["verses"]:
                hay = fold_accents(v["text"]).lower()
                if all(pt.search(hay) for pt in pats):
                    hits.append({"reference": canon.format_ref(code, ch, v["number"]), "text": v["text"]})
                    if len(hits) >= limit:
                        return {"translation": tid, "truncated": True, "results": hits}
        return {"translation": tid, "truncated": False, "results": hits}

    # ------------------------------------------------------------------ marginalia & highlights
    def _footnote_files(self) -> dict:
        res = {}
        if self.footnotes_dir.is_dir():
            for p in md_files(self.footnotes_dir, recursive=True):
                d = parse_doc(read_text(p))
                b, c = canon.find_book(d.get("book") or ""), d.get_int("chapter")
                if b and c:
                    res.setdefault((b.code, c), p)
        return res

    @staticmethod
    def _split_footnote_sections(body: str):
        """-> (preamble_lines, [(verse, [lines])]) split on ``###### N`` headings."""
        pre, secs, cur = [], [], None
        for ln in body.split("\n"):
            m = re.match(r"^#{6}\s+(\d+)\s*$", ln)
            if m:
                cur = (int(m.group(1)), [])
                secs.append(cur)
            elif cur is None:
                pre.append(ln)
            else:
                cur[1].append(ln)
        return pre, secs

    @staticmethod
    def _section_fields(lines: list):
        color, rest = None, []
        for ln in lines:
            m = re.match(r"^\s*highlight::\s*(\S+)\s*$", ln)
            if m and color is None and COLORS.get(m.group(1).lower()):
                color = COLORS[m.group(1).lower()]
            else:
                rest.append(ln)
        return color, "\n".join(rest).strip()

    def chapter_footnotes(self, book: str, chapter: int) -> dict:
        p = self._footnote_files().get((self._book(book).code, int(chapter)))
        if not p:
            return {}
        _, secs = self._split_footnote_sections(parse_doc(read_text(p)).body)
        out = {}
        for verse, lines in secs:
            color, note = self._section_fields(lines)
            out[verse] = {"verse": verse, "highlight": color, "note": note}
        return out

    def set_footnote(self, book: str, chapter: int, verse: int, note: Optional[str] = None,
                     highlight: Optional[str] = _KEEP) -> dict:
        """Write the marginal note and/or colour of one verse (shared by every version).

        ``note=None`` keeps the note; ``highlight=None`` clears the colour. Prose/properties the file
        already holds are kept; the file is deleted when its last note and colour go.
        """
        b = self._book(book)
        chapter, verse = int(chapter), int(verse)
        if highlight not in (None, _KEEP) and highlight.lower() not in COLORS:
            raise BadRequest("highlight must be yellow, green, blue or pink")
        path = self._footnote_files().get((b.code, chapter))
        if path:
            d = parse_doc(read_text(path))
            pre, secs = self._split_footnote_sections(d.body)
        else:
            d = Doc(had_frontmatter=True)
            d.set_raw("type", "bible-footnotes")
            d.set_raw("book", b.code)
            d.set_raw("chapter", str(chapter))
            pre, secs = [], []
            path = self.footnotes_dir / b.folder_name() / b.file_name(chapter)
        cur = next((s for s in secs if s[0] == verse), None)
        color, text = self._section_fields(cur[1]) if cur else (None, "")
        if note is not None:
            text = " ".join(note.split())
        if highlight != _KEEP:
            color = COLORS[highlight.lower()] if highlight else None
        secs = [s for s in secs if s[0] != verse]
        if color or text:
            secs.append((verse, ([f"highlight:: {color}"] if color else []) + ([text] if text else [])))
        secs.sort(key=lambda s: s[0])
        if not secs and not "\n".join(pre).strip():
            if path.exists():
                path.unlink()
            return {"verse": verse, "highlight": None, "note": ""}
        body = "\n".join(pre).rstrip()
        for v, ls in secs:
            body += ("\n\n" if body else "") + f"###### {v}\n" + "\n".join(ls).strip("\n")
        d.body = body
        write_atomic(path, d.render())
        return {"verse": verse, "highlight": color, "note": text}

    # ------------------------------------------------------------------ notes
    def _note_files(self) -> list:
        base = self.notes_dir
        ex = [e for e in (self.plans_dir, self.footnotes_dir, self.bible_dir) if e != base]
        return [p for p in md_files(base, recursive=True)
                if not any(e == p.parent or e in p.parents for e in ex)]

    def _note_id(self, p: Path) -> str:
        return str(p.relative_to(self.notes_dir).with_suffix("")).replace("\\", "/")

    def _decode_note(self, p: Path) -> dict:
        d = parse_doc(read_text(p))
        title = d.get("title")
        if not title:
            m = re.search(r"^#\s+(.+)$", d.body, re.M)
            title = m.group(1).strip() if m else p.stem
        cites = []
        for m in _WIKI.finditer(d.body):
            r = canon.parse_ref(m.group(1))
            if r:
                cites.append(canon.format_ref(r["book"], r["chapter"], r["verse_start"], r["verse_end"], r["chapter_end"]))
        for m in _PROSE_REF.finditer(d.body):
            r = canon.parse_ref(m.group(0))
            if r:
                cites.append(canon.format_ref(r["book"], r["chapter"], r["verse_start"], r["verse_end"]))
        nid = self._note_id(p)
        return {"id": nid, "title": title, "created": d.get("created"), "updated": d.get("updated"),
                "tags": d.get_list("tags"), "passage": d.get("passage"), "chapter_note": bool(d.get("passage")),
                "cites": sorted(set(cites)), "body": d.body, "folder": nid.rpartition("/")[0]}

    @staticmethod
    def _covers(cite: str, want: dict) -> bool:
        r = canon.parse_ref(cite)
        if not r or r["book"] != want["book"] or r["chapter"] != want["chapter"]:
            return False
        if not want["verse_start"] or not r["verse_start"]:
            return True
        return not (r["verse_end"] < want["verse_start"] or r["verse_start"] > want["verse_end"])

    def list_notes(self, folder: Optional[str] = None, tag: Optional[str] = None, q: Optional[str] = None,
                   cites: Optional[str] = None) -> list:
        """Search looks through *folder* and every folder below it, as one flat list."""
        words = fold_accents(q or "").lower().split()
        want = None
        if cites:
            want = canon.parse_ref(cites)
            if not want:
                raise BadRequest("cites must be a reference like jhn 3:16")
        res = []
        for p in self._note_files():
            n = self._decode_note(p)
            if folder and not (n["folder"] == folder.strip("/") or n["folder"].startswith(folder.strip("/") + "/")):
                continue
            if tag and tag not in n["tags"]:
                continue
            if words:
                hay = fold_accents(" ".join([n["title"], p.stem, " ".join(n["tags"]), n["body"]])).lower()
                if not all(w in hay for w in words):
                    continue
            if want and not any(self._covers(c, want) for c in n["cites"]):
                continue
            n = dict(n)
            n["excerpt"] = n.pop("body")[:200]
            res.append(n)
        return sorted(res, key=lambda n: n["title"].lower())

    def _note_path(self, note_id: str) -> Path:
        p = inside(self.notes_dir, self.notes_dir / (note_id + ".md"))
        if not p.is_file():
            raise NotFound(f"note {note_id}")
        return p

    def get_note(self, note_id: str) -> dict:
        return self._decode_note(self._note_path(note_id))

    def _unique_path(self, folder: Path, title: str) -> Path:
        name = safe_filename(title)
        taken = {p.stem.lower() for p in self._note_files()}
        cand, n = name, 2
        while cand.lower() in taken:
            cand, n = f"{name}-{n}", n + 1
        return folder / f"{cand}.md"

    def create_note(self, data: dict) -> dict:
        title = str(data.get("title", "")).strip()
        if not title:
            raise BadRequest("title is required")
        folder = inside(self.notes_dir, self.notes_dir / str(data.get("folder") or "").strip("/"))
        today = date.today().isoformat()
        d = Doc(had_frontmatter=True)
        d.set_raw("type", "bible-note")
        d.set_raw("title", quote(title))
        d.set_raw("created", today)
        d.set_raw("updated", today)
        if data.get("tags"):
            d.set_raw("tags", inline_list(data["tags"]))
        d.body = str(data.get("body", ""))
        path = self._unique_path(folder, title)
        write_atomic(path, d.render())
        return self._decode_note(path)

    def update_note(self, note_id: str, data: dict) -> dict:
        """Edit title/body/tags. A new title renames the file (links in other notes are not rewritten)."""
        p = self._note_path(note_id)
        d = parse_doc(read_text(p))
        is_chapter_note = bool(d.get("passage"))
        if "title" in data:
            t = str(data["title"]).strip()
            if not t:
                raise BadRequest("title cannot be empty")
            d.set_raw("title", quote(t))
        if "tags" in data:
            d.set_raw("tags", inline_list(data["tags"]) if data["tags"] else None)
        if "body" in data:
            d.body = str(data["body"])
        if not d.has("type"):
            d.blocks.insert(0, ("type", ["type: bible-note"]))
        if not d.has("created"):
            d.set_raw("created", date.today().isoformat())
        d.set_raw("updated", date.today().isoformat())
        target = p
        if "title" in data and not is_chapter_note and safe_filename(str(data["title"])) != p.stem:
            target = self._unique_path(p.parent, str(data["title"]))
        write_atomic(target, d.render())
        if target != p:
            p.unlink()
        return self._decode_note(target)

    def delete_note(self, note_id: str) -> None:
        self._note_path(note_id).unlink()

    def chapter_notebook(self, book: str, chapter: int, translation: Optional[str] = None,
                         body: Optional[str] = None) -> dict:
        """The one note tied to a chapter: named ``psa-23``; its ``passage`` links the chapter file."""
        b = self._book(book)
        chapter = int(chapter)
        s = self.settings()
        path = self.notes_dir / (s.get("chapter_notes_folder") or "") / f"{b.code}-{chapter}.md"
        if path.exists():
            return self.update_note(self._note_id(path), {"body": body}) if body is not None else self._decode_note(path)
        tid = translation or self._default_translation()
        target = self._chapter_index(self._translation_dir(tid)).get((b.code, chapter))
        link = (target.relative_to(self.root).with_suffix("").as_posix() if target else
                f"{self.bible_dir.relative_to(self.root).as_posix()}/{tid}/{b.folder_name()}/{b.file_name(chapter)[:-3]}")
        today = date.today().isoformat()
        d = Doc(had_frontmatter=True)
        d.set_raw("type", "bible-note")
        d.set_raw("passage", f'"[[{link}]]"')
        d.set_raw("created", today)
        d.set_raw("updated", today)
        d.body = body or ""
        write_atomic(path, d.render())
        return self._decode_note(path)

    def backlinks(self, ref: str) -> list:
        """Notes citing a verse/chapter (the reader's chips under a verse)."""
        return self.list_notes(cites=ref)

    # ------------------------------------------------------------------ plans
    def _plan_path(self, plan_id: str) -> Path:
        p = inside(self.plans_dir, self.plans_dir / (plan_id + ".md"))
        if not p.is_file():
            raise NotFound(f"plan {plan_id}")
        return p

    @staticmethod
    def _parse_days(body: str) -> list:
        days = []
        for ln in body.split("\n"):
            m = re.match(r"^- \[( |x|X)\]\s+(\d{4}-\d{2}-\d{2})\s*[—–-]\s*(.*)$", ln)
            if m:
                days.append({"date": m.group(2), "done": m.group(1) != " ", "reading": m.group(3).strip(), "_read": []})
                continue
            m = re.match(r"^\s+-\s+read::\s*(.*)$", ln)
            if m and days:
                days[-1]["_read"].append(m.group(1).strip())
        for dd in days:
            dd["read"] = ", ".join(dd.pop("_read"))
        return days

    def _decode_plan(self, p: Path, with_days: bool = True) -> dict:
        d = parse_doc(read_text(p))
        days = self._parse_days(d.body)
        done = sum(1 for x in days if x["done"])
        res = {"id": p.stem, "title": d.get("title") or p.stem, "pace": d.get("pace"),
               "weekdays": d.get_list("weekdays"), "spans": d.get_list("spans"), "start": d.get("start"),
               "created": d.get("created"),
               "completed": d.get("completed") or (days[-1]["date"] if days and done == len(days) else None),
               "days_total": len(days), "days_done": done, "next": next((x for x in days if not x["done"]), None)}
        if with_days:
            res["days"] = days
        return res

    def list_plans(self, include_finished: bool = False) -> list:
        res = []
        for p in md_files(self.plans_dir):
            n = self._decode_plan(p, with_days=False)
            if include_finished or not (n["days_total"] and n["days_done"] == n["days_total"]):
                res.append(n)
        return sorted(res, key=lambda n: n["title"].lower())

    def get_plan(self, plan_id: str) -> dict:
        return self._decode_plan(self._plan_path(plan_id))

    def today(self, day: Optional[str] = None) -> dict:
        """Today's reading from the plan ``plan:`` in settings names (or the first by title)."""
        plans = self.list_plans()
        pid = self.settings().get("plan")
        plan = next((p for p in plans if p["id"] == pid), plans[0] if plans else None)
        if not plan:
            return {"plan": None, "reading": None}
        full = self.get_plan(plan["id"])
        d = day or date.today().isoformat()
        entry = next((x for x in full["days"] if x["date"] == d), None) or full["next"]
        return {"plan": {"id": full["id"], "title": full["title"]}, "reading": entry}

    def create_plan(self, data: dict) -> dict:
        """Lay out a plan: {title, spans:["gen 1-50", …], pace:"4/day"|"by 2027-09-09", weekdays?, start?}."""
        spans = data.get("spans") or []
        if not spans:
            raise BadRequest('spans is required, e.g. ["gen 1-50", "exo 1-40"]')
        chapters = []
        for s in spans:
            r = canon.parse_ref(s)
            if not r:
                b = canon.find_book(s)
                r = {"book": b.code, "chapter": 0, "chapter_end": b.chapters} if b else None
            if not r:
                raise BadRequest(f"cannot read span: {s}")
            chapters += canon.expand_chapters(r)
        weekdays = [w[:3].lower() for w in (data.get("weekdays") or WEEKDAYS)]
        if not weekdays or any(w not in WEEKDAYS for w in weekdays):
            raise BadRequest("weekdays must be among " + ", ".join(WEEKDAYS))
        try:
            start = date.fromisoformat(data.get("start") or date.today().isoformat())
        except ValueError:
            raise BadRequest("start must be YYYY-MM-DD")
        pace = str(data.get("pace") or "1/day").strip()
        m = re.fullmatch(r"(\d+)\s*/\s*day", pace)
        m2 = re.fullmatch(r"by\s+(\d{4}-\d{2}-\d{2})", pace)
        if m:
            per_day = max(int(m.group(1)), 1)
        elif m2:
            end = date.fromisoformat(m2.group(1))
            avail = sum(1 for i in range((end - start).days + 1)
                        if WEEKDAYS[(start + timedelta(i)).weekday()] in weekdays)
            if avail < 1:
                raise BadRequest("no reading days before the deadline")
            per_day = math.ceil(len(chapters) / avail)  # rounds up: ends a day early rather than late
        else:
            raise BadRequest("pace must be like '4/day' or 'by 2027-09-09'")
        title = str(data.get("title") or "").strip() or "Reading plan"
        lines, day, i = [], start, 0
        while i < len(chapters):
            if WEEKDAYS[day.weekday()] in weekdays:
                lines.append(f"- [ ] {day.isoformat()} — {canon.compress(chapters[i:i + per_day])}")
                i += per_day
            day += timedelta(1)
        d = Doc(had_frontmatter=True)
        d.set_raw("type", "reading-plan")
        d.set_raw("title", quote(title))
        d.set_raw("pace", quote(pace))
        d.set_raw("weekdays", inline_list(weekdays))
        d.set_raw("spans", inline_list(spans))
        d.set_raw("start", start.isoformat())
        d.set_raw("created", date.today().isoformat())
        d.body = f"# {title}\n\n" + "\n".join(lines)
        path = self.plans_dir / f"{safe_filename(title)}.md"
        if path.exists():
            raise Conflict(f"plan {path.stem} exists")
        write_atomic(path, d.render())
        return self.get_plan(path.stem)

    def delete_plan(self, plan_id: str) -> None:
        self._plan_path(plan_id).unlink()

    def tick_day(self, plan_id: str, day: str, done: bool = True) -> dict:
        """Tick / untick a whole day (``completed:`` is written when the last box is ticked)."""
        return self._mutate_plan(plan_id, day, lambda reading, read_lines: ("x" if done else " ", None))

    def mark_read(self, plan_id: str, day: str, chapter: str) -> dict:
        """Mark chapters (a reference such as ``gen 5-6``) of a day read; the last one ticks the day."""
        want = canon.parse_ref(chapter)
        if not want:
            raise BadRequest("chapter must be a reference like gen 5-6")
        wanted = set(canon.expand_chapters(want))

        def expand(text):
            out = []
            for part in text.split(","):
                r = canon.parse_ref(part.strip())
                if r:
                    out += canon.expand_chapters(r)
            return out

        def fn(reading, read_lines):
            allc = expand(reading)
            have = {c for rl in read_lines for c in expand(rl)} | (wanted & set(allc))
            if set(allc) <= have:
                return "x", None
            return " ", canon.compress([c for c in allc if c in have]) or None
        return self._mutate_plan(plan_id, day, fn)

    def _mutate_plan(self, plan_id: str, day: str, fn) -> dict:
        p = self._plan_path(plan_id)
        d = parse_doc(read_text(p))
        lines = d.body.split("\n")
        out, i, found = [], 0, False
        while i < len(lines):
            m = re.match(r"^- \[( |x|X)\](\s+(\d{4}-\d{2}-\d{2})\s*[—–-]\s*(.*))$", lines[i])
            if m and m.group(3) == day:
                found = True
                j, read_lines = i + 1, []
                while j < len(lines) and re.match(r"^\s+-\s+read::", lines[j]):
                    read_lines.append(re.sub(r"^\s+-\s+read::\s*", "", lines[j]))
                    j += 1
                box, partial = fn(m.group(4).strip(), read_lines)
                out.append(f"- [{box}]{m.group(2)}")
                if partial and box == " ":
                    out.append(f"    - read:: {partial}")
                i = j
                continue
            out.append(lines[i])
            i += 1
        if not found:
            raise NotFound(f"day {day} in plan {plan_id}")
        d.body = "\n".join(out)
        days = self._parse_days(d.body)
        d.set_raw("completed", max(x["date"] for x in days) if days and all(x["done"] for x in days) else None)
        write_atomic(p, d.render())
        return self.get_plan(plan_id)
