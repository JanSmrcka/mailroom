"""Database cleanup and backup."""
import datetime as dt
import sqlite3
import unittest

from helpers import NOW, StoreCase, TODAY, action, mail
from mailroom import backup, config, drafts, store, ui


class Maintenance(StoreCase):
    def test_old_bodies_are_dropped_but_items_stay(self):
        old = -60 * 24 * 40
        self.save([mail(1, minutes=old), mail(2, conversation=2), mail(3, conversation=3, minutes=old)],
                  action_items=[action(1), action(2), action(3)])
        ui.set_status(self.cfg, 1, "done")
        store.prune(self.db, self.cfg, NOW)
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT id, body FROM messages ORDER BY id")],
                         [(1, None), (2, "Can you deploy?"), (3, "Can you deploy?")])   # 3: the task is still open
        self.assertEqual(len(self.items()), 3)
        with self.assertRaises(SystemExit):
            drafts.draft_reply(self.cfg, 1)

    def test_restore_replaces_the_live_database_even_with_a_journal_beside_it(self):
        self.save([mail(1)], action_items=[action(task="Before backup")])
        backup.backup(self.db, self.cfg, NOW)
        self.save([mail(2, conversation=2)], action_items=[action(task="After backup")])   # stays in -wal
        self.assertTrue(config.db_file().with_name("mail.db-wal").exists())
        self.assertEqual(backup.restore().name, f"mail-{TODAY}.db")
        self.assertEqual(self.items("text"), [("Before backup",)])
        with self.assertRaises(SystemExit):
            backup.restore("2020-01-01")

    def test_notes_stored_without_a_mail_get_their_mail_back(self):
        self.save([mail(1, subject="Re: Website", body="Jiří Veselý will resolve the VPN access tomorrow."),
                   mail(2, subject="Re: Website", body="Thanks.", minutes=5), mail(3, conversation=3, subject="Lunch")])
        with self.db:   # as an older version stored it: deadline not tied to an e-mail
            self.db.execute("INSERT INTO items (run_id, kind, text, due) VALUES (1, 'date', "
                            "'VPN access resolution by Jiří Veselý', '2026-12-10')")
            self.db.execute("INSERT INTO items (run_id, kind, text, due) VALUES (1, 'date', 'Unrelated', '2026-12-11')")
            store.set_meta(self.db, "orphans_adopted", None)
        self.db.close()
        self.db = store.open_store()
        self.addCleanup(self.db.close)
        self.assertEqual(self.items("text, message_id", "kind = 'date'"),
                         [("VPN access resolution by Jiří Veselý", 1), ("Unrelated", None)])   # no guessing

    def test_daily_backup_and_rotation(self):
        self.save([mail(1)], action_items=[action()])
        cfg = {**self.cfg, "backup_keep": 2}
        paths = [backup.backup(self.db, cfg, NOW + dt.timedelta(days=d)) for d in (0, 0, 1, 2)]
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(sorted(p.name for p in config.backup_dir().iterdir()),
                         ["mail-2026-12-09.db", "mail-2026-12-10.db"])
        copy = sqlite3.connect(paths[-1])
        self.assertEqual(copy.execute("SELECT text FROM items").fetchall(), [("Deploy",)])
        copy.close()
        self.assertIsNone(backup.backup(self.db, {**self.cfg, "backup_keep": 0}, NOW))


if __name__ == "__main__":
    unittest.main()
