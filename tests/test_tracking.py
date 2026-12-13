"""What closes by itself: reply, flag, invitation, waiting."""
import datetime as dt
import unittest

from helpers import NOW, StoreCase, TODAY, action, invitation, mail
from mailroom import mailbox, notes, store, tracking, ui


class Tracking(StoreCase):
    def test_reply_marks_the_task_but_only_the_user_closes_it(self):
        self.save([mail(1, conversation=7), mail(2, conversation=8)],
                  action_items=[action(1, "Answer Alice"), action(2, "Other thread")])
        answer = mail(3, conversation=7, sent=True, minutes=30)
        self.assertEqual(tracking.mark_replied(self.db, [answer]), {TODAY})
        self.assertEqual(self.items("status, replied_at IS NOT NULL"), [("open", 1), ("open", 0)])
        notes.export_day(self.db, self.cfg, TODAY)
        self.assertIn("- [ ] Answer Alice — *Alice* · [mail](message://%3C1%40x%3E) · 💬 replied ^ms1", self.note())
        ui.set_status(self.cfg, 1, "open")                    # "not done yet": the mark is gone and does not come back
        later = mail(4, conversation=7, sent=True, minutes=90)
        self.assertEqual(tracking.mark_replied(self.db, [later]), set())
        self.assertEqual(self.items("status, replied_at, closed_by", "id = 1"), [("open", None, "user")])

    def test_invitation_closes_on_response_expiry_and_cancel(self):
        self.save([invitation(1), mail(2, conversation=2, subject="Review",
                                        invite={"method": "REQUEST", "start": "2026-12-09", "attendees": 2}),
                   invitation(3, start="2026-12-20 10:00", subject="Offsite")])
        accepted = mail(9, conversation=1, sent=True, minutes=20, subject="Accepted: Planning")
        self.assertEqual(tracking.close_invites(self.db, [accepted], NOW), {TODAY})
        self.assertEqual(self.items("text, status, closed_by", "kind = 'invite'"),
                         [("Planning", "done", "reply"), ("Review", "open", None), ("Offsite", "open", None)])
        tracking.close_invites(self.db, [], NOW + dt.timedelta(days=2))          # the meeting took place meanwhile
        self.assertEqual(self.items("status, closed_by", "text = 'Review'"), [("done", "expired")])
        cancel = {"method": "CANCEL", "start": None, "attendees": 0}
        self.save([mail(4, conversation=4, subject="Canceled: Offsite", invite=cancel, address="mallory@x")])
        self.assertEqual(self.items("status", "text = 'Offsite'"), [("open",)])   # someone else cancels → nothing
        self.save([mail(5, conversation=5, subject="Zrušeno: Offsite", invite=cancel, minutes=30)])
        self.assertEqual(self.items("status, closed_by", "text = 'Offsite' AND kind = 'invite'"),
                         [("done", "cancelled")])
        self.assertIn("- [x] Respond to invitation: Offsite", self.note())

    def test_response_closes_only_the_invitation_it_answers(self):
        self.save([invitation(1, subject="Sync"), invitation(2, subject="Sync", sender="Karel", address="karel@x")])
        to_alice = mail(9, conversation=99, sent=True, minutes=20, subject="Accepted: Sync",
                        people={"from": [], "to": [("Alice", "alice@x")], "cc": []})
        tracking.close_invites(self.db, [to_alice], NOW)
        self.assertEqual(self.items("message_id, status", "kind = 'invite'"), [(1, "done"), (2, "open")])
        ui.set_status(self.cfg, 1, "open")                    # a manually reopened invitation stays open
        tracking.close_invites(self.db, [to_alice], NOW + dt.timedelta(days=30))
        self.assertEqual(self.items("message_id, status", "kind = 'invite'"), [(1, "open"), (2, "done")])

    def test_cancellation_closes_the_older_invitation_not_the_new_one(self):
        cancel = {"method": "CANCEL", "start": None, "attendees": 0}
        self.save([invitation(1, minutes=0), mail(2, conversation=2, subject="Canceled: Planning", invite=cancel, minutes=10),
                   invitation(3, start="2026-12-11 14:00", minutes=20)])              # canceled and invited again
        self.assertEqual(self.items("message_id, due, status, closed_by", "kind = 'invite'"),
                         [(1, "2026-12-10 09:30", "done", "cancelled"), (3, "2026-12-11 14:00", "open", None)])
        ui.set_status(self.cfg, self.items("id", "message_id = 1 AND kind = 'invite'")[0][0], "open")
        self.save([mail(2, conversation=2, subject="Canceled: Planning", invite=cancel, minutes=10)])   # --hours
        self.assertEqual(self.items("status", "kind = 'invite'"), [("open",), ("open",)])

    def test_forged_cancellation_does_not_close_an_invitation_with_a_uid(self):
        self.save([invitation(1, subject="Board", uid="evt-1@corp")])
        forged = {"method": "CANCEL", "start": None, "attendees": 0, "uid": None}
        self.save([mail(2, conversation=1, subject="Canceled: Board", invite=forged, minutes=5)])   # From, thread match
        self.save([mail(3, conversation=1, subject="Canceled: Board", invite={**forged, "uid": "guess"}, minutes=6)])
        self.save([mail(4, conversation=1, subject="Canceled: Board", invite={**forged, "uid": "evt-1@corp"},
                        suspect=True, minutes=7)])
        self.assertEqual(self.items("status", "kind = 'invite'"), [("open",)])
        self.save([mail(5, conversation=9, subject="Canceled: Board", invite={**forged, "uid": "evt-1@corp"},
                        address="other@x", minutes=8)])
        self.assertEqual(self.items("status, closed_by", "kind = 'invite'"), [("done", "cancelled")])

    def test_cancellation_without_start_still_carries_its_uid(self):
        from mailroom.ics import ics_uid, parse_ics
        ics = "METHOD:CANCEL\nBEGIN:VEVENT\nUID:evt-9@corp\nSUMMARY:Board\nEND:VEVENT"
        self.assertIsNone(parse_ics(ics))
        self.assertEqual(ics_uid(ics), "evt-9@corp")

    def test_one_response_answers_one_of_two_invitations_with_the_same_title(self):
        self.save([invitation(1, subject="1:1", minutes=0), invitation(2, subject="1:1", start="2026-12-17 09:30", minutes=5)])
        accepted = mail(9, conversation=99, sent=True, minutes=10, subject="Accepted: 1:1",
                        people={"from": [], "to": [("Alice", "alice@x")], "cc": []})
        tracking.close_invites(self.db, [accepted], NOW)
        self.assertEqual(self.items("message_id, status", "kind = 'invite'"), [(1, "open"), (2, "done")])

    def test_invitation_to_a_running_series_has_no_date_and_does_not_expire(self):
        self.save([mail(1, subject="Weekly", invite={"method": "REQUEST", "start": "2026-01-05 09:00",
                                                     "attendees": 2, "recurring": True})])
        tracking.close_invites(self.db, [], NOW + dt.timedelta(days=30))
        self.assertEqual(self.items("text, due, status", "kind = 'invite'"), [("Weekly", None, "open")])

    def test_flagged_mail_becomes_a_task_and_unflagging_closes_it(self):
        flags = {1: True, 2: True, 3: True}
        self.patch(mailbox, "flag_states", lambda cfg, ids: {i: flags[i] for i in ids if i in flags})
        self.save([mail(1, flagged=True, subject="Budget"), mail(2, conversation=2, flagged=True),
                   mail(3, conversation=3, flagged=True, bulk=True, subject="Newsletter"), mail(4, conversation=4)],
                  action_items=[action(2, "Reply to Alice"), action(3, "Read it"), action(4, "Plain task")])
        self.assertEqual(self.items("text, origin", "kind = 'action'"),
                         [("Reply to Alice", "flag"), ("Plain task", None),
                          ("Follow up: Budget", "flag"), ("Follow up: Newsletter", "flag")])
        self.assertEqual(tracking.close_unflagged(self.db, self.cfg, NOW), set())
        with self.db:                                         # the last run saw them flagged
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('flagged', '[1, 2, 3]')")
        flags.update({2: False})
        del flags[3]                                          # index lacks message 3 now: close nothing
        self.assertEqual(tracking.close_unflagged(self.db, self.cfg, NOW), {TODAY})
        self.assertEqual(self.items("message_id, status, closed_by", "kind = 'action'"),
                         [(2, "done", "unflag"), (4, "open", None), (1, "open", None), (3, "open", None)])
        # first run with older flagged messages: one per thread, not those that have a task or get processed anyway
        old = [mail(10, conversation=50, flagged=True, minutes=-9), mail(11, conversation=50, flagged=True, minutes=-5),
               mail(12, conversation=1, flagged=True), mail(4, conversation=4, flagged=True),
               mail(13, conversation=60, flagged=True), mail(14, conversation=70, flagged=True)]
        self.assertEqual([m["id"] for m in tracking.pick_flagged(self.db, old, skip={14})], [13, 11])
        self.save([mail(2, conversation=2, flagged=True)])    # summarized again: it already has a task, no new one
        self.assertEqual(len(self.items("id", "kind = 'action' AND message_id = 2")), 1)

    def test_task_i_put_back_after_removing_the_flag_stays_and_snooze_does_not_hide_flags(self):
        self.patch(mailbox, "flag_states", lambda cfg, ids: {i: False for i in ids})
        first, other = mail(1, flagged=True, subject="Lease"), mail(2, flagged=True, subject="Lease", minutes=5)
        self.save([first])
        with self.db:
            tracking.remember_flagged(self.db, self.cfg, [first])
        self.assertEqual(tracking.close_unflagged(self.db, self.cfg, NOW), {TODAY})      # flag removed
        with self.db:
            tracking.remember_flagged(self.db, self.cfg, [])
        ui.set_status(self.cfg, 1, "open")                    # I reopened it: the next run does not close it
        self.assertEqual(tracking.close_unflagged(self.db, self.cfg, NOW), set())
        ui.snooze(self.cfg, 1, "2027-01-15")
        tracking.reopen_flagged(self.db, [other], NOW)        # a new flag in the thread wakes the snoozed task
        self.assertEqual([r["text"] for r in tracking.wake(self.db, NOW)], ["Follow up: Lease"])
        with self.db:                                         # a closed task does not carry the snooze on
            self.db.execute("UPDATE items SET snoozed_until = 'thread'")
            store.close_item(self.db, 1, "unflag", NOW)
        self.assertEqual(self.items("status, snoozed_until"), [("done", None)])

    def test_flag_that_comes_back_reopens_the_task_and_new_flags_get_tasks(self):
        self.patch(mailbox, "flag_states", lambda cfg, ids: {})
        first, second = mail(1, flagged=True, subject="Lease"), mail(2, flagged=True, subject="Lease", minutes=-30)
        self.save([first])
        with self.db:
            tracking.remember_flagged(self.db, self.cfg, [first])
            self.db.execute("UPDATE items SET status = 'done', closed_by = 'unflag'")
            tracking.remember_flagged(self.db, self.cfg, [])              # flag removed
        self.assertEqual(tracking.reopen_flagged(self.db, [first], NOW), {TODAY})
        self.assertEqual(self.items("status, closed_by", "kind = 'action'"), [("open", None)])
        # the thread already had a flag task and it is done: a newly flagged message gets a new one
        with self.db:
            self.db.execute("UPDATE items SET status = 'done', closed_by = 'user'")
            tracking.remember_flagged(self.db, self.cfg, [first])
        self.assertEqual([m["id"] for m in tracking.pick_flagged(self.db, [first, second], skip=set())], [2])


if __name__ == "__main__":
    unittest.main()
