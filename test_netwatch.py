#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "dnspython>=2.6",
#     "rich>=14",
#     "zeroconf>=0.132",
# ]
# ///
"""Tests for the speech path — the part of netwatch with an actual algorithm in it.

  ./test_netwatch.py            # uv resolves deps on first run
  uv run test_netwatch.py -v

The word list is the bit that will keep changing, and a lexicon regression is silent:
a name simply stops splitting, and nobody notices until they hear it. These pin the
behaviour that matters, including the cases where NOT splitting is the right answer.
"""

import sys
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

# netwatch has no .py extension, being an executable script, so a plain import will not
# find it. Loading it under any name but __main__ also keeps main() from running.
_loader = SourceFileLoader("netwatch", str(Path(__file__).with_name("netwatch")))
nw = module_from_spec(spec_from_loader("netwatch", _loader))
# Registered before it executes: @dataclass resolves its own module out of sys.modules.
sys.modules["netwatch"] = nw
_loader.exec_module(nw)


class TestSegment(unittest.TestCase):
    def test_splits_a_run_of_known_words(self):
        self.assertEqual(nw.segment("livingroomappletv"), ["living", "room", "apple", "tv"])

    def test_fewest_words_wins(self):
        """Otherwise bedroom becomes "bed room", which is worse than leaving it alone."""
        self.assertEqual(nw.segment("bedroom"), ["bedroom"])

    def test_digits_are_their_own_word(self):
        self.assertEqual(nw.segment("appletv2"), ["apple", "tv", "2"])
        self.assertEqual(nw.segment("tiny01proxmoxhost"), ["tiny", "01", "proxmox", "host"])

    def test_unknown_run_does_not_split(self):
        """All-or-nothing: a partial split would speak half a name as words, half as noise."""
        self.assertIsNone(nw.segment("matthewslaptop"))
        self.assertIsNone(nw.segment("xyzzy"))

    def test_short_real_names_survive_intact(self):
        """The failure mode a general dictionary would cause: nas becoming "na" + "s"."""
        for name in ("nas", "zappi", "ekrano", "unifi", "espressif"):
            with self.subTest(name=name):
                self.assertIn(nw.segment(name), (None, [name]))

    def test_run_longer_than_a_dns_label_is_refused(self):
        """The splitter is cubic on an all-digit run and runs on the event loop."""
        self.assertIsNone(nw.segment("9" * (nw.MAX_RUN + 1)))
        self.assertIsNotNone(nw.segment("9" * nw.MAX_RUN))


class TestPronounce(unittest.TestCase):
    def test_spells_out_initialisms(self):
        self.assertEqual(nw.pronounce("livingroomappletv"), "living room apple T V")
        self.assertEqual(nw.pronounce("loftap"), "loft A P")

    def test_pi_does_not_rhyme_with_tea(self):
        self.assertEqual(nw.pronounce("pihole"), "pie hole")

    def test_leaves_already_separated_words_alone(self):
        self.assertEqual(nw.pronounce("lounge speaker"), "lounge speaker")

    def test_every_initialism_is_also_a_lexicon_word(self):
        """A SAY_AS entry missing from LEXICON works alone and silently fails in a split."""
        self.assertLessEqual(set(nw.SAY_AS), nw.LEXICON)

    def test_compounds_that_hid_their_own_words(self):
        """Fewest-words-wins keeps a listed compound whole, handing back the blob.

        These four were listed once and defeated the very split they were added for.
        Whether a compound belongs in LEXICON is a judgement about how the synthesiser
        says it — bathroom and desktop are fine whole — so this pins the known-bad four
        rather than pretending the rule can be decided mechanically.
        """
        for word, want in [("soundbar", "sound bar"), ("pihole", "pie hole"),
                           ("homeassistant", "home assistant"), ("switchbot", "switch bot")]:
            with self.subTest(word=word):
                self.assertNotIn(word, nw.LEXICON)
                self.assertEqual(nw.pronounce(word), want)


class TestSpoken(unittest.TestCase):
    def host(self, name):
        return nw.Host(ip="192.168.10.25", name=name)

    def test_speaks_the_first_label_split_into_words(self):
        self.assertEqual(self.host("livingroomappletv.fritz.box").spoken(full=False),
                         "living room apple T V")

    def test_separators_and_camel_case_still_split(self):
        self.assertEqual(self.host("brotherprinter-scanner").spoken(full=False),
                         "brother printer scanner")
        self.assertEqual(self.host("MacStudio").spoken(full=False), "mac studio")

    def test_one_leading_lowercase_letter_is_a_prefix_not_a_word(self):
        """iPad used to be read as "i pad"."""
        self.assertEqual(self.host("iPad").spoken(full=False), "ipad")

    def test_address_is_read_as_an_address(self):
        self.assertEqual(nw.Host(ip="192.168.10.25").spoken(full=False), "host 10 dot 25")

    def test_hostile_name_is_capped(self):
        """A PTR record can be a kilobyte of printable text; speech is synchronous."""
        self.assertLessEqual(len(self.host("verylongname" * 50).spoken(full=False)), 64)


if __name__ == "__main__":
    unittest.main()
