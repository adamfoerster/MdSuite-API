import json
import tempfile
import unittest
from pathlib import Path

from mdsuite_api.server import Suite, dispatch
from mdsuite_api.common import BadRequest, NotFound


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for app in ("bible", "calendar", "habits", "money", "prayer"):
            (self.root / app).mkdir()
        self.suite = Suite({a: self.root / a for a in ("bible", "calendar", "habits", "money", "prayer")})

    def tearDown(self):
        self._tmp.cleanup()

    def call(self, method, path, body=None, expect=None):
        raw = json.dumps(body).encode() if body is not None else b""
        try:
            status, payload = dispatch(self.suite, method, path, raw, "application/json")
        except (BadRequest, NotFound) as e:
            if expect is None:
                raise
            self.assertEqual(expect, 400 if isinstance(e, BadRequest) else 404, str(e))
            return None
        if expect is not None:
            self.assertEqual(expect, status)
        return payload


class CalendarTests(Base):
    def test_crud_and_format(self):
        ev = self.call("POST", "/api/calendar/events", {
            "title": "Dentista", "start": "2026-12-15T09:00", "end": "2026-12-15T10:30",
            "location": "Sala 1", "category": "personal", "description": "Levar o raio-x."})
        f = self.root / "calendar" / ev["file"]
        self.assertRegex(ev["file"], r"^2026-12-15_dentista__[0-9a-f]{8}\.md$")
        self.assertEqual(f.read_text(encoding="utf-8"),
                         '---\nstart: 2026-12-15T09:00\nend: 2026-12-15T10:30\nlocation: "Sala 1"\n'
                         'category: personal\n---\n# Dentista\n\nLevar o raio-x.\n')
        self.assertEqual(self.call("GET", "/api/calendar/events?start=2026-12-01&end=2026-12-31")[0]["id"], ev["id"])
        upd = self.call("PATCH", f"/api/calendar/events/{ev['id']}", {"title": "Médico", "start": "2026-12-16T09:00", "end": "2026-12-16T10:00"})
        self.assertTrue(upd["file"].startswith("2026-12-16_medico__"))
        self.assertEqual(len(list((self.root / "calendar").glob("*.md"))), 1)  # renamed, not duplicated
        self.call("DELETE", f"/api/calendar/events/{ev['id']}", expect=204)
        self.call("GET", f"/api/calendar/events/{ev['id']}", expect=404)

    def test_all_day_and_unknown_keys_kept(self):
        (self.root / "calendar" / "2026-12-25_natal__abc12345.md").write_text(
            "---\nstart: 2026-12-25\nallDay: true\ncolor: red\naliases:\n  - x\n---\n# Natal\n", encoding="utf-8")
        ev = self.call("GET", "/api/calendar/events/abc12345")
        self.assertTrue(ev["all_day"])
        self.assertIsNone(ev["end"])
        self.call("PATCH", "/api/calendar/events/abc12345", {"end": "2026-12-26"})
        text = (self.root / "calendar" / "2026-12-25_natal__abc12345.md").read_text(encoding="utf-8")
        self.assertIn("color: red", text)
        self.assertIn("aliases:\n  - x", text)
        self.assertIn("end: 2026-12-26", text)

    def test_validation_and_ics(self):
        self.call("POST", "/api/calendar/events", {"title": "x", "start": "nope"}, expect=400)
        self.call("POST", "/api/calendar/events", {"title": "x", "start": "2026-01-01", "category": "bad"}, expect=400)
        ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Feriado\r\nDTSTART;VALUE=DATE:20261225\r\n"
               "DTEND;VALUE=DATE:20261227\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        status, res = dispatch(self.suite, "POST", "/api/calendar/import-ics", ics.encode(), "text/calendar")
        self.assertEqual(res["imported"], 1)
        ev = self.call("GET", "/api/calendar/events")[0]
        self.assertEqual((ev["start"], ev["end"], ev["all_day"]), ("2026-12-25", "2026-12-26", True))
        status, res = dispatch(self.suite, "POST", "/api/calendar/import-ics", ics.encode(), "text/calendar")
        self.assertEqual(res["skipped_duplicates"], 1)


