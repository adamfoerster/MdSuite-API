"""MdMoney: an *account* is a sub-folder of the vault.

* plain line items  ``<Account>/<title> - <year>.md``  (twelve monthly amounts + ``*-paid`` flags)
* ledger notes      ``<Account>/<year> <Mon> - <group>.md`` (``month:`` key, a purchases table, ``total``)
* categories        ``categories/<name>.md``
* account metadata  ``<Account>.md`` at the vault root (``initial-<year>`` opening balance, ``imports``)
"""
from __future__ import annotations

import fnmatch
import re
from datetime import date
from pathlib import Path
from typing import Optional

from .common import (BadRequest, Conflict, Doc, NotFound, fold_accents, inside, md_files, parse_doc,
                     quote, read_text, safe_filename, write_atomic)

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]
TYPES = ("eventual", "recurring-fixed", "recurring-variable", "income")
_LEGACY = {"fev": "feb", "abr": "apr", "mai": "may", "ago": "aug", "set": "sep", "out": "oct", "dez": "dec"}
TABLE_HEAD = "| Date | Note | Amount |"
TABLE_SEP = "| ---- | ---- | ------ |"
_ROW = re.compile(r"^\|\s*([^|]*?)\s*\|\s*(.*?)\s*\|\s*([-\d.,]+)\s*\|\s*$")


def num(v: float) -> str:
    """Amounts are stored with a dot and no trailing zeros."""
    v = round(float(v), 2)
    return str(int(v)) if v == int(v) else repr(v)


def month_index(v) -> int:
    """0-11 from 1-12, 'jan', 'January', 'janeiro'..."""
    s = fold_accents(str(v)).strip().lower()
    if s.isdigit() and 1 <= int(s) <= 12:
        return int(s) - 1
    for i, n in enumerate(MONTH_NAMES):
        if s in (MONTHS[i], n.lower()):
            return i
    s = _LEGACY.get(s[:3], s[:3])
    if s in MONTHS:
        return MONTHS.index(s)
    raise BadRequest(f"invalid month: {v}")


def link_target(raw: Optional[str]) -> Optional[str]:
    """Identity of a ``[[target|Display]]`` (or a plain name from before links existed)."""
    if not raw:
        return None
    s = str(raw).strip()
    if s.startswith("[["):
        s = s[2:]
        s = s[:-2] if s.endswith("]]") else s
    s = s.split("|", 1)[0].split("#", 1)[0]
    return s.rsplit("/", 1)[-1].strip() or None


def _wikilink(target: str, display: str) -> str:
    return f'"[[{target}|{display}]]"'


def _glob_match(pattern: str, text: str) -> bool:
    norm = lambda s: re.sub(r"\s+", " ", s.strip()).lower()
    if len(pattern) >= 2 and pattern.startswith("/") and pattern.endswith("/"):
        try:
            return re.search(pattern[1:-1], text, re.I) is not None
        except re.error:
            return False
    return fnmatch.fnmatchcase(norm(text), norm(pattern).replace("[", "[[]"))


def _specificity(pattern: str) -> int:
    return len(re.sub(r"[*?]", "", pattern))


class MoneyStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    # ------------------------------------------------------------------ vault level
    def accounts(self) -> list:
        res = []
        if self.root.is_dir():
            for p in sorted(self.root.iterdir(), key=lambda p: p.name.lower()):
                if p.is_dir() and p.name != "categories" and not p.name.startswith("."):
                    res.append({"id": p.name, "title": self._account_meta(p.name).get("title") or p.name})
        return res

    def _account_dir(self, account: str) -> Path:
        p = inside(self.root, self.root / account)
        if not p.is_dir():
            raise NotFound(f"account {account}")
        return p

    def _meta_path(self, account: str) -> Path:
        return self.root / f"{account}.md"

    def _account_meta(self, account: str) -> dict:
        p = self._meta_path(account)
        if not p.exists():
            return {}
        d = parse_doc(read_text(p))
        meta = {"title": d.get("title"), "initial": {}}
        for k in d.keys():
            m = re.fullmatch(r"initial-(\d{4})", k)
            if m:
                meta["initial"][int(m.group(1))] = d.get_float(k) or 0.0
        meta["imports"] = d.get("imports", []) or []
        return meta

    def create_account(self, name: str, title: Optional[str] = None) -> dict:
        name = safe_filename(name)
        p = inside(self.root, self.root / name)
        if p.exists():
            raise Conflict(f"account {name} exists")
        p.mkdir(parents=True)
        d = Doc(had_frontmatter=True)
        d.set_raw("type", "account")
        d.set_raw("account", quote(name))
        d.set_raw("title", quote(title or name))
        write_atomic(self._meta_path(name), d.render())
        return {"id": name, "title": title or name}

    def set_opening_balance(self, account: str, year: int, amount: float) -> dict:
        self._account_dir(account)
        p = self._meta_path(account)
        d = parse_doc(read_text(p)) if p.exists() else Doc(had_frontmatter=True)
        if not p.exists():
            d.set_raw("type", "account")
            d.set_raw("account", quote(account))
            d.set_raw("title", quote(account))
        d.set_raw(f"initial-{int(year)}", num(amount))
        write_atomic(p, d.render())
        return {"account": account, "year": int(year), "initial": float(amount)}

    # ------------------------------------------------------------------ categories
    def categories(self) -> list:
        res = []
        for p in md_files(self.root / "categories"):
            d = parse_doc(read_text(p))
            res.append({"id": p.stem, "title": d.get("title") or p.stem, "description": d.body})
        return res

    def ensure_category(self, name: str, title: Optional[str] = None) -> dict:
        """Create a category note when missing (never edits an existing one)."""
        ident = safe_filename(name)
        p = self.root / "categories" / f"{ident}.md"
        if not p.exists():
            d = Doc(had_frontmatter=True)
            d.set_raw("type", "category")
            d.set_raw("title", quote(title or name))
            write_atomic(p, d.render())
        d = parse_doc(read_text(p))
        return {"id": ident, "title": d.get("title") or ident, "description": d.body}

    def _category_title(self, ident: Optional[str]) -> Optional[str]:
        if not ident:
            return None
        p = self.root / "categories" / f"{ident}.md"
        if p.exists():
            return parse_doc(read_text(p)).get("title") or ident
        return ident

    # ------------------------------------------------------------------ note decode
    @staticmethod
    def _table(body: str):
        """-> (rows, (start, end) line span of the Date|Note|Amount table or None)."""
        lines = body.split("\n")
        for i, ln in enumerate(lines):
            cells = [c.strip().lower() for c in ln.strip().strip("|").split("|")]
            if ln.strip().startswith("|") and cells == ["date", "note", "amount"]:
                j = i + 1
                if j < len(lines) and re.fullmatch(r"\|[\s:\-|]+\|", lines[j].strip()):
                    j += 1
                rows = []
                while j < len(lines) and lines[j].strip().startswith("|"):
                    m = _ROW.match(lines[j].strip())
                    if m:
                        try:
                            rows.append({"date": m.group(1), "note": m.group(2),
                                         "amount": float(m.group(3).replace(",", "."))})
                        except ValueError:
                            pass
                    j += 1
                return rows, (i, j)
        return [], None

    def _decode(self, account: str, path: Path) -> Optional[dict]:
        d = parse_doc(read_text(path))
        if not d.had_frontmatter:
            return None
        year = d.get_int("year")
        valid = set(MONTHS) | set(_LEGACY)
        month_keys = [k for k in d.keys() if k in valid or (k.endswith("-paid") and k[:-5] in valid)]
        is_ledger = d.has("month") and not month_keys
        base = {"account": account, "file": path.name, "title": d.get("title") or path.stem, "year": year,
                "category": link_target(d.get("category")), "match": d.get_list("match")}
        base["category_title"] = self._category_title(base["category"])
        if is_ledger:
            rows, _ = self._table(d.body)
            try:
                mi = month_index(d.get("month"))
            except BadRequest:
                return None
            kind = "income" if (d.get("type") or "").lower() == "income" else "spending"
            total = round(sum(r["amount"] for r in rows), 2)
            return {**base, "kind": "ledger", "income": kind == "income", "month": mi + 1, "total": total,
                    "transfer": link_target(d.get("transfer")), "rows": rows}
        if year is None and not d.has("title"):
            return None
        typ = (d.get("type") or "").strip().lower()
        typ = typ if typ in TYPES else "eventual"
        months = {}
        for i, m in enumerate(MONTHS):
            keys = [m] + [k for k, v in _LEGACY.items() if v == m]
            amount, paid = None, False
            for k in keys:
                if d.has(k):
                    amount = d.get_float(k)
                if d.has(k + "-paid"):
                    paid = bool(d.get_bool(k + "-paid"))
            months[m] = {"amount": amount, "paid": paid}
        rows, _ = self._table(d.body)
        return {**base, "kind": "plain", "type": typ, "income": typ == "income", "period": d.get("period"),
                "status": d.get("subStatus"), "months": months, "rows": rows}

    def notes(self, account: str, year: Optional[int] = None) -> list:
        folder = self._account_dir(account)
        res = []
        for p in md_files(folder, recursive=True):
            try:
                n = self._decode(account, p)
            except Exception:
                n = None
            if n and (year is None or n["year"] == year):
                n["path"] = str(p.relative_to(folder)).replace("\\", "/")
                res.append(n)
        return res

    # ------------------------------------------------------------------ month figures
    @staticmethod
    def _month_amount(n: dict, mi: int):
        """(amount, paid) a note contributes to month *mi* (0-11), or (0, False)."""
        if n["kind"] == "ledger":
            return (n["total"], True) if n["month"] == mi + 1 else (0.0, False)
        m = n["months"][MONTHS[mi]]
        if n["type"] == "recurring-fixed" and m["amount"] is None:
            return 0.0, False
        return (m["amount"] or 0.0), m["paid"]

    def lines(self, account: str, year: int, month: Optional[int] = None) -> list:
        """Every line item (flattened) of a year, optionally one month (1-12)."""
        out = []
        for n in self.notes(account, year):
            for mi in ([month - 1] if month else range(12)):
                amount, paid = self._month_amount(n, mi)
                if amount or (n["kind"] == "plain" and n["months"][MONTHS[mi]]["amount"] is not None):
                    out.append({"title": n["title"], "kind": n["kind"], "income": n["income"], "category": n["category"],
                                "month": mi + 1, "amount": amount, "paid": paid, "path": n["path"]})
        return sorted(out, key=lambda l: (l["month"], l["income"] is False, l["title"].lower()))

    def summary(self, account: str, year: int) -> dict:
        """Balance = opening + income received − everything paid; plus monthly totals."""
        months = []
        for mi in range(12):
            inc = exp = inc_paid = exp_paid = 0.0
            for ln in self.lines(account, year, mi + 1):
                if ln["income"]:
                    inc += ln["amount"]
                    inc_paid += ln["amount"] if ln["paid"] else 0
                else:
                    exp += ln["amount"]
                    exp_paid += ln["amount"] if ln["paid"] else 0
            months.append({"month": mi + 1, "income": round(inc, 2), "expenses": round(exp, 2),
                           "net": round(inc - exp, 2), "received": round(inc_paid, 2), "paid": round(exp_paid, 2)})
        initial = self._account_meta(account).get("initial", {}).get(year, 0.0)
        received = sum(m["received"] for m in months)
        paid = sum(m["paid"] for m in months)
        return {"account": account, "year": year, "initial": initial, "received": round(received, 2),
                "paid": round(paid, 2), "balance": round(initial + received - paid, 2), "months": months}

    def report(self, account: str, year: int) -> list:
        """Spending per category for the year, heaviest first (income excluded)."""
        totals: dict = {}
        for ln in self.lines(account, year):
            if ln["income"]:
                continue
            totals[ln["category"]] = totals.get(ln["category"], 0.0) + ln["amount"]
        grand = sum(totals.values()) or 1.0
        res = [{"category": c, "title": self._category_title(c) or "(no category)", "total": round(t, 2),
                "share": round(t / grand, 4)} for c, t in totals.items()]
        return sorted(res, key=lambda r: -r["total"])

    # ------------------------------------------------------------------ plain notes
    def _set_common(self, d: Doc, account: str, data: dict) -> None:
        if data.get("category"):
            cat = self.ensure_category(link_target(data["category"]) or data["category"])
            d.set_raw("category", _wikilink(cat["id"], cat["title"]))
        meta_title = self._account_meta(account).get("title") or account
        d.set_raw("account", _wikilink(account, meta_title))

    def create_item(self, account: str, data: dict) -> dict:
        """Create a yearly line item: {title, year, type, category, period, amount, months:{jan:..}}."""
        folder = self._account_dir(account)
        title = str(data.get("title", "")).strip()
        if not title:
            raise BadRequest("title is required")
        year = int(data.get("year") or date.today().year)
        typ = data.get("type", "recurring-variable")
        if typ not in TYPES:
            raise BadRequest("type must be one of " + ", ".join(TYPES))
        path = folder / f"{safe_filename(title)} - {year}.md"
        if path.exists():
            raise Conflict("item exists")
        d = Doc(had_frontmatter=True)
        d.set_raw("title", quote(title))
        self._set_common(d, account, data)
        d.set_raw("year", str(year))
        d.set_raw("type", typ)
        d.set_raw("period", quote(data.get("period") or "Mensal"))
        d.set_raw("subStatus", "Active")
        amounts = {MONTHS[month_index(k)]: float(v) for k, v in (data.get("months") or {}).items()}
        if typ == "recurring-fixed" and data.get("amount") is not None:
            amounts = {m: float(data["amount"]) for m in MONTHS}
        for m in MONTHS:
            if m in amounts:
                d.set_raw(m, num(amounts[m]))
                d.set_raw(f"{m}-paid", "false")
        write_atomic(path, d.render())
        return self._decode(account, path) | {"path": path.name}

    def _plain_path(self, account: str, path: str) -> Path:
        p = inside(self._account_dir(account), self._account_dir(account) / path)
        if not p.is_file():
            raise NotFound(path)
        return p

    def set_month(self, account: str, path: str, month, amount: Optional[float] = None,
                  paid: Optional[bool] = None) -> dict:
        """Set one month's amount and/or paid(received) flag of a plain item."""
        p = self._plain_path(account, path)
        n = self._decode(account, p)
        if not n or n["kind"] != "plain":
            raise BadRequest("not a plain line item (ledger totals come from their table)")
        d = parse_doc(read_text(p))
        m = MONTHS[month_index(month)]
        key = next((k for k in [m] + [x for x, v in _LEGACY.items() if v == m] if d.has(k)), m)
        pkey = f"{key}-paid"
        if amount is not None:
            d.set_raw(key, num(amount))
            if not d.has(pkey):
                d.set_raw(pkey, "false")
        if paid is not None:
            if not d.has(key) and amount is None:
                raise BadRequest("month has no amount")
            d.set_raw(pkey, "true" if paid else "false")
        write_atomic(p, d.render())
        return self._decode(account, p) | {"path": path}

    def delete_note(self, account: str, path: str) -> None:
        self._plain_path(account, path).unlink()

    # ------------------------------------------------------------------ ledgers
    def _ledger_path(self, account: str, year: int, mi: int, group: str) -> Path:
        return self._account_dir(account) / f"{year} {MONTHS[mi].capitalize()} - {safe_filename(group)}.md"

    def _write_rows(self, path: Path, d: Doc, rows: list) -> None:
        table = [TABLE_HEAD, TABLE_SEP] + [f"| {r['date']} | {r['note']} | {num(r['amount'])} |" for r in rows]
        _, span = self._table(d.body)
        lines = d.body.split("\n") if d.body else []
        if span:
            lines[span[0]:span[1]] = table
        else:
            lines = (lines + [""] if lines else []) + table
        d.body = "\n".join(lines).strip("\n")
        d.set_raw("total", num(sum(r["amount"] for r in rows)))
        write_atomic(path, d.render())

    def add_purchase(self, account: str, data: dict) -> dict:
        """Add a row {date, note, amount, group, category?, income?} to the month's ledger note."""
        self._account_dir(account)
        try:
            day = date.fromisoformat(str(data["date"])[:10] if "-" in str(data["date"]) else
                                     f"{str(data['date'])[:4]}-{str(data['date'])[4:6]}-{str(data['date'])[6:8]}")
            amount = abs(float(data["amount"]))
        except (KeyError, ValueError):
            raise BadRequest("date (YYYY-MM-DD) and amount are required")
        group = str(data.get("group") or data.get("category") or "Geral").strip()
        income = bool(data.get("income"))
        path = self._ledger_path(account, day.year, day.month - 1, group)
        row = {"date": day.strftime("%Y%m%d"), "note": str(data.get("note", "")).replace("|", "/").strip(),
               "amount": amount}
        if path.exists():
            d = parse_doc(read_text(path))
            rows, _ = self._table(d.body)
        else:
            d = Doc(had_frontmatter=True)
            d.set_raw("title", quote(group))
            self._set_common(d, account, {"category": data.get("category") or group})
            d.set_raw("year", str(day.year))
            d.set_raw("month", MONTH_NAMES[day.month - 1])
            if income:
                d.set_raw("type", "income")
            rows = []
        rows.append(row)
        self._write_rows(path, d, rows)
        return self._decode(account, path) | {"path": path.name}

    def delete_purchase(self, account: str, path: str, index: int) -> dict:
        p = self._plain_path(account, path)
        d = parse_doc(read_text(p))
        rows, _ = self._table(d.body)
        if not (0 <= index < len(rows)):
            raise NotFound("row")
        rows.pop(index)
        self._write_rows(p, d, rows)
        return self._decode(account, p) | {"path": path}

    # ------------------------------------------------------------------ statement lines
    def file_lines(self, account: str, lines: list, default_group: str = "Geral", dry_run: bool = False) -> dict:
        """File already-extracted statement lines ({date, description, amount, income?}).

        A line goes to the note whose ``match:`` pattern is the most specific; lines already in the
        account (same day, amount, and direction and description) are skipped.
        """
        notes = self.notes(account)
        patterns = [(pat, n) for n in notes for pat in n["match"]]
        seen = set()
        for n in notes:
            for r in n["rows"]:
                seen.add((r["date"], round(r["amount"], 2), n["income"]))
        added, skipped = [], []
        for ln in lines:
            desc = str(ln.get("description", "")).strip()
            try:
                day = date.fromisoformat(str(ln["date"])[:10])
                amount = abs(float(ln["amount"]))
            except (KeyError, ValueError):
                raise BadRequest(f"invalid line: {ln}")
            income = bool(ln.get("income", False))
            key = (day.strftime("%Y%m%d"), round(amount, 2), income)
            if key in seen:
                skipped.append(ln)
                continue
            hits = [(p, n) for p, n in patterns if _glob_match(p, desc) and n["income"] == income]
            group = category = None
            if hits:
                _, best = max(hits, key=lambda h: _specificity(h[0]))
                group, category = best["title"], best["category"]
            rec = {"date": day.isoformat(), "note": desc, "amount": amount, "income": income,
                   "group": group or default_group, "category": category}
            if not dry_run:
                self.add_purchase(account, rec)
            seen.add(key)
            added.append(rec)
        return {"added": added, "skipped_duplicates": skipped, "dry_run": dry_run}
