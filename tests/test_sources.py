"""Mail sources and disabling accounts."""
import contextlib
import datetime as dt
import io
import json
import types

from helpers import NOW, PipelineCase, StoreCase, action, mail
from mailroom import (cli, config, directory, drafts, feedback, mailbox, meetings, notifications, pipeline, review,
                      sources, store, tracking, ui, waiting)
from mailroom.sources import account_on

REAL_GET = sources.get   # StoreCase replaces it in tests


class AccountSwitch(StoreCase):
    def test_account_is_off_by_name_in_any_case_or_by_the_old_filter(self):
        cfg = {"accounts_off": ["Gmail"], "account_filter": ""}
        self.assertFalse(account_on(cfg, "gmail"))
        self.assertTrue(account_on(cfg, "Work"))
        self.assertFalse(account_on({"accounts_off": [], "account_filter": "work"}, "Home"))
        self.assertTrue(account_on({"accounts_off": [], "account_filter": "work"}, "Work Exchange"))

    def test_gate_drops_mail_of_a_switched_off_account_whatever_the_source_returns(self):
        fake = types.SimpleNamespace(
            fetch_messages=lambda cfg, since, sent=False, flagged=False, missing=None: [mail(1), mail(2, account="Gmail")],
            thread_messages=lambda cfg, conversation, limit: [mail(1), mail(2, account="Gmail")])
        self.patch(sources, "get", lambda cfg: fake)
        cfg = {**self.cfg, "accounts_off": ["gmail"]}
        self.assertEqual([m["id"] for m in mailbox.fetch_messages(cfg, NOW)], [1])
        self.assertEqual([m["id"] for m in mailbox.thread_messages(cfg, 1, 100)], [1])

    def test_unknown_source_is_a_clear_error(self):
        with self.assertRaises(SystemExit):
            REAL_GET({"source": "pop3"})
        self.assertEqual(REAL_GET({}).NAME, "apple_mail")

    def test_switching_off_hides_its_items_and_waits_and_writes_only_that_key(self):
        config.config_file().write_text(json.dumps({"model": "mine", "reader": "Me"}))
        self.save([mail(1), mail(2, conversation=2, account="Gmail", subject="Sale"),
                   mail(3, conversation=3, sent=True, account="Gmail", subject="Question")],
                  action_items=[action(1, "Deploy"), action(2, "Buy shoes")],
                  waiting_for=[{"email": 3, "who": "Bob Brown", "what": "Confirm the date"}])
        with self.db:
            store.set_meta(self.db, "mail_state", "unchanged")
            store.set_meta(self.db, "accounts", json.dumps(["Gmail", "Work", "Home"]))
        self.patch(ui.services, "health", lambda cfg, db: {"problems": []})
        before = ui.state(self.cfg)
        self.assertEqual(sorted(a["text"] for a in before["actions"]), ["Buy shoes", "Deploy"])
        self.assertEqual(len(before["waiting"]), 1)

        self.assertEqual(ui.set_account(self.cfg, "Gmail", False), {"name": "Gmail", "on": False})
        cfg = config.load_config()
        self.assertEqual((cfg["accounts_off"], cfg["model"], cfg["reader"]), (["Gmail"], "mine", "Me"))
        self.assertEqual(config.config_file().stat().st_mode & 0o777, 0o600)
        self.assertIsNone(store.get_meta(self.db, "mail_state"))   # the agent looks again
        after = ui.state({**self.cfg, "accounts_off": cfg["accounts_off"]})
        self.assertEqual([a["text"] for a in after["actions"]], ["Deploy"])
        self.assertEqual(after["waiting"], [])
        self.assertEqual(after["accounts"], [{"name": "Gmail", "on": False}, {"name": "Home", "on": True},
                                             {"name": "Work", "on": True}])

        ui.set_account(self.cfg, "gmail", True)   # enabling works with different letter case too
        self.assertEqual(config.load_config()["accounts_off"], [])

    def test_turning_on_an_account_the_old_filter_kept_out_moves_the_filter_into_the_list(self):
        config.config_file().write_text(json.dumps({"account_filter": "eli"}))
        with self.db:
            store.set_meta(self.db, "accounts", json.dumps(["ELI", "Gmail", "Personal"]))
        self.assertEqual([a["on"] for a in ui.accounts(config.load_config(), {"ELI", "Gmail", "Personal"})],
                         [True, False, False])
        ui.set_account(config.load_config(), "Personal", True)
        cfg = config.load_config()
        self.assertEqual((cfg["account_filter"], cfg["accounts_off"]), ("", ["Gmail"]))
        self.assertEqual([a["on"] for a in ui.accounts(cfg, {"ELI", "Gmail", "Personal"})], [True, False, True])

    def test_filter_is_not_converted_before_the_other_accounts_are_known(self):
        config.config_file().write_text(json.dumps({"account_filter": "eli"}))
        self.save([mail(1, account="ELI")])
        with self.assertRaises(SystemExit):
            ui.set_account(config.load_config(), "ELI", False)   # else Gmail, unknown to the UI, gets enabled
        self.assertEqual(config.load_config()["account_filter"], "eli")

    def test_filter_is_not_converted_before_the_agent_listed_the_accounts(self):
        config.config_file().write_text(json.dumps({"account_filter": "eli", "accounts_off": ["Old"]}))
        self.save([mail(1, account="ELI"), mail(2, conversation=2, account="Old")])
        with self.assertRaises(SystemExit):   # "Old" is known, Gmail the agent never listed is not
            ui.set_account(config.load_config(), "ELI", False)

    def test_no_draft_and_no_thread_context_from_an_account_that_is_off(self):
        self.save([mail(1, account="Gmail", body="Gmail private body"), mail(2, account="Work", minutes=5)],
                  action_items=[action(1, "Buy"), action(2, "Deploy")])
        cfg = {**self.cfg, "accounts_off": ["Gmail"]}
        with self.assertRaises(SystemExit):
            drafts.draft_reply(cfg, self.items("id", "text = 'Buy'")[0][0])
        with self.db:
            self.db.execute("INSERT INTO threads (conversation, state) VALUES (1, 'Gmail secret state')")
        batch = [mail(3, account="Work", minutes=10)]
        pipeline.annotate(self.scope(cfg), batch)
        self.assertEqual((batch[0]["tstate"], batch[0]["topen"]), (None, None))
        drafts.draft_reply(cfg, self.items("id", "text = 'Deploy'")[0][0])
        user = self.prompts[-1][1]
        self.assertIn("Can you deploy?", user)
        self.assertNotIn("Gmail private body", user)    # earlier message of the thread, account off
        self.assertNotIn("Gmail secret state", user)    # thread state touching that account

    def test_items_of_an_account_that_is_off_show_up_nowhere(self):
        week_ago = NOW - dt.timedelta(days=20)
        self.save([mail(1, address="bob@x", sender="Bob"),
                   mail(2, conversation=2, account="Gmail", address="bob@x", sender="Bob", subject="Shoes"),
                   mail(3, conversation=3, sent=True, account="Gmail", subject="Shoes question")],
                  action_items=[action(1, "Deploy"), action(2, "Buy shoes")],
                  waiting_for=[{"email": 3, "who": "Bob", "what": "Shoe size"}], now=week_ago)
        with self.db:
            self.db.execute("UPDATE items SET snoozed_until = '2026-12-01T08:00' WHERE text = 'Buy shoes'")
        cfg = {**self.cfg, "accounts_off": ["Gmail"], "digest_hour": 0}
        self.patch(meetings, "my_addresses", lambda db: set())
        seen = []
        everything = lambda: " ".join(map(str, seen + self.notified))

        pipeline.wake(self.db, cfg, NOW)   # woken, but not announced
        seen.append([r["text"] for r in tracking.stale_tasks(self.scope(cfg), NOW)])
        seen.append([r["question"] for r in waiting.nudge(self.scope(cfg), NOW, 10)])
        notifications.digest(self.scope(cfg), NOW)
        seen.append(review.write(self.scope(cfg), NOW).read_text())
        seen.append(directory.people(cfg))
        bob = directory.person(cfg, "bob@x", NOW)
        seen.append(bob)
        bob_attends = [{"name": "Bob", "email": "bob@x"}]
        seen.append(meetings.related_items(self.scope(cfg), bob_attends))
        self.assertIn("Deploy", everything())
        for secret in ("Buy shoes", "Shoe size", "Shoes"):
            self.assertNotIn(secret, everything(), secret)
        self.assertEqual([a["text"] for a in bob["actions"]], ["Deploy"])
        self.assertEqual([p["waiting"] for p in directory.people(cfg) if p["address"] == "bob@x"], [0])
        # control: with the account on, the same views do show it
        self.assertIn("Buy shoes", str(directory.person(self.cfg, "bob@x", NOW)["actions"]))
        self.assertIn("Shoe size", review.write(self.scope(), NOW).read_text())

    def test_no_rule_suggestion_from_an_account_that_is_off(self):
        now = dt.datetime.now().astimezone()
        self.save([mail(n, conversation=n, account="Gmail", sender="Shop", address="shop@x") for n in (1, 2, 3)],
                  action_items=[action(n, f"Sale {n}") for n in (1, 2, 3)])
        for item in (1, 2, 3):
            ui.set_status(self.cfg, item, "dismissed")
        self.assertEqual([f["label"] for f in feedback.suggestions(self.scope(), now)], ["Shop"])
        cfg = {**self.cfg, "accounts_off": ["Gmail"]}
        self.assertEqual(feedback.suggestions(self.scope(cfg), now), [])

    def test_with_the_old_filter_a_thread_with_a_message_of_no_account_is_off(self):
        self.save([mail(1, account="Work"), mail(2, conversation=2, account="")])
        filtered = store.Scope(self.db, {**self.cfg, "account_filter": "work"})
        self.assertEqual(filtered.off_threads(), {2})           # unknown origin: not shown to the model
        self.assertEqual(store.Scope(self.db, self.cfg).off_threads(), set())

    def test_cli_takes_only_a_sane_account_name(self):
        for rest in (["off"], ["maybe", "Gmail"], ["off", ""], ["off", "Gmail\nWork"], ["off", " Gmail"]):
            with self.assertRaises(SystemExit, msg=rest):
                cli._command(self.cfg, "account", rest)


class AccountsSeenByTheAgent(PipelineCase):
    def test_run_remembers_account_names_for_the_ui(self):
        self.inbox = [mail(1), mail(2, conversation=2, account="Gmail")]
        self.run_at()
        self.assertEqual(json.loads(store.get_meta(self.db, "accounts")), ["Gmail", "Work"])

    def test_switched_off_account_never_reaches_the_model(self):
        self.cfg["accounts_off"] = ["Gmail"]
        self.inbox = [mail(1, subject="Deploy"), mail(2, conversation=2, account="Gmail", subject="Secret sale")]
        self.run_at()
        self.assertTrue(self.prompts)
        self.assertFalse(any("Secret sale" in user for _, user in self.prompts))


if __name__ == "__main__":
    import unittest
    unittest.main()