class CanonTests(unittest.TestCase):
    def test_job_vs_john(self):
        from mdsuite_api import canon
        self.assertEqual((canon.find_book("Jó").code, canon.find_book("Jo").code), ("job", "jhn"))


class PrayerTests(Base):
    DOC = """---
id: anas-healing
type: request
title: Ana's healing
kind: persistent
awaiting: A clear report from the doctor
days: [sun, mon, wed, fri]
order: 3
created: 2026-05-02
---

# Ana's healing

Ask about the second opinion.

## Updates

- 2026-09-10: Got an interview
- 2026-09-24: Second interview: Friday
"""

    def test_reads_app_file(self):
        (self.root / "prayer" / "items").mkdir()
        (self.root / "prayer" / "items" / "anas-healing.md").write_text(self.DOC, encoding="utf-8")
        it = self.call("GET", "/api/prayer/items/anas-healing")
        self.assertEqual(it["days"], ["sun", "mon", "wed", "fri"])
        self.assertEqual(it["note"], "Ask about the second opinion.")
        self.assertEqual(it["updates"][1], {"date": "2026-09-24", "text": "Second interview: Friday"})

    def test_answer_roundtrip_matches_format(self):
        it = self.call("POST", "/api/prayer/items", {"title": "Ana's healing", "type": "request", "kind": "persistent",
                                                       "awaiting": "A clear report", "days": ["sun", "mon"]})
        self.assertEqual(it["id"], "anas-healing")
        self.call("POST", "/api/prayer/items/anas-healing/updates", {"text": "Got an interview", "date": "2026-09-10"})
        ans = self.call("POST", "/api/prayer/items/anas-healing/answer",
                        {"answer": "Surgery went well.\nShe is home.", "verdict": "positive", "date": "2026-08-21"})
        self.assertEqual(ans["answer"], "Surgery went well. She is home.")
        text = (self.root / "prayer" / "items" / "anas-healing.md").read_text(encoding="utf-8")
        self.assertIn("answer: Surgery went well. She is home.\nanswered: 2026-08-21\nverdict: positive\n---", text)
        self.assertIn("days: [sun, mon]", text)
        self.assertIn("## Updates\n\n- 2026-09-10: Got an interview", text)
        self.assertEqual(self.call("GET", "/api/prayer/items?status=answered")[0]["id"], "anas-healing")
        self.assertEqual(self.call("GET", "/api/prayer/items?status=open"), [])
        self.call("POST", "/api/prayer/items/anas-healing/reopen")
        self.assertEqual(len(self.call("GET", "/api/prayer/items?status=open")), 1)

    def test_today_log_settings(self):
        self.call("POST", "/api/prayer/items", {"title": "Família", "type": "topic", "days": ["mon"]})
        self.call("POST", "/api/prayer/items", {"title": "Outro", "type": "topic", "days": ["tue"]})
        self.assertEqual([i["title"] for i in self.call("GET", "/api/prayer/today?date=2026-09-07")], ["Família"])  # Monday
        self.call("PUT", "/api/prayer/log/day", {"date": "2026-09-01", "prayed": 5, "total": 6})
        self.call("PUT", "/api/prayer/log/day", {"date": "2026-09-02", "prayed": 4, "total": 4})
        self.assertEqual(self.call("GET", "/api/prayer/log/2026-09")[1], {"date": "2026-09-02", "prayed": 4, "total": 4})
        self.assertIn("- 2026-09-01 — 5/6", (self.root / "prayer" / "log" / "2026-09.md").read_text(encoding="utf-8"))
        s = self.call("PATCH", "/api/prayer/settings", {"language": "pt", "week_start": "monday"})
        self.assertEqual((s["language"], s["week_start"]), ("pt", "monday"))
        self.call("PATCH", "/api/prayer/settings", {"language": "xx"}, expect=400)

    def test_one_time_done(self):
        it = self.call("POST", "/api/prayer/items", {"title": "Courage to call Dad", "type": "request", "kind": "one-time"})
        d = self.call("POST", f"/api/prayer/items/{it['id']}/done", {"date": "2026-09-01"})
        self.assertEqual(d["done"], "2026-09-01")
        self.assertIn("done: 2026-09-01", (self.root / "prayer" / "items" / f"{it['id']}.md").read_text(encoding="utf-8"))


