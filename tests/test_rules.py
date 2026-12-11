"""Pravidla jedním klikem."""
import unittest

from helpers import StoreCase, action, mail
from mailroom import rules


class Rules(StoreCase):
    def test_mute_thread_and_sender_rules(self):
        self.save([mail(1, conversation=5), mail(2, conversation=6, sender="Newsletter", address="news@x")],
                  action_items=[action(1)],
                  important=[{"email": 1, "note": "Thread news", "priority": "high"},
                             {"email": 2, "note": "Promo", "priority": "normal"}],
                  dates=[{"email": 1, "date": "2026-12-20", "what": "Release"}])
        rules.add_rule(self.cfg, "mute", 2)       # item 2 = important note of thread 5
        rules.add_rule(self.cfg, "fyi", 3)        # item 3 = note from news@x
        # už uložené: důležité → FYI, termín pryč, úkol zůstává (zavírá ho jen uživatel)
        self.assertEqual(self.items("kind, text"), [("action", "Deploy"), ("fyi", "Thread news"), ("fyi", "Promo")])
        self.assertNotIn("Release", self.note())
        # další pošta z vlákna / od odesílatele jde rovnou do FYI a neupozorňuje
        created = self.save([mail(3, conversation=5, minutes=5), mail(4, conversation=7, address="news@x", minutes=5)],
                            action_items=[action(1, "Do more"), action(2, "Buy now")])
        self.assertEqual(self.items("kind", f"id IN ({created[0]}, {created[1]})"), [("fyi",), ("fyi",)])
        saved = [tuple(r) for r in self.db.execute("SELECT kind, key, effect, label FROM rules ORDER BY id")]
        self.assertEqual(saved, [("thread", "5", "fyi", "Deploy"), ("sender", "news@x", "fyi", "Newsletter <news@x>")])
        rules.remove_rule(1)
        self.save([mail(5, conversation=5, minutes=9)], action_items=[action(1, "Unmuted again")])
        self.assertEqual(self.items("kind", "text = 'Unmuted again'"), [("action",)])

    def test_sender_always_important(self):
        self.save([mail(1, address="boss@x")], fyi=[{"email": 1, "note": "Short note"}])
        rules.add_rule(self.cfg, "high", 1)
        self.assertEqual(self.items("kind, priority"), [("important", "high")])
        self.save([mail(2, conversation=2, address="boss@x", minutes=5)],
                  action_items=[action(1, "Do it", priority="low")])
        self.save([mail(3, conversation=3, address="boss@x", minutes=6)], fyi=[{"email": 1, "note": "FYI from boss"}])
        self.assertEqual(self.items("kind, priority", "message_id IN (2, 3)"),
                         [("action", "high"), ("important", "high")])
        self.save([mail(9, conversation=9, sent=True)], action_items=[action()])
        self.assertEqual(self.items("id", "message_id = 9"), [])     # z vlastní odeslané zprávy nic nevzniká

if __name__ == "__main__":
    unittest.main()
