"""Reading messages from disk: text, folders, invitations, attachments."""
import datetime as dt
import email
import email.policy
import sqlite3
import tempfile
import unittest
import zoneinfo
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from helpers import ICS, office, pdf, write_emlx
from mailroom import attachments, config, emlx, ics, mailbox
from mailroom.sources import apple_mail


class Parsing(unittest.TestCase):
    def test_body_drops_quotes_history_and_html(self):
        plain = email.message_from_string(
            "Subject: x\n\nThanks, will do.\n> old question?\n\nOn Mon, 7 Dec 2026 at 10:00 Bob wrote:\nold",
            policy=email.policy.default)
        self.assertEqual(emlx.body_text(plain, 500), "Thanks, will do.")
        html = email.message_from_string(
            "Subject: x\nContent-Type: text/html\n\n<style>p{}</style><p>Hello&nbsp;<b>world</b></p>",
            policy=email.policy.default)
        self.assertEqual(emlx.body_text(html, 500), "Hello world")
        self.assertTrue(emlx.body_text(plain, 5).endswith("[…]"))

    def body(self, raw: str) -> str:
        return emlx.body_text(email.message_from_bytes(raw.encode(), policy=email.policy.default), 2000)

    def test_only_real_quoted_history_is_cut(self):
        outlook = "\nFrom: Bob <bob@x>\nSent: Monday\nTo: Me\nSubject: RE: Plan\n\nOld request: send the file."
        self.assertEqual(self.body("Subject: RE: Plan\n\nSure, will do." + outlook), "Sure, will do.")
        prose = ("Subject: Reminder\n\nDne 3. prosince jsem Vám napsal ohledně faktury a čekám.\n"
                 "On Monday the auditor called and then wrote: please send it.\nOd: 21. 12.\nDo: 2. 1.\nProsím o potvrzení.")
        self.assertIn("Prosím o potvrzení.", self.body(prose))
        self.assertIn("čekám", self.body(prose))
        czech = "Subject: Re: x\n\nSouhlasím.\nDne 8. 12. 2026 v 10:00 Jan Novák <jan@x> napsal(a):\nstarý text"
        self.assertEqual(self.body(czech), "Souhlasím.")
        forward = "Subject: FW: Offer\n\nFYI" + outlook
        self.assertIn("Old request: send the file.", self.body(forward))

    def test_ordinary_lines_that_look_like_headers_are_kept(self):
        for body in ("Směna:\nFrom: 22:00\nTo: 23:30\nPotvrďte prosím.",
                     "Let:\nFrom: Prague\nTo: Geneva\nDate: 12 Dec\nPotvrďte prosím.",
                     "Od: oddělení nákupu\nKomu: IT\nPotvrďte prosím.",
                     "Dne 3. 12. 2026 nám dodavatel napsal, že potřebuje tyto podklady:\nPotvrďte prosím."):
            self.assertIn("Potvrďte prosím.", self.body("Subject: x\nContent-Type: text/plain; charset=utf-8\n\n" + body), body)

    def test_body_survives_odd_charsets_and_empty_plain_part(self):
        self.assertEqual(self.body("Subject: x\nContent-Type: text/plain; charset=x-unknown\n\nHello there"), "Hello there")
        both = ("Subject: x\nMIME-Version: 1.0\nContent-Type: multipart/alternative; boundary=b\n\n"
                "--b\nContent-Type: text/plain\n\n \n--b\nContent-Type: text/html\n\n<p>Real text</p>\n--b--\n")
        self.assertEqual(self.body(both), "Real text")

    def test_mailbox_urls_and_folder_kinds(self):
        self.assertEqual(apple_mail.split_mailbox_url("imap://UUID/%5BGmail%5D/Kos%CC%8C"), ("UUID", "[Gmail]/Koš"))
        self.assertEqual(apple_mail.folder_kind("INBOX"), "inbox")
        self.assertEqual(apple_mail.folder_kind("[Gmail]/Odeslaná pošta"), "skip")
        self.assertEqual(apple_mail.folder_kind("Projects/Alpha"), "other")
        self.assertTrue(apple_mail.wanted(["[Gmail]/Všechny zprávy", "INBOX"], {"folders": "inbox"}))
        self.assertFalse(apple_mail.wanted(["[Gmail]/Všechny zprávy", "[Gmail]/Koš"], {"folders": "all"}))

    def test_invitation_times(self):
        self.assertEqual(ics.parse_ics(ICS), {"method": "REQUEST", "start": "2026-12-10 09:30", "attendees": 2,
                                               "recurring": False, "uid": "040000008200E00074C5B7101A82E008@corp"})
        allday = ics.parse_ics("BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261224\nEND:VEVENT")
        self.assertEqual(allday["start"], "2026-12-24")
        utc = ics.parse_ics("METHOD:CANCEL\nBEGIN:VEVENT\nDTSTART:20261210T083000Z\nEND:VEVENT")
        local = dt.datetime(2026, 12, 10, 8, 30, tzinfo=dt.timezone.utc).astimezone()
        self.assertEqual((utc["method"], utc["start"]), ("CANCEL", f"{local:%Y-%m-%d %H:%M}"))
        self.assertIsNone(ics.parse_ics("BEGIN:VCALENDAR\nEND:VCALENDAR"))

    def test_invitation_from_another_time_zone_is_converted_to_local_time(self):
        ten = dt.datetime(2026, 12, 9, 10, 0)
        for tzid, zone in (("America/New_York", "America/New_York"), ('"Pacific Standard Time"', "America/Los_Angeles")):
            local = ten.replace(tzinfo=zoneinfo.ZoneInfo(zone)).astimezone()
            invite = ics.parse_ics(f"BEGIN:VEVENT\nDTSTART;TZID={tzid}:20261209T100000\nRRULE:FREQ=WEEKLY\nEND:VEVENT")
            self.assertEqual((invite["start"], invite["recurring"]), (f"{local:%Y-%m-%d %H:%M}", True), tzid)
        for tzid in ("Customized Time Zone", '"(UTC+01:00) Prague, Bratislava"'):     # unknown zone = local time
            unknown = ics.parse_ics(f"BEGIN:VEVENT\nDTSTART;TZID={tzid}:20261209T100000\nEND:VEVENT")
            self.assertEqual(unknown["start"], "2026-12-09 10:00", tzid)


