"""The whole run: what is picked from Mail, what is remembered and what happens when something fails."""
import contextlib
import datetime as dt
import io
import unittest

from helpers import NOW, PipelineCase, invitation, mail
from mailroom import agent, backup, cli, llm, mailbox, notes, pipeline, services, store, ui

HOUR = dt.timedelta(hours=1)
DAY = dt.timedelta(days=1)


class Collect(PipelineCase):
    def test_dry_run_prints_what_the_model_would_get_and_stores_nothing(self):
        recent = int((dt.datetime.now().astimezone() - NOW).total_seconds() // 60) - 30   # half an hour ago
        self.inbox = [mail(1, subject="Preview me", minutes=recent)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            pipeline.run(self.cfg, None, dry_run=True)
        self.assertIn("Subject: Preview me", out.getvalue())
        self.assertEqual((self.prompts, self.items()), ([], []))
        self.assertIsNone(store.get_meta(self.db, "last_run"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM seen").fetchone()[0], 0)

    def test_question_in_sent_mail_is_tracked_without_new_received_mail(self):
        self.inbox = [mail(1, subject="Old", minutes=-600)]
        self.run_at(NOW)
        self.inbox.append(mail(2, conversation=2, sent=True, minutes=10, subject="Budget"))
        self.asks["Budget"] = ("Bob Brown", "Approve the budget")
        self.run_at(NOW + HOUR)
        self.assertEqual(self.waiting(), [("Bob Brown", "open")])
        self.run_at(NOW + 2 * HOUR)                                # nothing new → model not called
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.waiting(), [("Bob Brown", "open")])

    def test_pause_longer_than_lookback_loses_nothing(self):
        self.inbox = [mail(1, subject="Before")]
        self.run_at(NOW)
        self.inbox += [mail(2, conversation=2, subject="Pay invoice", minutes=5 * 60),
                       mail(3, conversation=3, subject="Recent", minutes=7 * 24 * 60)]
        self.run_at(NOW + 8 * DAY)                                 # Mac was off for a week
        self.assertEqual(sorted(self.summarised()), ["Pay invoice", "Recent"])

    def test_mail_that_reached_mail_late_is_processed(self):
        self.inbox = [mail(1, subject="Before")]
        self.run_at(NOW)
        for day in range(1, 7):                                    # agent runs, Mail is closed
            self.run_at(NOW + day * DAY)
        self.inbox += [mail(2, conversation=2, subject="Synced late", minutes=60),
                       mail(3, conversation=3, sent=True, subject="Sent from phone", minutes=90)]
        self.asks["Sent from phone"] = ("Carol", "Send the report")
        self.run_at(NOW + 6 * DAY + HOUR)
        self.assertEqual(sorted(self.summarised()), ["Sent from phone", "Synced late"])
        self.assertEqual(self.waiting(), [("Carol White", "open")])

    def test_known_message_is_not_summarised_again(self):
        self.inbox = [mail(1, subject="Deploy")]
        self.tasks["Deploy"] = "Deploy it"
        self.run_at(NOW)
        self.inbox = [mail(77, subject="Deploy", link=self.inbox[0]["link"])]   # move: new ID, same message
        self.run_at(NOW + HOUR)
        self.run_at(NOW + 10 * DAY)                                              # window reaches over old mail
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.items("text, status", "kind = 'action'"), [("Deploy it", "open")])

    def test_mail_whose_file_is_not_downloaded_yet_is_picked_up_when_it_arrives(self):
        self.inbox = [mail(1, subject="Before")]
        self.run_at(NOW)
        self.inbox.append(mail(2, conversation=2, subject="Urgent contract", minutes=1))
        self.undownloaded = {2}                                                  # the index knows it, the file not yet
        self.run_at(NOW + dt.timedelta(minutes=2))
        self.assertEqual(len(self.prompts), 1)
        self.undownloaded = set()
        self.run_at(NOW + dt.timedelta(minutes=3))                               # nothing changed in the index
        self.assertEqual(self.summarised(), ["Urgent contract"])

    def test_old_mail_synced_while_the_model_rests_is_not_lost(self):
        self.cfg["model_gap_minutes"] = 5
        self.inbox = [mail(1, subject="Before", minutes=-60)]
        self.run_at(NOW)
        self.inbox.append(mail(2, conversation=2, subject="Recent", minutes=7 * 24 * 60))
        self.run_at(NOW + 7 * DAY + HOUR)                                        # Mac is back after a week
        self.inbox.append(mail(3, conversation=3, subject="Pay invoice", minutes=2 * 24 * 60))   # fetched 1 min later
        self.run_at(NOW + 7 * DAY + HOUR + dt.timedelta(minutes=1))              # deferred: model ran a minute ago
        self.assertEqual(len(self.prompts), 2)
        self.run_at(NOW + 7 * DAY + HOUR + dt.timedelta(minutes=6))
        self.assertEqual(self.summarised(), ["Pay invoice"])

    def test_mail_from_before_the_first_run_is_never_summarised(self):
        self.inbox = [mail(n, conversation=n, subject=f"Pre-install {n}", minutes=-n * 24 * 60) for n in range(2, 20)]
        self.inbox.append(mail(1, subject="First"))
        self.run_at(NOW)
        self.assertEqual(self.summarised(), ["First"])
        for day in range(1, 6):
            self.run_at(NOW + day * DAY)
        # Mail fetched an old message (e.g. into trash): window stretches, but pre-install mail is left alone
        self.inbox.append(mail(50, conversation=50, subject="Late but ours", minutes=3 * 24 * 60))
        self.patch(mailbox, "oldest_indexed_after", lambda cfg, rowid, floor: max(floor, NOW - 25 * DAY))
        self.run_at(NOW + 5 * DAY + HOUR)
        self.assertEqual(self.summarised(), ["Late but ours"])

    def test_message_that_mail_renumbered_keeps_its_task(self):
        self.inbox = [mail(1, subject="Lease", flagged=True)]
        self.run_at(NOW)
        ui.set_status(self.cfg, self.items("id", "kind = 'action'")[0][0], "done")
        self.inbox = [mail(50, subject="Lease", flagged=True, link=self.inbox[0]["link"])]   # rebuilt index
        self.run_at(NOW + HOUR)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.items("message_id, text, status", "kind = 'action'"), [(50, "Follow up: Lease", "done")])
        self.assertEqual([r[0] for r in self.db.execute("SELECT id FROM messages")], [50])

    def test_failed_note_export_is_retried_without_the_model(self):
        self.inbox = [mail(1, subject="Deploy")]
        self.tasks["Deploy"] = "Deploy it"
        export = notes.export_day
        self.patch(notes, "export_day", lambda db, cfg, day: (_ for _ in ()).throw(PermissionError("vault")))
        with self.assertRaises(PermissionError):
            self.run_at(NOW)
        self.assertEqual(self.notified[0][0], "Action · Alice")                  # notification went out anyway
        self.patch(notes, "export_day", export)
        self.run_at(NOW + HOUR)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.items("text", "kind = 'action'"), [("Deploy it",)])
        self.assertIn("Deploy it", self.note())


