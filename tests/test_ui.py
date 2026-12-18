"""State for Raycast."""
import contextlib
import datetime as dt
import io
import sys
import unittest

from helpers import NOW, StoreCase, action, mail
from mailroom import (cli, config, directory, feedback, meetings, notes, notifications, review, rules, services,
                         store, tracking, ui)


class State(StoreCase):
    def test_state_for_the_ui(self):
        self.save([mail(1), mail(2, conversation=2, subject="Planning",
                                 invite={"method": "REQUEST", "start": "2026-12-10 09:30", "attendees": 3})],
                  action_items=[action(1)])
        rules.add_rule(self.cfg, "mute", 1)
        self.patch(services, "health", lambda cfg, db: {"problems": []})
        state = ui.state(self.cfg)
        self.assertEqual([a["text"] for a in state["actions"]], ["Deploy"])
        self.assertEqual((state["actions"][0]["address"], state["actions"][0]["thread"]), ("alice@x", "Deploy"))
        self.assertEqual([(i["text"], i["due"]) for i in state["invites"]], [("Planning", "2026-12-10 09:30")])
        self.assertEqual([(r["kind"], r["effect"], r["label"]) for r in state["rules"]], [("thread", "fyi", "Deploy")])
        self.assertEqual(sorted(state), ["accounts", "actions", "done", "health", "important", "invites", "meetings", "note",
                                         "promises", "quality", "recent", "rules", "snoozed", "suggestions", "upcoming", "waiting"])

    def test_clicks_are_feedback_on_how_the_model_sorted(self):
        self.save([mail(1, subject="Real"), mail(2, conversation=2, subject="Noise"), mail(3, conversation=3, subject="Missed"),
                   mail(4, conversation=4, subject="Flagged", flagged=True)],
                  action_items=[action(1, "Real task"), action(2, "Not really")],
                  important=[{"email": 3, "note": "Please send the report", "priority": "normal"}])
        ui.set_status(self.cfg, 1, "done")
        ui.set_status(self.cfg, 2, "dismissed")
        ui.make_task(self.cfg, 3)                                     # the model missed the task
        ui.set_status(self.cfg, self.items("id", "origin = 'flag'")[0][0], "done")   # flag says nothing of model
        ui.set_status(self.cfg, 3, "done")                            # nor does a manually made task
        self.assertEqual(self.items("kind, status, origin", "id = 3"), [("action", "done", "user")])
        quality = feedback.quality(self.db, dt.datetime.now().astimezone())
        self.assertEqual((quality["real"], quality["wrong"], quality["missed"], quality["precision"]), (1, 1, 1, 0.5))
        cases = feedback.cases(self.db)
        self.assertEqual([(c["subject"], c["said"], c["expect"]) for c in cases],
                         [("Real", "action", "action"), ("Noise", "action", "other"), ("Missed", "important", "action")])
        self.assertEqual((cases[0]["sender"], cases[0]["recipients"], cases[0]["body"]),
                         ("Alice <alice@x>", "Bob Brown <bob@x>, Carol White <carol@x>", "Can you deploy?"))
        ui.set_status(self.cfg, 2, "open")                            # I changed my mind
        self.assertEqual(feedback.quality(self.db, dt.datetime.now().astimezone())["wrong"], 0)
        with self.assertRaises(SystemExit):
            ui.make_task(self.cfg, 1)

    def test_repeated_not_a_task_suggests_a_rule_once(self):
        now = dt.datetime.now().astimezone()
        self.save([mail(n, conversation=n, sender="Notifier", address="noreply@x", subject=f"Report {n}") for n in (1, 2, 3)]
                  + [mail(4, conversation=4), mail(5, conversation=4, minutes=5), mail(6, conversation=6, sender="Dave",
                                                                                        address="dave@x")],
                  action_items=[action(n, f"Task {n}") for n in range(1, 7)])
        for item in (1, 2):
            ui.set_status(self.cfg, item, "dismissed")
        self.assertEqual(feedback.suggestions(self.scope(), now), [])                 # twice means nothing yet
        for item in (3, 4, 5):
            ui.set_status(self.cfg, item, "dismissed")
        ui.set_status(self.cfg, 6, "done")
        found = feedback.suggestions(self.scope(), now)
        self.assertEqual([(f["key"], f["rule"], f["item"], f["count"], f["label"]) for f in found],
                         [("sender:noreply@x", "fyi", 3, 3, "Notifier"), ("thread:4", "mute", 5, 2, "Deploy")])
        rules.add_rule(self.cfg, "fyi", 3)                                       # an accepted suggestion disappears
        feedback.decline(self.db, "thread:4")                                    # so does a declined one
        self.assertEqual(feedback.suggestions(self.scope(), now), [])

    def test_task_untouched_for_long_is_asked_about_once(self):
        old = NOW - dt.timedelta(days=20)
        self.save([mail(1)], action_items=[action(1, "Old task")], now=old)
        self.save([mail(2, conversation=2)], action_items=[action(1, "Fresh task")])
        self.patch(services, "health", lambda cfg, db: {"problems": []})
        self.assertEqual([(a["text"], a["stale"]) for a in ui.state(self.cfg, NOW)["actions"]],
                         [("Old task", True), ("Fresh task", False)])
        notifications.notify_stale(self.cfg, tracking.stale_tasks(self.scope(), NOW))
        notifications.notify_stale(self.cfg, tracking.stale_tasks(self.scope(), NOW + dt.timedelta(days=1)))
        self.assertEqual(self.notified, [("Still relevant?", "Old task")])
        ui.keep(self.cfg, 1)                                                     # "Still open": valid, do not ask
        later = dt.datetime.now().astimezone() + dt.timedelta(days=1)
        self.assertEqual([a["stale"] for a in ui.state(self.cfg, later)["actions"]], [False, False])
        self.assertEqual(tracking.stale_tasks(self.scope(), later), [])
        self.assertEqual(self.items("closed_by", "id = 1"), [(None,)])           # nothing else changed

    def test_weekly_review_note(self):
        week_ago = NOW - dt.timedelta(days=9)
        self.save([mail(1, subject="Old"), mail(2, conversation=2, sent=True)],
                  action_items=[action(1, "Long open")],
                  waiting_for=[{"email": 2, "who": "Bob Brown", "what": "Confirm the date"}],
                  promises=[{"email": 2, "what": "Send the plan", "due": ""}], now=week_ago)
        self.assertEqual(self.items("kind", "kind = 'promise'"), [])                     # not from a just-sent message
        self.save([mail(4, conversation=4, sent=True, new=True)],
                  promises=[{"email": 1, "what": "Send the plan", "due": ""}], now=week_ago)
        self.save([mail(3, conversation=3)], action_items=[action(1, "Closed one")])
        ui.set_status(self.cfg, self.items("id", "text = 'Closed one'")[0][0], "done")
        friday = dt.datetime(2026, 12, 11, 15, 0).astimezone()
        self.assertIsNone(review.weekly(self.scope(), friday.replace(hour=9)))      # before the set hour
        path = review.weekly(self.scope(), friday)
        self.assertEqual(path.name, "2026-W50 Mail review.md")
        text = path.read_text()
        for line in ("## Closed this week (1)", "- ✅ Closed one — *Alice* · you", "- 12 d · Long open — *Alice*",
                     "## Promised and not done", "- 3 d · **Bob Brown**: Confirm the date",
                     "- 1 of 1 tasks it proposed were real"):
            self.assertIn(line, text)
        self.assertIsNone(review.weekly(self.scope(), friday.replace(hour=18)))     # once a week
        with self.db:
            store.set_meta(self.db, "last_review", None)
        saturday = friday + dt.timedelta(days=1)
        self.assertIsNone(review.weekly(self.scope(), friday - dt.timedelta(days=1)))    # not yet on Thursday
        self.assertEqual(review.weekly(self.scope(), saturday.replace(hour=8)).name, path.name)   # missed Friday
        self.patch(review, "write", lambda scope, now: (_ for _ in ()).throw(PermissionError("vault")))
        with self.db:
            store.set_meta(self.db, "last_review", None)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(review.weekly(self.scope(), saturday))        # cannot write: the run does not crash
        notes.import_notes(self.db, self.cfg)                                            # review is no daily note
        self.assertEqual(self.items("status", "text = 'Long open'"), [("open",)])

    def test_review_command_writes_the_note_now(self):
        self.save([mail(1)], action_items=[action(1, "Long open")])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(cli._command(self.cfg, "review", []))
        self.assertIn("Long open", (self.root / "notes" / out.getvalue().split("/notes/")[1].strip()).read_text())

    def test_meeting_prep_shows_people_what_is_open_and_shared_threads(self):
        self.save([mail(1, subject="Deploy"), mail(2, conversation=2, sender="Dave", address="dave@x", subject="Other")],
                  action_items=[action(1, "Deploy it")], threads=[{"email": 1, "state": "Alice waits."}])
        meeting = {"key": "7:1", "title": "Sync", "start": NOW + dt.timedelta(hours=2),
                   "attendees": [{"name": "Alice", "email": "alice@x"}, {"name": "Eve", "email": "eve@x"}]}
        meetings.prep_meetings(self.scope({**self.cfg, "meeting_prep_minutes": 180}), NOW, [meeting])
        prep = directory.meeting(self.cfg, "7:1", NOW)
        self.assertEqual(([a["text"] for a in prep["actions"]], [t["title"] for t in prep["threads"]]),
                         (["Deploy it"], ["Deploy"]))
        self.assertEqual([(p["name"], p["person"] is not None) for p in prep["attendees"]], [("Alice", True), ("Eve", False)])
        self.assertEqual(notifications.ui_url(meeting="7:1"),
                         notifications.UI_URL + "?context=%7B%22meeting%22%3A%20%227%3A1%22%7D")
        self.assertTrue(notifications.UI_URL.startswith("raycast://extensions/"))
        ui.snooze(self.cfg, 1, "2027-01-15")                                     # a snoozed task does not count
        self.assertEqual(directory.meeting(self.cfg, "7:1", NOW)["actions"], [])
        for key, when in (("nope", NOW), ("7:1", NOW + dt.timedelta(hours=3))):  # unknown / already started
            with self.assertRaises(SystemExit):
                directory.meeting(self.cfg, key, when)

    def test_undo_puts_everything_back_and_keep_changes_nothing_else(self):
        self.save([mail(1), mail(2, conversation=2, subject="Note")], action_items=[action(1, "Deploy")],
                  important=[{"email": 2, "note": "Read this", "priority": "normal"}])
        with self.db:
            self.db.execute("UPDATE items SET replied_at = '2026-12-08T10:00', origin = 'flag' WHERE id = 1")
        before = self.items("status, closed_by, replied_at, kept_at", "id = 1")
        ui.set_status(self.cfg, 1, "done")                                       # by mistake …
        ui.undo(self.cfg, 1)                                                     # … and back
        self.assertEqual(self.items("status, closed_by, replied_at, kept_at", "id = 1"), before)
        self.assertIn("💬 replied", self.note())
        with self.assertRaises(SystemExit):
            ui.undo(self.cfg, 1)                                                 # second time there is nothing to undo
        ui.keep(self.cfg, 1)                                                     # "Still open"
        self.assertEqual(self.items("status, closed_by, replied_at, kept_at IS NOT NULL", "id = 1"),
                         [("open", None, None, 1)])
        ui.make_task(self.cfg, 2)                                                # a missed task …
        ui.set_status(self.cfg, 2, "done")
        ui.set_status(self.cfg, 2, "open")
        ui.undo(self.cfg, 2)
        self.assertEqual(self.items("status", "id = 2"), [("done",)])
        quality = feedback.quality(self.db, dt.datetime.now().astimezone())
        self.assertEqual((quality["missed"], quality["real"]), (1, 0))           # … stays "missed"
        self.patch(services, "health", lambda cfg, db: {"problems": []})
        state = ui.state(self.cfg, NOW)  # "recent" = the week before NOW, not before today
        self.assertEqual([(i["id"], bool(i["tasked"])) for i in state["recent"]], [(1, True), (2, True)])

    def test_suggestions_spare_people_and_threads_i_take_tasks_from(self):
        now = dt.datetime.now().astimezone()
        self.save([mail(9, conversation=9, sent=True)])                          # this tells us my address
        self.save([mail(n, conversation=4, subject="Thread", minutes=n) for n in (1, 2, 3, 4)]
                  + [mail(n, conversation=n, sender="Me", address="me@x", subject="Note to self") for n in (5, 6, 7)],
                  action_items=[action(n, f"Task {n}") for n in range(1, 8)])
        for item in (1, 2, 5, 6, 7):
            ui.set_status(self.cfg, item, "dismissed")
        ui.set_status(self.cfg, 3, "done")                                       # one acked from thread, one from Alice
        self.assertEqual(feedback.suggestions(self.scope(), now), [])

    def test_snoozed_task_leaves_the_list_and_keeps_its_place_in_the_note(self):
        self.save([mail(1)], action_items=[action(1, "Deploy")])
        ui.snooze(self.cfg, 1, "2026-12-14")
        self.patch(services, "health", lambda cfg, db: {"problems": []})
        state = ui.state(self.cfg)
        self.assertEqual((state["actions"], [(i["text"], i["snoozed_until"]) for i in state["snoozed"]]),
                         ([], [("Deploy", "2026-12-14T08:00")]))
        self.assertIn("- [ ] Deploy — *Alice* · [mail](message://%3C1%40x%3E) ⏳ 2026-12-14 ^ms1", self.note())
        ui.snooze(self.cfg, 1, "thread")
        self.assertIn("💤 until the thread moves", self.note())
        with self.db:
            self.db.execute("UPDATE items SET replied_at = '2026-12-08'")
        ui.snooze(self.cfg, 1, "off")                                 # wake now: the "replied" mark stays
        self.assertEqual(self.items("status, snoozed_until, replied_at"), [("open", None, "2026-12-08")])
        ui.snooze(self.cfg, 1, "thread")
        ui.set_status(self.cfg, 1, "open")                            # reopening clears both snooze and mark
        self.assertEqual(self.items("status, snoozed_until, replied_at"), [("open", None, None)])
        for wrong in ("someday", "2026-13-45"):
            with self.assertRaises(SystemExit):
                ui.snooze(self.cfg, 1, wrong)

    def test_due_date_can_be_set_by_hand(self):
        self.save([mail(1)], action_items=[action(1, "Deploy")])
        ui.set_due(self.cfg, 1, "2026-12-14")
        self.assertIn("📅 2026-12-14", self.note())
        ui.set_due(self.cfg, 1, "none")
        self.assertEqual(self.items("due"), [(None,)])
        with self.assertRaises(SystemExit):
            ui.set_due(self.cfg, 1, "friday")

    def test_everything_i_have_with_one_person(self):
        self.save([mail(1, subject="Deploy"), mail(2, conversation=2, sender="Dave", address="dave@x", subject="Other"),
                   mail(3, conversation=3, sent=True, to="Alice <alice@x>", subject="Budget"),
                   mail(4, conversation=4, sender="Dave", address="dave@x", to="Me <me@x>", cc="Alice <alice@x>",
                        subject="Minutes")],
                  action_items=[action(1, "Deploy it"), action(2, "For Dave")],
                  waiting_for=[{"email": 3, "who": "Alice", "what": "Approve the budget"}],
                  fyi=[{"email": 4, "note": "Minutes"}], threads=[{"email": 1, "state": "Alice waits for the deploy."}])
        listed = directory.people(self.cfg)
        self.assertEqual([(p["name"], p["actions"], p["waiting"]) for p in listed[:2]], [("Alice", 1, 1), ("Dave", 1, 0)])
        self.assertNotIn("me@x", [p["address"] for p in listed])
        alice = directory.person(self.cfg, "alice@x", NOW)
        self.assertEqual(([a["text"] for a in alice["actions"]], [w["question"] for w in alice["waiting"]]),
                         (["Deploy it"], ["Approve the budget"]))
        self.assertEqual(sorted(t["title"] for t in alice["threads"]), ["Budget", "Deploy", "Minutes"])
        self.assertEqual([t["state"] for t in alice["threads"] if t["title"] == "Deploy"], ["Alice waits for the deploy."])
        self.assertEqual(directory.person(self.cfg, str(alice["person"]["id"]), NOW)["person"]["address"], "alice@x")
        with self.assertRaises(SystemExit):
            directory.person(self.cfg, "nobody@x")

    def test_stop_waiting_can_be_undone(self):
        self.save([mail(1, sent=True)], waiting_for=[{"email": 1, "who": "Bob Brown", "what": "Confirm"}])
        ui.unwait(1)
        self.assertEqual([r[0] for r in self.db.execute("SELECT status FROM waiting")], ["dismissed"])
        ui.unwait(1, back=True)
        self.assertEqual([r[0] for r in self.db.execute("SELECT status FROM waiting")], ["open"])
        for wrong in (lambda: ui.unwait(99), lambda: ui.unwait(1, back=True), lambda: rules.remove_rule(99)):
            with self.assertRaises(SystemExit):
                wrong()