class Hostile(unittest.TestCase):
    """A message that cannot be parsed must not crash the run – it would block all the mail after it too."""

    def parse(self, raw: str):
        return email.message_from_bytes(raw.encode(), policy=email.policy.default)

    def test_broken_headers_do_not_raise(self):
        for line in ("From: =?utf-8?q?Boss=0Ax?= <b@example.com>", "Message-ID: <[bad", "From: <", "To: a@[",
                     "Content-Disposition: attachment; filename*=utf\x00-8''a.txt",
                     "Content-Type: multipart/mixed"):
            msg = self.parse(f"{line}\nSubject: Hi\n\nBody text")
            content = apple_mail._content(msg, Path("/nonexistent.emlx"), config.DEFAULT_CONFIG, False)
            self.assertEqual(content["subject"], "Hi", line)
            self.assertNotIn("\n", content["from"], line)

    def test_invitation_with_impossible_date_is_ignored(self):
        for start in ("20261345T100000", "20261210T400000", "00000101T000000", "99991231T235959Z"):
            self.assertIsNone(ics.parse_ics(f"BEGIN:VEVENT\nDTSTART:{start}\nEND:VEVENT"), start)

    def test_office_file_that_unpacks_too_big_or_is_corrupted_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            bomb = Path(tmp) / "bomb.docx"
            bomb.write_bytes(office("word/document.xml", "<w:p>" + "A" * 2_000_000 + "</w:p>"))
            limit, attachments.MAX_UNZIPPED_BYTES = attachments.MAX_UNZIPPED_BYTES, 1_000_000
            self.addCleanup(setattr, attachments, "MAX_UNZIPPED_BYTES", limit)
            self.assertEqual(attachments.file_text(bomb), "")
            broken = Path(tmp) / "broken.xlsx"
            data = bytearray(office("xl/sharedStrings.xml", "<t>" + "cell " * 500 + "</t>"))
            data[60:90] = b"\x00" * 30
            broken.write_bytes(bytes(data))
            self.assertEqual(attachments.file_text(broken), "")