class Closing(PipelineCase):
    def test_reply_keeps_the_task_open_and_marks_it(self):
        self.inbox = [mail(1, subject="Deploy")]
        self.tasks["Deploy"] = "Deploy it"
        self.run_at(NOW)
        self.inbox.append(mail(2, sent=True, subject="Re: Deploy", minutes=20))
        self.run_at(NOW + HOUR)
        self.assertEqual(self.items("status, replied_at IS NOT NULL", "kind = 'action'"), [("open", 1)])
        self.assertIn("💬 replied", self.note())

    def test_flag_task_survives_archiving_and_closes_when_the_flag_is_removed(self):
        self.inbox = [mail(1, subject="Before")]
        self.run_at(NOW)
        flagged = mail(2, conversation=2, subject="Budget", flagged=True, minutes=-3000)
        self.inbox.append(flagged)
        self.run_at(NOW + HOUR)
        self.assertEqual(self.items("text, status", "origin = 'flag'"), [("Follow up: Budget", "open")])
        self.patch(mailbox, "fetch_messages", lambda *a, **k: [])   # moved out of Inbox
        self.run_at(NOW + 2 * HOUR)
        self.assertEqual(self.items("status", "origin = 'flag'"), [("open",)])
        flagged["flagged"] = False
        self.run_at(NOW + 3 * HOUR)
        self.assertEqual(self.items("status, closed_by", "origin = 'flag'"), [("done", "unflag")])


