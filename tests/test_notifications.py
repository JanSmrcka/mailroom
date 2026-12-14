import unittest
from unittest import mock

from mailroom import notifications


class NotifierText(unittest.TestCase):
    def sent(self, title, text):
        calls = []
        with mock.patch.object(notifications.os.path, "exists", lambda path: path == notifications.TERMINAL_NOTIFIER[0]), \
                mock.patch.object(notifications.subprocess, "run", lambda cmd, **kw: calls.append(cmd)):
            notifications.notify({}, title, text)
        return calls[0]

    def value(self, cmd, option):
        return cmd[cmd.index(option) + 1]

    def test_title_and_message_go_quoted_so_no_text_turns_into_an_option(self):
        cmd = self.sent("-open https://example.com", "  -message hi")
        self.assertEqual(cmd[0], notifications.TERMINAL_NOTIFIER[0])
        self.assertEqual(self.value(cmd, "-title"), '"-open https://example.com"')
        self.assertEqual(self.value(cmd, "-message"), '"  -message hi"')
        self.assertNotIn("-open", cmd)  # no url: the title's "-open" is text, not an option

    def test_text_that_would_parse_as_a_property_list_stays_text(self):
        for text in ("[Alice, Bob] meeting", "(Alice, Bob)", "{a = b;}", "<b>bold</b>", '"quoted" rest', "back\\slash"):
            self.assertEqual(self.value(self.sent("Invitation", text), "-message"), notifications._quoted(text), text)
        self.assertEqual(notifications._quoted('say "hi" \\ bye'), '"say \\"hi\\" \\\\ bye"')

    def test_ordinary_text_keeps_its_brackets(self):
        cmd = self.sent("Invitation · Alice", "Lunch at noon [room 2]")
        self.assertEqual(self.value(cmd, "-title"), '"Invitation · Alice"')
        self.assertEqual(self.value(cmd, "-message"), '"Lunch at noon [room 2]"')


if __name__ == "__main__":
    unittest.main()