class Index(unittest.TestCase):
    """Queries into the Mail index over its reduced copy."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "MailData").mkdir()
        index = sqlite3.connect(root / "MailData" / "Envelope Index")
        index.executescript("""
            CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, date_received, read, flagged, conversation_id,
                                   mailbox, deleted DEFAULT 0);
            CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url, total_count);
            CREATE TABLE labels (message_id, mailbox_id);
            INSERT INTO mailboxes VALUES (1, 'ews://ACC/Inbox', 0), (2, 'ews://ACC/Deleted%20Items', 0),
                                         (3, 'ews://ACC/Sent%20Items', 0), (4, 'ews://OTHER/Inbox', 0);
            INSERT INTO messages VALUES (10, 1000, 1, 1, 1, 1, 0), (11, 2000, 1, 0, 1, 1, 0), (12, 500, 1, 1, 1, 2, 0),
                                        (13, 800, 1, 0, 1, 3, 0), (14, 300, 1, 0, 1, 4, 0), (15, 3000, 1, 1, 1, 1, 1);
        """)
        index.commit()
        index.close()
        for name, value in (("mail_version_dir", lambda cfg: root), ("account_names", lambda: {"ACC": "Work", "OTHER": "Home"})):
            patcher = mock.patch.object(apple_mail, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = {**config.DEFAULT_CONFIG, "account_filter": "work"}

    def when(self, seconds):
        return dt.datetime.fromtimestamp(seconds).astimezone()

    def test_late_mail_counts_only_in_folders_and_accounts_we_read(self):
        oldest = mailbox.oldest_indexed_after
        self.assertEqual(oldest(self.cfg, 9, self.when(0)), self.when(800))      # sent; not trash or another account
        self.assertEqual(oldest(self.cfg, 9, self.when(900)), self.when(1000))
        self.assertIsNone(oldest(self.cfg, 13, self.when(0)))                    # past that only other account, deleted

    def test_accounts_are_listed_and_a_switched_off_one_is_not_read(self):
        self.assertEqual(mailbox.accounts(self.cfg), ["Home", "Work"])
        cfg = {**self.cfg, "account_filter": "", "accounts_off": ["work"]}
        self.assertEqual(mailbox.oldest_indexed_after(cfg, 9, self.when(0)), self.when(300))   # only Home
        self.assertIsNone(mailbox.oldest_indexed_after({**cfg, "accounts_off": ["Work", "HOME"]}, 9, self.when(0)))

    def test_account_without_a_known_name_is_not_read_when_any_account_is_off(self):
        self.patch_names({"ACC": "Work"})             # OTHER cannot be named
        cfg = {**self.cfg, "account_filter": ""}
        self.assertEqual(mailbox.oldest_indexed_after(cfg, 13, self.when(0)), self.when(300))
        self.assertIsNone(mailbox.oldest_indexed_after({**cfg, "accounts_off": ["Gmail"]}, 13, self.when(0)))
        self.patch_names({"ACC": "Work", "OTHER": "Home"})   # switched off by short id, name readable again
        self.assertIsNone(mailbox.oldest_indexed_after({**cfg, "accounts_off": ["other"]}, 13, self.when(0)))

    def patch_names(self, names):
        patcher = mock.patch.object(apple_mail, "account_names", lambda: names)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_flag_state_is_reported_only_for_the_very_same_message(self):
        self.assertEqual(mailbox.flag_states(self.cfg, [10, 11, 15, 99]), {10: True, 11: False})
        self.assertEqual(mailbox.flag_states(self.cfg, {10: 1000, 11: 7777}), {10: True})   # 11 is now another message
        self.assertEqual(mailbox.signature(self.cfg), "15/2/22")
        self.assertEqual(mailbox.newest_rowid(self.cfg), 15)


class OnDisk(unittest.TestCase):
    """Messages and attachments on disk in the same layout Apple Mail uses."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name) / "Inbox.mbox" / "UUID"

    def test_invitation_inline_and_external(self):
        inline = EmailMessage()
        inline.set_content("Please join.")
        inline.add_alternative(ICS, subtype="calendar", params={"method": "REQUEST"})
        path = write_emlx(self.box, 30001, inline)
        self.assertEqual(emlx.invite_of(emlx.parse_emlx(path), path)["start"], "2026-12-10 09:30")

        partial = email.message_from_string(   # Mail stored the invitation body next to the message
            'Content-Type: multipart/mixed; boundary="b"\n\n--b\nContent-Type: text/plain\n\nHi\n'
            '--b\nContent-Type: text/calendar; method=CANCEL; charset=utf-8\n\n\n--b--\n',
            policy=email.policy.default)
        path = write_emlx(self.box, 30002, partial, partial=True)
        side = path.parent.parent / "Attachments" / "30002" / "3" / "meeting.ics"
        side.parent.mkdir(parents=True)
        side.write_text(ICS)
        self.assertEqual(emlx.invite_of(emlx.parse_emlx(path), path),
                         {"method": "CANCEL", "start": "2026-12-10 09:30", "attendees": 2, "recurring": False,
                          "uid": "040000008200E00074C5B7101A82E008@corp"})

        plain = EmailMessage()
        plain.set_content("No meeting here.")
        self.assertIsNone(emlx.invite_of(plain, write_emlx(self.box, 30003, plain)))

    def test_attachment_text(self):
        msg = EmailMessage()
        msg.set_content("See attached.")
        msg.add_attachment(office("word/document.xml", "<w:p><w:t>Contract &amp; terms</w:t></w:p><w:p><w:t>Page two</w:t></w:p>"),
                           maintype="application", subtype="octet-stream", filename="Smlouva.docx")
        msg.add_attachment(office("xl/sharedStrings.xml", "<sst><si><t>Item</t></si><si><t>Price</t></si></sst>"),
                           maintype="application", subtype="octet-stream", filename="prices.xlsx")
        msg.add_attachment(b"\x89PNG", maintype="image", subtype="png", filename="logo.png")
        msg.add_attachment("x" * 50, filename="notes.txt")
        msg.add_attachment("fourth readable file", filename="more.txt")
        got = attachments.attachment_texts(write_emlx(self.box, 30010, msg), 20)
        self.assertEqual(got, [("Smlouva.docx", "Contract & terms Pag […]"), ("prices.xlsx", "Item | Price"),
                               ("notes.txt", "x" * 20 + " […]")])   # image skipped, at most three files

    def test_external_attachment_and_pdf(self):
        partial = email.message_from_string(
            'Content-Type: multipart/mixed; boundary="b"\n\n--b\nContent-Type: text/plain\n\nHi\n'
            '--b\nContent-Type: application/pdf\nContent-Disposition: attachment; filename="offer.pdf"\n\n\n--b--\n',
            policy=email.policy.default)
        path = write_emlx(self.box, 30020, partial, partial=True)
        side = path.parent.parent / "Attachments" / "30020" / "2" / "offer.pdf"
        side.parent.mkdir(parents=True)
        side.write_bytes(pdf("Offer valid until Friday"))
        self.assertEqual(attachments.attachment_texts(path, 500), [("offer.pdf", "Offer valid until Friday")])
        missing = write_emlx(self.box, 30021, partial, partial=True)
        self.assertEqual(attachments.attachment_texts(missing, 500), [])  # file missing


if __name__ == "__main__":
    unittest.main()
