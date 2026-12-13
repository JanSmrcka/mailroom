"""Triage by the model: batches, checking references to e-mails and asking again about omitted messages."""
import io
import json
import sys
import unittest

from helpers import StoreCase, action, mail, summary
from mailroom import llm
from mailroom.summarize import summarize


class Summarize(StoreCase):
    def setUp(self):
        super().setUp()
        self.patch(sys, "stdout", io.StringIO())

    def answers(self, *replies):
        """The model returns the given answers in turn (dict → JSON)."""
        queue = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.patch(llm, "chat", lambda cfg, system, user, schema=None: self.prompts.append(user) or queue.pop(0))

    def test_references_are_checked_and_normalised(self):
        self.answers(summary(action_items=[action("1", "Do it"), action(2.0, "And this"), action(7, "Not asked"),
                                           action(None, "No mail"), action(True, "Nonsense")],
                             fyi=[{"email": 3, "note": "ok"}, "junk"]))
        result = summarize([mail(1), mail(2, conversation=2), mail(3, conversation=3)], self.cfg)
        self.assertEqual([(a["email"], a["task"]) for a in result["action_items"]], [(1, "Do it"), (2, "And this")])
        self.assertEqual(result["fyi"], [{"email": 3, "note": "ok"}])

    def test_batch_cannot_speak_about_mail_from_another_batch(self):
        self.cfg["num_ctx"] = 400                                  # each message gets a batch of its own
        wrong = summary(action_items=[action(1, "Renumbered from one")])
        self.answers(summary(fyi=[{"email": 1, "note": "first"}]), wrong, summary(fyi=[{"email": 2, "note": "second"}]))
        result = summarize([mail(1, body="x" * 600), mail(2, conversation=2, body="y" * 600)], self.cfg)
        self.assertEqual(result["action_items"], [])
        self.assertEqual([f["email"] for f in result["fyi"]], [1, 2])       # asked again about the second one

    def test_skipped_mail_is_asked_again_alone(self):
        self.answers(summary(fyi=[{"email": 1, "note": "newsletter"}]),
                     "```json\n" + json.dumps(summary(action_items=[action(2, "Help the tester")])) + "\n```")
        result = summarize([mail(1), mail(2, conversation=2, subject="Bug"), mail(3, conversation=3, sent=True)],
                           self.cfg)
        self.assertEqual([a["task"] for a in result["action_items"]], ["Help the tester"])
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("Subject: Bug", self.prompts[1])
        self.assertNotIn("### EMAIL 1\n", self.prompts[1])

    def test_a_reply_that_is_not_json_is_asked_for_once_more(self):
        self.answers("not json", summary(fyi=[{"email": 1, "note": "ok"}]))
        self.assertEqual(summarize([mail(1)], self.cfg)["fyi"], [{"email": 1, "note": "ok"}])
        self.answers("not json", "[1, 2]", "never asked")
        with self.assertRaises(llm.Failed) as failed:
            llm.chat_json(self.cfg, "system", "user", {}, "Nevyšlo to.")
        self.assertEqual(failed.exception.code, "Nevyšlo to.")
        self.assertEqual(len(self.prompts), 4)


if __name__ == "__main__":
    unittest.main()