class Waiting(PipelineCase):
    def test_waiting_ends_when_the_person_really_answers(self):
        self.inbox = [mail(1, subject="Before")]
        self.run_at(NOW)
        self.inbox.append(mail(2, conversation=2, sent=True, subject="Budget", to="Bob Brown <bob@x>", minutes=10))
        self.asks["Budget"] = ("Bob Brown", "Approve the budget")
        self.run_at(NOW + HOUR)
        self.answered = False
        self.inbox.append(mail(3, conversation=2, sender="Bob Brown", address="bob@x", subject="Re: Budget",
                               body="I will look at it next week.", minutes=90))
        self.run_at(NOW + 2 * HOUR)
        self.assertEqual(self.waiting("status, replied_at IS NOT NULL"), [("open", 1)])
        self.answered = True
        self.inbox.append(mail(4, conversation=2, sender="Bob Brown", address="bob@x", subject="Re: Budget",
                               body="Approved.", minutes=150))
        self.run_at(NOW + 3 * HOUR)
        self.assertEqual(self.waiting("status"), [("answered",)])


class Failures(PipelineCase):
    """An error must not start an avalanche: one notification, the model left alone, other work goes on."""

    def run_cli(self, now):
        """A run as the agent launches it, including writing and reporting the error."""
        self.patch(pipeline, "run", lambda cfg, hours, dry_run: self.run_at(now))
        try:
            cli._run(self.cfg, None, False)
        except BaseException:
            pass

    def test_unwritable_vault_is_reported_once_and_does_not_stop_the_rest(self):
        self.inbox = [mail(1, subject="Deploy")]
        self.tasks["Deploy"] = "Deploy it"
        self.patch(notes, "export_day", lambda db, cfg, day: (_ for _ in ()).throw(PermissionError("vault")))
        for minute in range(4):
            self.run_cli(NOW + dt.timedelta(minutes=minute))
        self.assertEqual([title for title, _ in self.notified].count("Mailroom failed"), 1)
        self.assertEqual(len(self.prompts), 1)
        self.assertTrue(backup.backups())                                         # backup ran anyway

    def test_failing_model_is_not_called_every_minute(self):
        self.cfg["model_gap_minutes"] = 5
        self.inbox = [mail(1, subject="Deploy")]
        calls = []
        self.patch(llm, "chat", lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(SystemExit("Ollama neodpovídá")))
        for minute in range(5):
            self.run_cli(NOW + dt.timedelta(minutes=minute))
        self.assertEqual(len(calls), 1)
        self.assertEqual([title for title, _ in self.notified], ["Mailroom failed"])
        self.assertEqual(self.items(), [])

    def test_task_is_announced_even_when_mail_cannot_be_asked_about_flags(self):
        self.inbox = [mail(1, subject="Deploy", flagged=True)]
        self.tasks["Deploy"] = "Deploy it"
        states = mailbox.flag_states
        self.patch(mailbox, "flag_states", lambda cfg, ids: (_ for _ in ()).throw(SystemExit("index is locked")))
        self.run_cli(NOW)
        self.assertEqual([title for title, _ in self.notified], ["Action · Alice", "Mailroom failed"])
        self.patch(mailbox, "flag_states", states)
        self.run_cli(NOW + dt.timedelta(minutes=1))
        self.assertEqual(len(self.prompts), 1)
        self.assertIn("Deploy it", self.note())
        self.assertIsNone(store.get_meta(self.db, "last_error"))


