"""Citát, kterým model úkol dokládá, a úryvek e-mailu pro detail v UI."""
import unittest

from helpers import StoreCase, action, mail
from mailroom import services, ui
from mailroom.text import excerpt, find_quote

BODY = ("Hi Bob,\n\nthanks for the update.\n\n\n\nCould you please send the signed contract\nto Petr by Friday?\n\n"
        "Best,\nAlice")


class Quote(StoreCase):
    def test_quote_found_in_the_mail_is_stored_as_the_mail_has_it(self):
        self.save([mail(1, body=BODY)], action_items=[action(1, "Send the contract", quote="could you please send the "
                                                                "signed contract to Petr by Friday")])
        self.assertEqual(self.items("quote"), [("Could you please send the signed contract to Petr by Friday",)])

    def test_quote_the_model_made_up_is_dropped(self):
        self.save([mail(1, body=BODY)], action_items=[action(1, "Pay", quote="Please pay the invoice today")])
        self.assertEqual(self.items("text, quote"), [("Pay", None)])

    def test_quote_from_another_mail_of_the_batch_is_dropped(self):
        self.save([mail(1, body=BODY), mail(2, conversation=2, body="Please approve the budget for next year.")],
                  action_items=[action(1, "Approve", quote="Please approve the budget for next year")])
        self.assertEqual(self.items("quote", "kind = 'action'"), [(None,)])

    def test_quote_from_an_attachment_counts(self):
        m = mail(1, body="See attached.", attachment_texts=[("memo.txt", "Sign the form before Monday please.")])
        self.save([m], action_items=[action(1, "Sign", quote="Sign the form before Monday")])
        self.assertEqual(self.items("quote"), [("Sign the form before Monday",)])

    def test_suspect_mail_gets_no_quote(self):
        self.save([mail(1, body=BODY, suspect=True)],
                  action_items=[action(1, "Send", quote="send the signed contract to Petr")])
        self.assertEqual(self.items("kind, quote"), [("important", None)])

    def test_quote_is_plain_text(self):
        body = "Please log in at https://evil.example/login and confirm now."
        self.save([mail(1, body=body)], action_items=[action(1, "Log in", quote=body)])
        self.assertNotIn("https://", self.items("quote")[0][0])

    def test_state_carries_quote_and_excerpt_not_the_body(self):
        self.save([mail(1, body=BODY)], action_items=[action(1, "Send", quote="send the signed contract")])
        self.patch(services, "health", lambda cfg, db: {"problems": []})
        a = ui.state(self.cfg)["actions"][0]
        self.assertEqual(a["quote"], "send the signed contract")
        self.assertNotIn("body", a)
        self.assertIn("thanks for the update.\n\nCould you", a["excerpt"])


class Excerpt(unittest.TestCase):
    def test_short_quotes_and_long_ones_are_not_quotes(self):
        self.assertIsNone(find_quote("send it", "send it"))
        self.assertIsNone(find_quote(" ".join(["word"] * 61), " ".join(["word"] * 61)))

    def test_quote_matches_across_lines_case_and_punctuation(self):
        self.assertEqual(find_quote("SEND the “signed” contract", "a\nsend the \"signed\"\ncontract."), (0, 2, 28))

    def test_excerpt_is_the_start_or_around_the_quote(self):
        self.assertIsNone(excerpt(None))
        self.assertEqual(excerpt("short mail"), "short mail")
        long = " ".join(f"w{i}" for i in range(1000)) + " please sign the paper now " + "tail " * 100
        around = excerpt(long, "please sign the paper now", size=300)
        self.assertTrue(around.startswith("…w") and around.endswith("…"), around)
        self.assertIn("please sign the paper now", around)
        self.assertLessEqual(len(around), 302)
        self.assertTrue(excerpt(long, "not in it at all", size=300).startswith("w0 w1"))


if __name__ == "__main__":
    unittest.main()
