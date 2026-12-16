"""Shared helpers: frontmatter that round-trips unknown keys, slugs, atomic writes."""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

FENCE = "---"


class NotFound(Exception):
    pass


class BadRequest(Exception):
    pass


class Conflict(Exception):
    pass


# --------------------------------------------------------------------------- files

def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def write_atomic(path: Path, text: str) -> None:
    """Temp file + atomic replace, so a crash never leaves half a note (as the apps do)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def inside(root: Path, path: Path) -> Path:
    """Resolve *path* and make sure it is under *root* (blocks ``..`` traversal)."""
    root_r = root.resolve()
    p = path.resolve()
    if p != root_r and root_r not in p.parents:
        raise BadRequest("path escapes the vault")
    return p


def is_conflict_copy(name: str) -> bool:
    return ".sync-conflict-" in name


def new_id(prefix: str = "") -> str:
    return prefix + secrets.token_hex(4)


# --------------------------------------------------------------------------- slugs

def fold_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def slug(title: str, fallback: str = "item", limit: int = 48, apostrophes: bool = True) -> str:
    """mdPrayer's slug: accents folded, apostrophes vanish, other runs become one dash."""
    t = fold_accents(title).lower()
    if apostrophes:
        t = re.sub(r"['’ʼ`]", "", t)
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:limit].strip("-")
    return t or fallback


def safe_filename(name: str) -> str:
    """File name for a note title: drop what a file system or wikilink refuses (MdBible)."""
    name = re.sub(r'[\\/:*?"<>|#^\[\]]', "", name).strip(" .")
    return name or "note"


# --------------------------------------------------------------------------- frontmatter

@dataclass
class Doc:
    """A note split into frontmatter blocks and body.

    Each block is the list of raw lines of one top-level key (the key line plus any indented
    continuation / list lines), so keys we do not understand are written back exactly as found.
    """
    blocks: list = field(default_factory=list)  # list[tuple[str, list[str]]]
    body: str = ""
    had_frontmatter: bool = False
    tight: bool = False  # no blank line between the closing fence and the body (MdCalendar)

    # -- reading
    def keys(self) -> list:
        return [k for k, _ in self.blocks]

    def has(self, key: str) -> bool:
        return any(k == key for k, _ in self.blocks)

    def raw(self, key: str) -> Optional[str]:
        """The text after ``key:`` on its first line (stripped), or None."""
        for k, lines in self.blocks:
            if k == key:
                return lines[0].split(":", 1)[1].strip()
        return None

    def block(self, key: str) -> Optional[list]:
        for k, lines in self.blocks:
            if k == key:
                return lines
        return None

    def get(self, key: str, default: Any = None) -> Any:
        v = self.raw(key)
        if v is None or v == "":
            # Block-style list (``key:`` then ``- a`` lines)
            lines = self.block(key)
            if lines and len(lines) > 1:
                items = [ln.strip()[2:].strip() for ln in lines[1:] if ln.strip().startswith("- ")]
                return [unquote(i) for i in items]
            return default
        return unquote(v)

    def get_json(self, key: str, default: Any = None) -> Any:
        """Value as a JSON literal (MdHabits style); a bare word is kept as a string."""
        v = self.raw(key)
        if v is None or v == "":
            return default
        try:
            return json.loads(v)
        except ValueError:
            return unquote(v)

    def get_list(self, key: str) -> list:
        v = self.raw(key)
        if v is None:
            return []
        if v == "":
            r = self.get(key, [])
            return r if isinstance(r, list) else []
        if v.startswith("["):
            return parse_inline_list(v)
        return [unquote(v)] if v else []

    def get_int(self, key: str) -> Optional[int]:
        try:
            return int(str(self.get(key)).strip())
        except (TypeError, ValueError):
            return None

    def get_float(self, key: str) -> Optional[float]:
        try:
            return float(str(self.get(key)).strip().replace(",", "."))
        except (TypeError, ValueError):
            return None

    def get_bool(self, key: str) -> Optional[bool]:
        v = self.get(key)
        if v is None:
            return None
        s = str(v).strip().lower()
        if s in ("true", "yes", "on", "1"):
            return True
        if s in ("false", "no", "off", "0"):
            return False
        return None

    # -- writing
    def set_raw(self, key: str, raw: Optional[str]) -> None:
        """Set ``key: raw`` (raw already formatted); None removes the key. Keeps position."""
        if raw is None:
            self.blocks = [(k, ls) for k, ls in self.blocks if k != key]
            return
        for i, (k, _) in enumerate(self.blocks):
            if k == key:
                self.blocks[i] = (key, [f"{key}: {raw}"])
                return
        self.blocks.append((key, [f"{key}: {raw}"]))

    def set_lines(self, key: str, lines: list) -> None:
        for i, (k, _) in enumerate(self.blocks):
            if k == key:
                self.blocks[i] = (key, lines)
                return
        self.blocks.append((key, lines))

    def render(self) -> str:
        out = [FENCE]
        for _, lines in self.blocks:
            out.extend(lines)
        out.append(FENCE)
        text = "\n".join(out) + "\n"
        if self.body.strip():
            text += ("" if self.tight else "\n") + self.body.strip("\n") + "\n"
        return text


_KEY_RE = re.compile(r"^([^\s:#\-][^:]*?)\s*:(?:\s|$)")


def parse_doc(text: str) -> Doc:
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != FENCE:
        return Doc(body=text.strip("\n"))
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == FENCE:
            end = i
            break
    if end is None:
        return Doc(body=text.strip("\n"))
    blocks: list = []
    for line in lines[1:end]:
        m = _KEY_RE.match(line) if line and not line[0].isspace() else None
        if m:
            blocks.append((m.group(1).strip(), [line]))
        elif blocks:
            blocks[-1][1].append(line)  # continuation / blank / list item
    body = "\n".join(lines[end + 1:]).strip("\n")
    return Doc(blocks=blocks, body=body, had_frontmatter=True)


def unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        if v[0] == '"':
            try:
                return json.loads(v)
            except ValueError:
                return inner.replace('\\"', '"')
        return inner.replace("''", "'")
    return v


def parse_inline_list(v: str) -> list:
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    try:
        parsed = json.loads("[" + v + "]")
        return [str(x) if not isinstance(x, str) else x for x in parsed]
    except ValueError:
        return [unquote(p) for p in re.split(r"\s*,\s*", v) if p.strip()]


def quote(v: str) -> str:
    """Quote a YAML scalar when needed (MdPrayer/MdCalendar style)."""
    if v == "" or any(c in v for c in ':#[]{}"\'') or v != v.strip() or v.startswith("-"):
        return json.dumps(v, ensure_ascii=False)
    return v


def inline_list(items: Iterable[str]) -> str:
    return "[" + ", ".join(items) + "]"


def jlit(v: Any) -> str:
    """JSON literal (MdHabits writes every value this way)."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def md_files(folder: Path, recursive: bool = False) -> list:
    if not folder.is_dir():
        return []
    it = folder.rglob("*.md") if recursive else folder.glob("*.md")
    return sorted((p for p in it if p.is_file() and not is_conflict_copy(p.name)), key=lambda p: str(p).lower())
