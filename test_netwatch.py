#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "dnspython>=2.6",
#     "rich>=14",
#     "zeroconf>=0.132",
#     "pytest>=8",
# ]
# ///
"""Tests for the speech path — the part of netwatch with an actual algorithm in it.

  ./test_netwatch.py                    # uv resolves deps on first run
  uv run test_netwatch.py -k segment    # arguments go straight to pytest

The word list is the bit that will keep changing, and a lexicon regression is silent:
a name simply stops splitting, and nobody notices until they hear it. These pin the
behaviour that matters, including the cases where NOT splitting is the right answer.
"""

import csv
import io
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

# netwatch has no .py extension, being an executable script, so a plain import will not
# find it. Loading it under any name but __main__ also keeps main() from running.
_loader = SourceFileLoader("netwatch", str(Path(__file__).with_name("netwatch")))
nw = module_from_spec(spec_from_loader("netwatch", _loader))
# Registered before it executes: @dataclass resolves its own module out of sys.modules.
sys.modules["netwatch"] = nw
_loader.exec_module(nw)


# ──────────────────────────────────────────────────────────────────── segment ──

@pytest.mark.parametrize("run, want", [
    ("livingroomappletv", ["living", "room", "apple", "tv"]),
    ("leftsidecamera", ["left", "side", "camera"]),
    # Fewest words wins, or bedroom becomes "bed room" — worse than leaving it alone.
    ("bedroom", ["bedroom"]),
    # Digit groups are words of their own, for the appletv2 and pi3 school of naming.
    ("appletv2", ["apple", "tv", "2"]),
    ("tiny01proxmoxhost", ["tiny", "01", "proxmox", "host"]),
])
def test_segment_splits(run, want):
    assert nw.segment(run) == want


@pytest.mark.parametrize("run", ["matthewslaptop", "xyzzy", "richworkmacbookpro"])
def test_unknown_run_does_not_split(run):
    """All-or-nothing: a partial split speaks half a name as words and half as noise."""
    assert nw.segment(run) is None


@pytest.mark.parametrize("name", ["nas", "zappi", "ekrano", "unifi", "espressif"])
def test_short_real_names_survive_intact(name):
    """The failure mode a general dictionary would cause: nas becoming "na" + "s"."""
    assert nw.segment(name) in (None, [name])


def test_run_longer_than_a_dns_label_is_refused():
    """The splitter is cubic on an all-digit run and runs on the event loop."""
    assert nw.segment("9" * (nw.MAX_RUN + 1)) is None
    assert nw.segment("9" * nw.MAX_RUN) is not None


# ────────────────────────────────────────────────────────────────── pronounce ──

@pytest.mark.parametrize("text, want", [
    ("livingroomappletv", "living room apple T V"),
    ("loftap", "loft A P"),
    ("pihole", "pie hole"),                     # and does not rhyme with tea
    ("lounge speaker", "lounge speaker"),       # already separated, left alone
])
def test_pronounce(text, want):
    assert nw.pronounce(text) == want


def test_every_initialism_is_also_a_lexicon_word():
    """A SAY_AS entry missing from LEXICON works alone and silently fails in a split."""
    assert set(nw.SAY_AS) <= nw.LEXICON


@pytest.mark.parametrize("word, want", [
    ("soundbar", "sound bar"),
    ("pihole", "pie hole"),
    ("homeassistant", "home assistant"),
    ("switchbot", "switch bot"),
])
def test_compounds_that_hid_their_own_words(word, want):
    """Fewest-words-wins keeps a listed compound whole, handing back the blob.

    These four were listed once and defeated the very split they were added for. Whether
    a compound belongs in LEXICON is a judgement about how the synthesiser says it —
    bathroom and desktop are fine whole — so this pins the known-bad four rather than
    pretending the rule can be decided mechanically.
    """
    assert word not in nw.LEXICON
    assert nw.pronounce(word) == want


# ───────────────────────────────────────────────────────────────────── spoken ──

@pytest.mark.parametrize("name, want", [
    ("livingroomappletv.fritz.box", "living room apple T V"),
    ("brotherprinter-scanner", "brother printer scanner"),
    ("MacStudio", "mac studio"),
    ("iPad", "ipad"),                           # used to be read as "i pad"
])
def test_spoken(name, want):
    assert nw.Host(ip="192.168.10.25", name=name).spoken(full=False) == want


def test_address_is_read_as_an_address():
    assert nw.Host(ip="192.168.10.25").spoken(full=False) == "host 10 dot 25"


def test_hostile_name_is_capped():
    """A PTR record can be a kilobyte of printable text; speech is synchronous."""
    host = nw.Host(ip="192.168.10.25", name="verylongname" * 50)
    assert len(host.spoken(full=False)) <= 64


# ────────────────────────────────────────────────────────────────── csv log ──

@pytest.mark.parametrize("name", ["=1+1", "+cmd", "-router", "@SUM(A:A)"])
def test_formula_names_are_defused(name):
    """Excel and Numbers evaluate a cell opening with = + - or @, quoted or not."""
    assert nw.spreadsheet_safe(name).startswith("'")


@pytest.mark.parametrize("name", ["nas", "living room", "rbs20-orbi-satellite-1"])
def test_ordinary_names_are_untouched(name):
    assert nw.spreadsheet_safe(name) == name


@pytest.mark.parametrize("name", [
    "nas",
    'quote"inside',
    "comma,inside",
    "=HYPERLINK(\"http://evil\",\"click\")",
])
def test_log_row_survives_a_round_trip(name):
    """A hostile name must not become extra columns, whatever it contains.

    This is the whole point of the fix: the old f-string wrote the name raw, so one
    comma silently shifted every column after it and the log stopped parsing.
    """
    host = nw.Host(ip="192.168.10.25", name=name)
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(nw.log_row("12:34:56", host, "down"))
    (row,) = csv.reader(io.StringIO(buf.getvalue()))
    assert len(row) == 4
    assert row[0] == "12:34:56" and row[1] == "192.168.10.25" and row[3] == "down"
    assert row[2].lstrip("'") == name


if __name__ == "__main__":
    # Self-contained: the shebang runs this file, and this hands it to pytest with any
    # arguments the caller passed, so `./test_netwatch.py -k segment` behaves as expected.
    sys.exit(pytest.main([__file__, *sys.argv[1:]]))