class Cadence(PipelineCase):
    """The agent looks every minute; it reads Mail and calls the model only when there is a reason."""

    def test_quiet_minute_does_not_read_mail_but_time_still_passes(self):
        self.inbox = [invitation(1, start="2026-12-08 09:30")]
        self.run_at(NOW)
        self.assertEqual(self.items("status", "kind = 'invite'"), [("open",)])
        self.patch(mailbox, "fetch_messages", lambda *a, **k: self.fail("nothing changed in Mail"))
        self.run_at(NOW + dt.timedelta(minutes=1))
        self.assertEqual(self.out.getvalue(), "")                                # quiet run, log does not grow
        self.run_at(NOW + HOUR)                                                  # the meeting took place meanwhile
        self.assertEqual(self.items("status, closed_by", "kind = 'invite'"), [("done", "expired")])
        self.assertIn("- [x] Respond to invitation", self.note())
        self.assertEqual(len(self.prompts), 1)

    def test_mail_arriving_right_after_a_model_run_waits_and_is_not_lost(self):
        self.cfg["model_gap_minutes"] = 5
        self.inbox = [mail(1, subject="First")]
        self.tasks = {"First": "Do first", "Second": "Do second", "Flagged": "Do flagged"}
        self.run_at(NOW)
        self.inbox += [mail(2, conversation=2, subject="Second", minutes=1),
                       mail(3, conversation=3, subject="Flagged", minutes=-5000, flagged=True)]
        self.run_at(NOW + dt.timedelta(minutes=2))                               # model ran 2 minutes ago
        self.assertEqual(len(self.prompts), 1)
        self.assertIn("počká ještě 3 min", self.out.getvalue())
        self.run_at(NOW + dt.timedelta(minutes=3))
        self.assertEqual(len(self.prompts), 1)
        self.run_at(NOW + dt.timedelta(minutes=5))
        self.assertEqual(sorted(self.summarised()), ["Flagged", "Second"])
        self.assertEqual(self.items("text, origin", "kind = 'action'"),
                         [("Do first", None), ("Do second", None), ("Do flagged", "flag")])
        self.run_at(NOW + dt.timedelta(minutes=6))
        self.assertEqual(len(self.prompts), 2)

    def test_snoozed_task_comes_back_on_its_day_or_when_the_thread_moves(self):
        self.inbox = [mail(1, subject="Deploy"), mail(2, conversation=2, subject="Budget")]
        self.tasks = {"Deploy": "Deploy it", "Budget": "Approve budget"}
        self.run_at(NOW)
        deploy, budget = (self.items("id", f"text = '{t}'")[0][0] for t in ("Deploy it", "Approve budget"))
        ui.snooze(self.cfg, deploy, f"{NOW + DAY:%Y-%m-%dT%H:%M}")
        ui.snooze(self.cfg, budget, "thread")
        self.notified.clear()
        self.run_at(NOW + HOUR)
        self.assertEqual(self.items("snoozed_until IS NULL", "kind = 'action'"), [(0,), (0,)])
        self.run_at(NOW + DAY + dt.timedelta(minutes=1))                          # quiet run: snooze expired
        self.assertEqual(self.notified, [("Back from snooze · Alice", "Deploy it")])
        self.assertNotIn("⏳", self.note())
        self.inbox.append(mail(3, conversation=2, subject="Re: Budget", minutes=26 * 60))   # thread activity
        self.run_at(NOW + DAY + 3 * HOUR)
        self.assertEqual(self.items("snoozed_until IS NULL", "kind = 'action'"), [(1,), (1,)])
        self.assertIn(("Back from snooze · Alice", "Approve budget"), self.notified)       # I hear about that too

    def test_task_back_from_a_long_snooze_is_not_asked_about_at_once(self):
        self.cfg["stale_days"] = 14
        self.inbox = [mail(1, subject="Deploy")]
        self.tasks = {"Deploy": "Deploy it"}
        self.run_at(NOW)
        ui.snooze(self.cfg, self.items("id", "kind = 'action'")[0][0], f"{NOW + 20 * DAY:%Y-%m-%d}")
        self.notified.clear()
        self.run_at(NOW + 21 * DAY)
        self.assertEqual([title for title, _ in self.notified], ["Back from snooze · Alice"])
        self.run_at(NOW + 36 * DAY)                                               # only after another 14 days
        self.assertEqual([title for title, _ in self.notified][-1], "Still relevant?")

    def test_flags_keep_working_while_a_batch_waits_for_the_model(self):
        self.cfg["model_gap_minutes"] = 5
        flagged = mail(1, subject="Budget", flagged=True)
        self.inbox = [flagged]
        self.run_at(NOW)
        self.inbox.append(mail(2, conversation=2, subject="Second", minutes=1))   # waits for the model
        flagged["flagged"] = False
        self.run_at(NOW + dt.timedelta(minutes=1))
        self.assertEqual(self.items("status, closed_by", "origin = 'flag'"), [("done", "unflag")])
        flagged["flagged"] = True                                                 # flag back → task back
        self.run_at(NOW + dt.timedelta(minutes=2))
        self.assertEqual(self.items("status", "origin = 'flag'"), [("open",)])
        ui.set_status(self.cfg, self.items("id", "origin = 'flag'")[0][0], "done")   # ticked off stays ticked off
        self.run_at(NOW + dt.timedelta(minutes=3))
        self.assertEqual(self.items("status, closed_by", "origin = 'flag'"), [("done", "user")])

    def test_health_says_when_the_agent_has_not_checked_for_long(self):
        self.patch(llm, "models", lambda cfg, path: ["test"])
        self.patch(agent, "running", lambda: True)
        self.patch(agent, "installed", lambda: True)
        self.run_at(dt.datetime.now().astimezone() - dt.timedelta(minutes=5))
        self.assertEqual(services.health(self.cfg, self.db)["problems"], [])
        with self.db:
            store.set_meta(self.db, "last_run", (dt.datetime.now().astimezone() - dt.timedelta(hours=3)).isoformat())
        self.assertIn("No successful mail check since", services.health(self.cfg, self.db)["problems"][0])


if __name__ == "__main__":
    unittest.main()
