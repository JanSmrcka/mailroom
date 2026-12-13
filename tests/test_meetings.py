"""Meetings from Calendar."""
import datetime as dt
import sqlite3
import unittest

from helpers import NOW, StoreCase, action, mail
from mailroom import meetings


class Meetings(StoreCase):
    def test_meeting_prep(self):
        self.save([mail(1, sender="Ext Jan Sokol", address="jan@x"), mail(2, conversation=2, sender="Eva", address="eva@x"),
                   mail(3, conversation=3, sent=True, to="Jiří Veselý <jiri@x>")],
                  action_items=[action(1, "Answer Jan"), action(2, "Answer Eva")],
                  waiting_for=[{"email": 3, "who": "Jiří Veselý", "what": "Approve"}])
        people = [{"name": "Jan Sokol", "email": "other@x"}, {"name": "", "email": "eva@x"},
                  {"name": "Jiri Vesely", "email": ""}]
        self.assertEqual(meetings.related_items(self.db, people), {"actions": [1, 2], "waiting": [1]})
        self.assertEqual(meetings.related_items(self.db, [{"name": "Petr Novak", "email": "petr@x"}]),
                         {"actions": [], "waiting": []})
        soon = {"key": "1:1", "title": "Sync", "start": NOW + dt.timedelta(minutes=30), "attendees": people}
        later = {"key": "2:2", "title": "Later", "start": NOW + dt.timedelta(hours=5), "attendees": people}
        alone = {"key": "3:3", "title": "Nobody", "start": NOW + dt.timedelta(minutes=10),
                 "attendees": [{"name": "Petr Novak", "email": "petr@x"}]}
        for _ in range(2):   # second run no longer notifies
            meetings.prep_meetings(self.db, self.cfg, NOW, [soon, later, alone])
        self.assertEqual(self.notified, [("In 30 min · Sync", "2 open with attendees · waiting on 1")])
        meetings.prep_meetings(self.db, self.cfg, NOW, [later])
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM meetings")], ["2:2"])

    def test_calendar_reader(self):
        calendar = self.root / "Calendar.sqlitedb"
        cal = sqlite3.connect(calendar)
        cal.executescript("""
            CREATE TABLE CalendarItem (ROWID INTEGER PRIMARY KEY, summary, all_day, has_attendees, status,
                                       self_attendee_id);
            CREATE TABLE OccurrenceCache (event_id, occurrence_date);
            CREATE TABLE Participant (ROWID INTEGER PRIMARY KEY, owner_id, identity_id, email, is_self);
            CREATE TABLE Identity (ROWID INTEGER PRIMARY KEY, display_name, address);
            INSERT INTO CalendarItem VALUES (1, 'Sync', 0, 1, 1, 5), (2, 'Holiday', 1, 1, 1, NULL),
                (3, 'Focus', 0, 0, 0, NULL), (4, 'All hands', 0, 1, 1, NULL), (5, 'Called off', 0, 1, 3, NULL);
            INSERT INTO Identity VALUES (1, 'Jan Sokol', 'mailto:JAN@x'), (2, 'Me', 'mailto:me@x');
            INSERT INTO Participant VALUES (1, 1, 1, NULL, 0), (2, 1, 2, 'me@x', 1), (3, 1, NULL, 'eva@x', 0),
                (4, 1, 1, NULL, 0), (5, 1, NULL, 'me@work', 0), (6, 5, NULL, 'eva@x', 0);
        """)
        base = NOW.timestamp() - meetings.APPLE_EPOCH
        cal.executemany("INSERT INTO OccurrenceCache VALUES (?, ?)",
                        [(1, base + 3600), (1, base + 3600), (2, base + 3600), (3, base + 3600), (4, base + 7200),
                         (1, base + 90000), (1, base - 60), (5, base + 3600)])
        cal.executemany("INSERT INTO Participant VALUES (NULL, 4, NULL, ?, 0)", [(f"p{n}@x",) for n in range(40)])
        cal.commit()
        cal.close()
        self.patch(meetings, "CALENDAR_DB", calendar)
        found = meetings.upcoming_meetings(NOW)
        self.assertEqual(len(found), 1)      # no all-day, canceled, bulk or attendee-less ones; 24 h ahead
        self.assertEqual((found[0]["title"], found[0]["start"]), ("Sync", NOW + dt.timedelta(hours=1)))
        self.assertEqual(found[0]["attendees"], [{"name": "Jan Sokol", "email": "jan@x"},
                                                 {"name": "", "email": "eva@x"}])
        self.patch(meetings, "CALENDAR_DB", self.root / "missing.sqlitedb")
        self.assertIsNone(meetings.upcoming_meetings(NOW))

    def test_prep_announces_once_there_is_something_and_ignores_the_reader(self):
        me = {"name": "", "email": "me@x"}
        soon = {"key": "1:1", "title": "Sync", "start": NOW + dt.timedelta(minutes=30),
                "attendees": [me, {"name": "", "email": "alice@x"}]}
        self.save([mail(1, sent=True, to="Dave <dave@x>")], waiting_for=[{"email": 1, "who": "Dave", "what": "x"}])
        meetings.prep_meetings(self.db, self.cfg, NOW, [soon])      # my sent mail is not an "attendee"
        self.assertEqual(self.notified, [])
        self.save([mail(2, conversation=2)], action_items=[action(1, "Answer Alice")])
        meetings.prep_meetings(self.db, self.cfg, NOW, None)        # calendar cannot be read: nothing is deleted
        meetings.prep_meetings(self.db, self.cfg, NOW + dt.timedelta(minutes=5), [soon])
        meetings.prep_meetings(self.db, self.cfg, NOW + dt.timedelta(minutes=6), [soon])
        self.assertEqual(self.notified, [("In 25 min · Sync", "1 open with attendees")])


if __name__ == "__main__":
    unittest.main()
