"""Poznámky v Obsidianu."""
import datetime as dt
import unittest

from helpers import NOW, StoreCase, TODAY, action, mail
from mailroom import notes, text, ui


class Formatting(unittest.TestCase):
    def test_markdown_is_neutralised(self):
        self.assertEqual(notes.md("- fix #EC-12 [[x]] <b>\n now"), r"fix \#EC-12 \[\[x\]\] \<b\> now")
        self.assertEqual(notes.md("Invoice https://www.evil.example/pay ![[x]] %%"),     # předmět, odesílatel
                         r"Invoice evil.example (link in the e-mail) \!\[\[x\]\] \%\%")
        self.assertEqual(notes.md("see https://www.www.evil.com/x"), "see evil.com (link in the e-mail)")

    def test_thread_title(self):
        self.assertEqual(text.thread_title("RE: Fw: Deploy plan"), "Deploy plan")
        self.assertEqual(text.thread_title("Accepted: Planning"), "Planning")
        self.assertEqual(text.thread_title(""), "(no subject)")


class Notes(StoreCase):
    def test_note_round_trip(self):
        self.save([mail(1)], action_items=[action(task="Deploy #1", due="2026-12-10", priority="high")],
                  threads=[{"email": 1, "state": "Waiting for deploy."}])
        text = self.note()
        self.assertIn(r"- [ ] Deploy \#1 — *Alice* · [mail](message://%3C1%40x%3E) ⏫ 📅 2026-12-10 ^ms1", text)
        self.assertIn("- **Deploy** — Waiting for deploy.", text)
        notes.note_path(self.cfg, TODAY).write_text(text.replace("- [ ] Deploy", "- [x] Deploy"))   # ticked in Obsidian
        notes.import_notes(self.db, self.cfg)
        self.assertEqual(self.items("status"), [("done",)])
        ui.set_status(self.cfg, 1, "dismissed")
        self.assertNotIn("^ms1", self.note())

    def tick(self, day=TODAY):
        path = notes.note_path(self.cfg, day)
        path.write_text(path.read_text().replace("- [ ]", "- [x]"))

    def test_tick_survives_a_rewrite_of_the_note(self):
        self.save([mail(1)], action_items=[action(task="Deploy")])
        self.tick()
        notes.export_day(self.db, self.cfg, TODAY)            # běh přepisuje poznámku dřív, než si ji kdo přečetl
        self.assertEqual(self.items("status, closed_by"), [("done", "user")])
        self.assertIn("- [x] Deploy", self.note())

    def test_stale_note_does_not_override_the_database(self):
        self.save([mail(1)], action_items=[action(task="Deploy")])
        with self.db:                                         # zavřeno jinde, poznámku se nepodařilo zapsat
            self.db.execute("UPDATE items SET status = 'done', closed_by = 'user', status_at = '2026-12-08'")
        notes.import_notes(self.db, self.cfg)
        self.assertEqual(self.items("status"), [("done",)])
        self.assertIn("- [x] Deploy", str(notes.export_day(self.db, self.cfg, TODAY).read_text()))

    def test_note_line_of_another_item_is_ignored(self):
        self.save([mail(1)], action_items=[action(task="Old task")])
        stale = self.note().replace("- [ ]", "- [x]")
        with self.db:                                         # obnova ze zálohy: ID 1 dostane jiný úkol jiného dne
            self.db.execute("DELETE FROM runs")
            self.db.execute("DELETE FROM sqlite_sequence")
        self.save([mail(2)], action_items=[action(task="New task")], now=NOW + dt.timedelta(days=1))
        notes.note_path(self.cfg, TODAY).write_text(stale)
        notes.import_notes(self.db, self.cfg)
        self.assertEqual(self.items("id, text, status"), [(1, "New task", "open")])

    def test_tick_in_an_old_note_closes_a_task_that_is_still_open(self):
        month_ago = NOW - dt.timedelta(days=30)
        self.save([mail(1)], action_items=[action(task="Deploy")], now=month_ago)
        self.tick(f"{month_ago:%Y-%m-%d}")
        notes.import_notes(self.db, self.cfg)
        self.assertEqual(self.items("status"), [("done",)])


if __name__ == "__main__":
    unittest.main()