class CommandLine(StoreCase):
    """What the user and the agent see when something goes wrong."""

    def run_cli(self, *argv):
        self.patch(sys, "argv", ["mailroom.py", *argv])
        self.patch(cli, "_link_entry_point", lambda: None)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            cli.main()
        return out.getvalue()

    def test_broken_config_is_reported_once_and_shown_in_health(self):
        config.config_file().write_text("{ not json")
        for _ in range(2):
            with self.assertRaises(SystemExit) as failed:
                self.run_cli()
            self.assertIn("nejde načíst", str(failed.exception))
        self.assertEqual([title for title, _ in self.notified], ["Mailroom failed"])     # only the first time
        self.assertIn("nejde načíst", store.get_meta(self.db, "last_error"))
        for bad in ('{"lookback_hours": "96"}', '{"ignore": 5}', '[1]', '{"schedule": 30}', '{"schedule": {"hour": 7}}',
                    '{"schedule": {"every_minutes": 0}}', '{"review": {"weekday": 8, "hour": 14}}'):
            config.config_file().write_text(bad)
            with self.assertRaises(SystemExit):
                config.load_config()
        config.config_file().write_text('{"bulk_recipients": "all@x"}')
        self.assertEqual(config.load_config()["bulk_recipients"], ["all@x"])

    def test_wrong_arguments_end_with_a_message(self):
        config.config_file().write_text("{}")
        for argv in (["done"], ["done", "²"], ["unwait", "99"], ["rule", "remove", "99"], ["rule", "bogus", "1"],
                     ["--hours", "0"], ["--hours", "nan"], ["--hours", "-5"], ["restore", "2020-01-01"]):
            with self.assertRaises(SystemExit) as failed:
                self.run_cli(*argv)
            self.assertNotIn(failed.exception.code, (None, 0), argv)


if __name__ == "__main__":
    unittest.main()
