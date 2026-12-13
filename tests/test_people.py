"""Names and greetings."""
import unittest

import helpers  # noqa: F401 – adds the repo root to the path
from mailroom import people


def P(*names):
    """People as (name, address); the address is derived from the name."""
    return [(n, people.fold(n).replace(",", "").replace(" ", ".") + "@x") for n in names]


class People(unittest.TestCase):
    def test_same_person_needs_the_whole_name(self):
        self.assertTrue(people.same_person("Ext Jan Sokol", "Sokol, Jan"))
        self.assertTrue(people.same_person("Jiří Veselý", "Jiri Vesely"))
        self.assertTrue(people.same_person("Jan Hus", "Hus Jan, Mgr."))
        for a, b in (("Ext Jan Sokol", "Jan Novak"), ("Petr Fiala", "Petr Wagner"), ("Tomáš Kovář", "Tomáš Marek"),
                     ("Martin Svoboda", "Martina Svobodová"), ("Honza", "Jan Novák")):
            self.assertFalse(people.same_person(a, b), (a, b))

    def test_nicknames_resolve_to_recipients(self):
        to, cc = P("Ext Jan Sokol", "Jiří Veselý"), P("Pavel Kolar", "Jan Novak")

        def r(who, tiers):
            found = people.resolve(who, tiers)
            return found and found[0]

        self.assertEqual(r("Honzo", [to, cc]), "Ext Jan Sokol")        # addressee beats the Jan in Cc
        self.assertEqual(r("Jirko", [to, cc]), "Jiří Veselý")
        self.assertEqual(r("Pavle", [to, cc]), "Pavel Kolar")           # only in Cc
        self.assertEqual(r("Jan Novak", [to, cc]), "Jan Novak")          # full name is exact
        self.assertEqual(r("Honza", [[], cc, P("Jan Maly")]), "Jan Novak")
        self.assertEqual(r("Vašek", [to, cc, P("Václav Beran")]), "Václav Beran")   # only a thread participant
        self.assertEqual(people.resolve("Honza", [to + P("Jan Novak"), cc]), ("Honza", ""))   # two Jans: undecidable
        self.assertIsNone(r("The vendor team", [to, cc]))

    def test_addressee_wins_whatever_the_shape_of_the_name(self):
        cases = [("Honzo", ["Novák, Jan"], ["Jan Sokol"], "Novák, Jan"),
                 ("Honza", ["Novák Jan"], ["Jan Sokol"], "Novák Jan"),
                 ("Honzo", ["Ing. Jan Novák"], ["Jan Sokol"], "Ing. Jan Novák"),
                 ("Honzo", ["External Jan Sokol"], ["Jan Novak"], "External Jan Sokol"),
                 ("Honzo", ["Honza Novák"], ["Jan Sokol"], "Honza Novák"),
                 ("Honzo", ["Jana Malá"], ["Jan Novák"], "Jan Novák"),
                 ("Honzo", ["Jan Novák", "Jana Malá"], [], "Jan Novák"),
                 ("Martine", ["Marek Dvořák"], ["Martin Svoboda"], "Martin Svoboda"),
                 ("Petře", ["Petra Malá"], ["Petr Král"], "Petr Král"),
                 ("Michale", ["Michaela Bílá"], ["Michal Černý"], "Michal Černý"),
                 ("Vasile", ["Vasil Petrov"], ["Václav Beran"], "Vasil Petrov"),
                 ("Mirku", ["Sykora, Miroslav"], [], "Sykora, Miroslav"),
                 ("Martino", ["Hahn, Martina"], ["Martin Svoboda"], "Hahn, Martina"),
                 ("Pepo", ["Pepa Novák"], [], "Pepa Novák"), ("Bob", ["Bob Brown"], [], "Bob Brown"),
                 ("Ondro", ["Ondřej Malý"], [], "Ondřej Malý"),
                 ("Petr Fiala", ["Petr Wagner"], ["Petr Fiala"], "Petr Fiala"),
                 ("Jan Novák", ["Jana Nováková"], ["Jan Novák"], "Jan Novák"),
                 ("Jan Sokol (ACME)", ["Ext Jan Sokol"], [], "Ext Jan Sokol")]
        for who, to, cc, expected in cases:
            found = people.resolve(who, [P(*to), P(*cc)])
            self.assertEqual(found and found[0], expected, who)

    def test_address_in_the_text_decides_and_nobody_is_guessed(self):
        to = [("", "jan.novak@example.com"), ("Petr Král", "petr@example.com")]
        self.assertEqual(people.resolve("jan.novak@example.com", [to]), ("", "jan.novak@example.com"))
        self.assertEqual(people.resolve("Petr <petr@example.com>", [to]), ("Petr Král", "petr@example.com"))
        self.assertEqual(people.resolve("Honza Novák <jan.novak@example.com>", [to]), ("", "jan.novak@example.com"))
        for who, name in (("Michal", "Michaela Nová"), ("Mark", "Marketing Team"), ("John", "Johnson Works"),
                          ("Chris", "Christine Lee"), ("Martin", "Martina Malá")):
            self.assertIsNone(people.resolve(who, [P(name)]), who)

    def test_person_without_a_display_name_is_known_by_the_address(self):
        self.assertEqual(people.resolve("Honzo", [[("", "jan.sokol@x")], P("Jan Novak")]), ("", "jan.sokol@x"))


if __name__ == "__main__":
    unittest.main()