class HabitsTests(Base):
    def test_task_format_and_points(self):
        t = self.call("POST", "/api/habits/tasks", {"title": "Orar", "points": 5, "recurrence": "DAILY"})
        text = (self.root / "habits" / "tasks" / f"{t['id']}.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith(f'---\nid: "{t["id"]}"\ntitle: "Orar"\npoints: 5\nrecurrence: "DAILY"\n'))
        self.assertIn("active: true", text)
        self.call("POST", f"/api/habits/tasks/{t['id']}/complete", {"date": "2026-10-06"})
        self.call("POST", f"/api/habits/tasks/{t['id']}/complete", {"date": "2026-10-07"})
        self.call("POST", f"/api/habits/tasks/{t['id']}/complete", {"date": "2026-10-07"}, expect=400)
        self.assertEqual(self.call("GET", "/api/habits/points")["balance"], 10)
        week = (self.root / "habits" / "weeks" / "2026-W41.md").read_text(encoding="utf-8")
        self.assertIn("week: 2026-W41", week)
        self.assertIn(f"- [x] 2026-10-07 | false | [[habits/tasks/{t['id']}|Orar]] | [\"2026-10-06\",\"2026-10-07\"]", week)
        self.assertRegex(week, r"- \d{4}-\d\d-\d\dT[\d:.]+Z \| TASK \| \[\[habits/tasks/" + t["id"] + r"\|Orar\]\] \| 5 \| L-\w{8}")
        wk = self.call("GET", "/api/habits/weeks/2026-W41")
        self.assertEqual(len(wk["ledger"]), 2)
        self.call("POST", f"/api/habits/tasks/{t['id']}/uncomplete", {"date": "2026-10-07"})
        self.assertEqual(self.call("GET", "/api/habits/points")["balance"], 5)

    def test_reads_week_note_from_app(self):
        (self.root / "habits" / "weeks").mkdir()
        (self.root / "habits" / "weeks" / "2026-W41.md").write_text(
            "---\nweek: 2026-W41\nclosed: false\npointsAtWeekStart: 100\nfoo: bar\n---\n\nDiário\n\n## Health\n\n"
            "- 2026-10-08 | steps: 57 | weight_kg: 75.9\n\n## Instances\n\n"
            "- [x] 2026-10-06 | false | [[MdHabits/tasks/t-1|Orar]] | [\"2026-10-06\"]\n\n## Ledger\n\n"
            "- 2026-10-06T12:03:59.987044Z | TASK | [[MdHabits/tasks/t-1|Orar]] | 5 | L-942j9ubo\n"
            "- 2026-10-06T12:04:00.835433Z | HABIT_MISS | [[MdHabits/tasks/t-1|Orar]]@2026-10-05 | -5 | L-nnon76ag\n",
            encoding="utf-8")
        wk = self.call("GET", "/api/habits/weeks/2026-W41")
        self.assertEqual(wk["health"][0]["weight_kg"], 75.9)
        self.assertEqual(wk["ledger"][1]["ref_id"], "t-1@2026-10-05")
        self.assertEqual(wk["review"]["journal"], "Diário")
        self.call("POST", "/api/habits/adjustments", {"delta": 7, "note": "bônus", "date": "2026-10-08"})
        text = (self.root / "habits" / "weeks" / "2026-W41.md").read_text(encoding="utf-8")
        self.assertIn("foo: bar", text)           # unknown keys survive
        self.assertIn("Diário", text)
        self.assertIn("| ADJUSTMENT | bônus | 7 | L-", text)
        self.assertEqual(self.call("GET", "/api/habits/points")["balance"], 7)  # 5 - 5 + 7

    def test_rewards_penalties_theme(self):
        r = self.call("POST", "/api/habits/rewards", {"name": "Cinema", "cost": 20, "description": "Filme"})
        self.call("POST", f"/api/habits/rewards/{r['id']}/redeem", expect=400)  # no points yet
        self.call("POST", "/api/habits/adjustments", {"delta": 30, "note": "start"})
        self.call("POST", f"/api/habits/rewards/{r['id']}/redeem")
        self.assertEqual(self.call("GET", "/api/habits/points")["balance"], 10)
        th = self.call("PUT", "/api/habits/themes/2026", {"name": "Fé", "objectives": [{"title": "Ler a Bíblia", "points": 100}]})
        oid = th["objectives"][0]["id"]
        self.call("POST", f"/api/habits/themes/2026/objectives/{oid}/achieve")
        self.assertEqual(self.call("GET", "/api/habits/points")["balance"], 110)
        self.call("POST", f"/api/habits/themes/2026/objectives/{oid}/achieve", expect=400)


class MoneyTests(Base):
    def test_items_balance_report(self):
        m = self.root / "money"
        (m / "nubank").mkdir()
        (m / "categories").mkdir()
        (m / "categories" / "educação.md").write_text("---\ntype: category\ntitle: Educação\n---\n", encoding="utf-8")
        (m / "nubank" / "Educbank - 2026.md").write_text(
            '---\ntitle: Educbank - Escola Helen\ncategory: "[[educação|Educação]]"\naccount: "[[Nubank|Nubank]]"\n'
            "year: 2026\ntype: recurring-variable\nperiod: Mensal\nrenewal_date: 2027-01-01\njan: 1232.5\njan-paid: true\n"
            "fev: 1000\nfev-paid: false\n---\nCorpo\n", encoding="utf-8")
        self.call("PUT", "/api/money/accounts/nubank/opening-balance/2026", {"amount": 5000})
        s = self.call("GET", "/api/money/accounts/nubank/2026/summary")
        self.assertEqual(s["balance"], 5000 - 1232.5)
        self.assertEqual(s["months"][1]["expenses"], 1000)   # legacy `fev` is read as feb
        rep = self.call("GET", "/api/money/accounts/nubank/2026/report")
        self.assertEqual((rep[0]["category"], rep[0]["title"], rep[0]["total"]), ("educação", "Educação", 2232.5))
        self.call("PATCH", "/api/money/accounts/nubank/items/Educbank - 2026.md", {"month": "feb", "paid": True})
        text = (m / "nubank" / "Educbank - 2026.md").read_text(encoding="utf-8")
        self.assertIn("fev-paid: true", text)
        self.assertIn("renewal_date: 2027-01-01", text)
        self.assertTrue(text.endswith("Corpo\n"))
        self.assertTrue((m / "nubank.md").read_text(encoding="utf-8").count("initial-2026: 5000"))

    def test_ledger_and_import_with_match(self):
        m = self.root / "money"
        (m / "nubank").mkdir()
        p = self.call("POST", "/api/money/accounts/nubank/purchases",
                      {"date": "2026-07-15", "note": "Starbucks", "amount": 10.23, "group": "Alimentação", "category": "food"})
        self.call("POST", "/api/money/accounts/nubank/purchases",
                  {"date": "2026-07-15", "note": "Seven Eleven", "amount": 5.32, "group": "Alimentação", "category": "food"})
        f = m / "nubank" / "2026 Jul - Alimentação.md"
        text = f.read_text(encoding="utf-8")
        self.assertIn('category: "[[food|food]]"', text)
        self.assertIn("month: July\ntotal: 15.55\n", text)
        self.assertIn("| 20260715 | Starbucks | 10.23 |", text)
        self.assertTrue((m / "categories" / "food.md").exists())
        self.assertEqual(p["total"], 10.23)
        lines = self.call("GET", "/api/money/accounts/nubank/2026/lines?month=7")
        self.assertEqual((lines[0]["amount"], lines[0]["paid"]), (15.55, True))   # ledger = already paid
        # statement lines filed by `match:`
        text = text.replace("category: ", 'match:\n  - "Card Purchase Publix*"\ncategory: ', 1)
        f.write_text(text, encoding="utf-8")
        res = self.call("POST", "/api/money/accounts/nubank/import-lines", {"lines": [
            {"date": "2026-07-16", "description": "Card Purchase Publix #1899 Palm Bay", "amount": 42.1},
            {"date": "2026-07-15", "description": "Starbucks", "amount": 10.23},       # duplicate
            {"date": "2026-07-17", "description": "Unknown shop", "amount": 3}]})
        self.assertEqual(len(res["added"]), 2)
        self.assertEqual(len(res["skipped_duplicates"]), 1)
        self.assertEqual(res["added"][0]["group"], "Alimentação")
        self.assertEqual(res["added"][1]["group"], "Geral")
        self.assertIn("| 20260716 | Card Purchase Publix #1899 Palm Bay | 42.1 |", f.read_text(encoding="utf-8"))

    def test_path_traversal_blocked(self):
        self.call("GET", "/api/money/accounts/..%2F..%2Fetc/notes", expect=None) if False else None
        with self.assertRaises((BadRequest, NotFound)):
            self.suite.store("money").notes("../")


class BibleTests(Base):
    def setUp(self):
        super().setUp()
        b = self.root / "bible"
        v = b / "bible" / "NAA" / "43. João"
        v.mkdir(parents=True)
        (b / "bible" / "NAA" / "version.md").write_text("---\nname: Nova Almeida Atualizada\nid: NAA\nversion: 1.0.0\nlanguage: pt-BR\n---\n", encoding="utf-8")
        (v / "Jo 03.md").write_text(
            "---\ntype: bible-chapter\n---\n\n# João 3\n\n15. Para que todo o que nele crê tenha a vida eterna. ^jhn-3-15\n"
            "16. Porque Deus amou o mundo de tal maneira que deu o seu Filho unigênito,\ncontinua na linha de baixo ^jhn-3-16\n\n"
            "17. Porque Deus enviou o seu Filho ao mundo.[^1]\n\n[^1]: nota do tradutor\n", encoding="utf-8")
        (v / "jr 37(1).md").write_text("lixo", encoding="utf-8")
        s = b / "bible" / "NAA" / "19. Salmos"
        s.mkdir()
        (s / "Sl 023.md").write_text("###### 1\nO Senhor é o meu pastor;\n###### 2\nem verdes pastos me faz repousar.\n", encoding="utf-8")

    def test_read_search_reference(self):
        ch = self.call("GET", "/api/bible/passage?ref=" + "Jo 3.16-17")
        vs = ch["chapters"][0]["verses"]
        self.assertEqual([v["number"] for v in vs], [16, 17])
        self.assertIn("continua na linha de baixo", vs[0]["text"])
        self.assertNotIn("^jhn", vs[0]["text"])
        self.assertTrue(vs[1]["paragraph_break"])
        self.assertEqual(self.call("GET", "/api/bible/translations")[0]["abbr"], "NAA")
        self.assertEqual(self.call("GET", "/api/bible/passage?ref=psa 23:2")["chapters"][0]["verses"][0]["text"], "em verdes pastos me faz repousar.")
        hits = self.call("GET", "/api/bible/search?q=pastor")["results"]
        self.assertEqual(hits[0]["reference"], "psa 23:1")
        self.assertEqual(self.call("GET", "/api/bible/reference?q=João 3.16-18")["written"], "jhn 3:16-18")
        self.call("GET", "/api/bible/passage?ref=gen 1", expect=404)

    def test_footnotes_notes_copy(self):
        self.call("PUT", "/api/bible/footnotes/jhn/3/16", {"highlight": "yellow", "note": "Raiz antes de fruto."})
        self.call("PUT", "/api/bible/footnotes/jhn/3/17", {"highlight": "green"})
        f = self.root / "bible" / "bible" / "footnotes" / "43. João" / "Jo 03.md"
        self.assertEqual(f.read_text(encoding="utf-8"),
                         "---\ntype: bible-footnotes\nbook: jhn\nchapter: 3\n---\n\n###### 16\nhighlight:: yellow\n"
                         "Raiz antes de fruto.\n\n###### 17\nhighlight:: green\n")
        ch = self.call("GET", "/api/bible/chapter/jhn/3")
        self.assertEqual(ch["verses"][1]["highlight"], "yellow")
        self.call("PUT", "/api/bible/footnotes/jhn/3/17", {"highlight": None})
        self.call("PUT", "/api/bible/footnotes/jhn/3/16", {"highlight": None, "note": ""})
        self.assertFalse(f.exists())                      # last note and colour gone -> file gone
        self.assertEqual(self.call("GET", "/api/bible/translations")[0]["chapters"], 2)  # footnotes dir is not a version
        n = self.call("POST", "/api/bible/notes", {"title": "Amor que entrega", "body": "Ver [[Jo 3.16]] e Rm 8:32.", "tags": ["graça"]})
        self.assertEqual(n["id"], "Amor que entrega")
        self.assertEqual(n["cites"], ["jhn 3:16", "rom 8:32"])
        n2 = self.call("POST", "/api/bible/notes", {"title": "Amor que entrega"})
        self.assertEqual(n2["id"], "Amor que entrega-2")
        self.assertEqual(self.call("GET", "/api/bible/notes?cites=jhn 3:16")[0]["title"], "Amor que entrega")
        self.assertEqual(self.call("GET", "/api/bible/notes?q=GRACA")[0]["tags"], ["graça"])
        r = self.call("PATCH", "/api/bible/notes/Amor que entrega", {"title": "Amor"})
        self.assertEqual(r["id"], "Amor")
        self.assertFalse((self.root / "bible" / "notes" / "Amor que entrega.md").exists())
        cp = self.call("GET", "/api/bible/copy?ref=jhn 3:17&plain=false")["text"]
        self.assertTrue(cp.startswith("> [!bible] [[bible/NAA/43. João/Jo 03#17|Jo 3:17 NAA]]\n> Porque Deus enviou"))
        nb = self.call("PUT", "/api/bible/chapter-notebook/psa/23", {"body": "Nota do capítulo"})
        self.assertEqual(nb["passage"], "[[bible/NAA/19. Salmos/Sl 023]]")
        self.assertTrue((self.root / "bible" / "notes" / "psa-23.md").exists())

    def test_plans(self):
        p = self.call("POST", "/api/bible/plans", {"title": "Rute", "spans": ["rut 1-4"], "pace": "2/day", "start": "2026-09-10"})
        self.assertEqual([d["reading"] for d in p["days"]], ["rut 1-2", "rut 3-4"])
        text = (self.root / "bible" / "plans" / "Rute.md").read_text(encoding="utf-8")
        self.assertIn("- [ ] 2026-09-10 — rut 1-2\n- [ ] 2026-09-11 — rut 3-4", text)
        self.assertIn("weekdays: [mon, tue, wed, thu, fri, sat, sun]", text)
        p = self.call("PUT", "/api/bible/plans/Rute/days/2026-09-10", {"read": "rut 1"})
        self.assertIn("    - read:: rut 1", (self.root / "bible" / "plans" / "Rute.md").read_text(encoding="utf-8"))
        p = self.call("PUT", "/api/bible/plans/Rute/days/2026-09-10", {"read": "rut 2"})
        self.assertTrue(p["days"][0]["done"])
        self.assertNotIn("read::", (self.root / "bible" / "plans" / "Rute.md").read_text(encoding="utf-8"))
        p = self.call("PUT", "/api/bible/plans/Rute/days/2026-09-11", {"done": True})
        self.assertEqual(p["completed"], "2026-09-11")
        self.assertEqual(self.call("GET", "/api/bible/plans"), [])
        self.assertEqual(len(self.call("GET", "/api/bible/plans?finished=true")), 1)
        by = self.call("POST", "/api/bible/plans", {"title": "NT", "spans": ["mat 1-28"], "pace": "by 2026-09-20", "start": "2026-09-10"})
        self.assertEqual(by["days_total"], 10)  # 28 chapters / 11 days -> 3 a day, ends a day early


class HttpTests(Base):
    def test_errors_and_index(self):
        status, idx = dispatch(self.suite, "GET", "/api", b"")
        self.assertEqual(sorted(idx["apps"]), ["bible", "calendar", "habits", "money", "prayer"])
        status, body = dispatch(self.suite, "DELETE", "/api/calendar/events", b"")
        self.assertEqual(status, 405)
        with self.assertRaises(NotFound):
            dispatch(self.suite, "GET", "/api/nope", b"")
        with self.assertRaises(BadRequest):
            dispatch(self.suite, "POST", "/api/calendar/events", b"{bad", "application/json")


if __name__ == "__main__":
    unittest.main()
