"""The every-minute run does only the work that is due."""
import datetime as dt
import os

from helpers import NOW, PipelineCase, mail
from mailroom import meetings, store


class LessWork(PipelineCase):
    def test_calendar_is_read_again_only_when_it_changed_or_after_a_while(self):
        reads = []
        meeting = {"key": "1:1", "title": "Sync", "start": NOW + dt.timedelta(hours=2),
                   "attendees": [{"name": "Bob", "email": "bob@x"}]}
        self.patch(meetings, "upcoming_meetings", lambda now, hours=24: reads.append(now) or [meeting])
        meetings.CALENDAR_DB.write_text("calendar")
        for minutes in (0, 1, 2):
            found, fresh = meetings.current(self.db, NOW + dt.timedelta(minutes=minutes), 48)
            self.assertEqual([m["key"] for m in found], ["1:1"])
            if fresh:
                meetings.prep_meetings(self.db, self.cfg, NOW + dt.timedelta(minutes=minutes), found)
        self.assertEqual(len(reads), 1)                                 # unchanged: the stored meetings serve
        self.assertEqual(found[0]["start"], meeting["start"])
        stamp = meetings.CALENDAR_DB.stat().st_mtime + 5
        os.utime(meetings.CALENDAR_DB, (stamp, stamp))                  # Calendar wrote something
        meetings.current(self.db, NOW + dt.timedelta(minutes=3), 48)
        meetings.current(self.db, NOW + dt.timedelta(minutes=20), 48)   # and later the regular re-read
        self.assertEqual(len(reads), 3)

    def test_without_a_calendar_file_it_is_asked_every_time(self):
        reads = []
        self.patch(meetings, "upcoming_meetings", lambda now, hours=24: reads.append(now) or None)
        self.assertEqual(meetings.current(self.db, NOW, 48), (None, True))
        meetings.current(self.db, NOW, 48)
        self.assertEqual(len(reads), 2)

    def test_old_bodies_are_pruned_once_a_day(self):
        calls = []
        self.patch(store, "prune", lambda db, cfg, now: calls.append(now))
        self.inbox = [mail(1)]
        for minutes in (0, 1, 2):
            self.run_at(NOW + dt.timedelta(minutes=minutes))
        self.run_at(NOW + dt.timedelta(days=1))
        self.assertEqual(len(calls), 2)
