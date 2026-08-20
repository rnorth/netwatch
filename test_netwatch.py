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
"""Tests for netwatch's pure logic — the parts with an actual algorithm in them.

  ./test_netwatch.py                    # uv resolves deps on first run
  uv run test_netwatch.py -k segment    # arguments go straight to pytest

Two themes run through these. The first is silence: a lexicon regression, a misparsed
fping line or a dropped name cache entry produces no error, just a wrong announcement
into your ear with no display to check it against. The second is that names arrive off
the network — a PTR record is bytes some other machine chose — and they reach a
terminal, a speech synthesiser, a CSV and ~/.netwatch.json.

Nothing here touches the network, a real fping, or a terminal. The parts that need
those (sweep, reverse_names, zeroconf_names, probe_one, the asyncio orchestration in
run, cbreak_keys, and Rich's rendering internals) are deliberately not tested.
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


# ─────────────────────────────────────────────────────────────────────── safe ──

@pytest.mark.parametrize("raw, want", [
    # The ESC is the whole attack: without it the rest is inert literal text, so
    # stripping the one byte defuses the sequence without mangling ordinary names.
    ("\x1b[31mred", "[31mred"),
    # A newline is an extra row the display's height cap never counted, which scrolls
    # the frame the cap exists to keep still.
    ("na\nme", "name"),
    ("ok\x7fdel", "okdel"),                     # DEL
    ("a\x9fb", "ab"),                           # C1 range, arrives via UTF-8 PTR records
    ("  spaced  ", "spaced"),
])
def test_safe_strips_control_characters(raw, want):
    assert nw.safe(raw) == want


@pytest.mark.parametrize("raw", [None, "", "   ", "\x00\x01", "\x1b\x1b"])
def test_safe_collapses_nothing_left_to_none(raw):
    """A name that was only control characters must read as "no name", not as "".

    An empty string is falsy everywhere it lands, but `Host.label` is `name or ip`, and
    a name of "" would otherwise make `short` return "" and the display show a blank cell
    where the address should be.
    """
    assert nw.safe(raw) is None


def test_safe_leaves_ordinary_punctuation_alone():
    """Hyphens, dots and unicode are legitimate in names and must survive."""
    assert nw.safe("rbs20-orbi-satellite-1.fritz.box") == "rbs20-orbi-satellite-1.fritz.box"
    assert nw.safe("café-printer") == "café-printer"


# ──────────────────────────────────────────────────────────────── fuzzy_score ──

def test_substring_beats_scattered_match():
    """A pattern that appears whole must outrank one merely spelled out in order.

    Typing "nas" should find the NAS, not the first host whose name happens to contain
    an n, an a and an s. Scattered matches start at 1000 so they can never win.
    """
    assert nw.fuzzy_score("nas", "my-nas-box") < 1000
    assert nw.fuzzy_score("nas", "nightstand-sensor") >= 1000


@pytest.mark.parametrize("pattern, text, want", [
    ("nas", "nas", 0),                          # at the front
    ("nas", "my-nas", 3),                       # later start = looser
    ("NAS", "my-nas", 3),                       # matching is case-insensitive
    ("nas", "MY-NAS", 3),
    ("", "anything", 0),                        # empty pattern matches everything
])
def test_fuzzy_score_substring(pattern, text, want):
    assert nw.fuzzy_score(pattern, text) == want


def test_tighter_scatter_beats_looser_one():
    """Among scattered matches the span between first and last character decides."""
    assert nw.fuzzy_score("ab", "axb") < nw.fuzzy_score("ab", "axxxxxxxb")


@pytest.mark.parametrize("pattern, text", [
    ("xyz", "nas"),
    ("nas", "na"),                              # runs out of text
    ("san", "nas"),                             # right letters, wrong order
])
def test_no_match_is_none(pattern, text):
    """None, not a large score: `select` filters on it, and 0 would mean a perfect hit."""
    assert nw.fuzzy_score(pattern, text) is None


# ───────────────────────────────────────────────────────────────────── select ──

def hosts(*pairs):
    return [nw.Host(ip=ip, name=name) for ip, name in pairs]


def test_no_patterns_selects_everything():
    """A bare `netwatch` with no filters watches the whole sweep."""
    hs = hosts(("192.168.1.1", "router"), ("192.168.1.2", "nas"))
    assert nw.select(hs, []) == hs


def test_select_matches_address_as_well_as_name():
    """".20" is how you pick a host you only know by the label on the patch panel."""
    hs = hosts(("192.168.1.20", "nas"), ("192.168.1.21", "printer"))
    assert [h.ip for h in nw.select(hs, [".20"])] == ["192.168.1.20"]


def test_select_matches_an_unnamed_host_by_address():
    """`h.name or ""` — a nameless host must not crash the scorer or become unmatchable."""
    hs = [nw.Host(ip="192.168.1.87")]
    assert nw.select(hs, ["87"]) == hs


def test_two_patterns_hitting_one_host_yield_it_once():
    """Patterns union, so overlapping ones must not probe the same host twice."""
    hs = hosts(("192.168.1.20", "loft-ap"), ("192.168.1.21", "nas"))
    assert [h.ip for h in nw.select(hs, ["loft", "ap", "20"])] == ["192.168.1.20"]


def test_unmatched_pattern_does_not_discard_the_others(capsys):
    """One typo in a list of filters must not silently reduce what you are watching."""
    hs = hosts(("192.168.1.20", "nas"), ("192.168.1.21", "printer"))
    assert [h.ip for h in nw.select(hs, ["nas", "zzzz"])] == ["192.168.1.20"]
    assert "zzzz" in capsys.readouterr().err


def test_nothing_matching_selects_nothing():
    """main() turns this into "nothing selected" and exits, rather than watching all."""
    assert nw.select(hosts(("192.168.1.20", "nas")), ["zzzz"]) == []


# ─────────────────────────────────────────────────────────────── cached_names ──

def test_legacy_bare_string_entries_are_still_read():
    """Configs written before the MAC guard stored {ip: name}; they must not be dropped."""
    names, kept = nw.cached_names({"names": {"192.168.1.5": "nas"}}, {})
    assert names == {"192.168.1.5": "nas"}
    assert kept == {"192.168.1.5": "nas"}       # written back in the form it came in


def test_entry_survives_when_the_mac_still_matches():
    cfg = {"names": {"192.168.1.5": ["nas", "aa:bb:cc:dd:ee:ff"]}}
    names, _ = nw.cached_names(cfg, {"192.168.1.5": "aa:bb:cc:dd:ee:ff"})
    assert names == {"192.168.1.5": "nas"}


def test_entry_is_dropped_when_the_mac_moved():
    """DHCP gave that address to something else, and this tool says names out loud.

    Keeping the old name would announce "the NAS is down" about a phone. Silent and
    actively misleading, which is why the cache is dropped rather than merely refreshed.
    """
    cfg = {"names": {"192.168.1.5": ["nas", "aa:bb:cc:dd:ee:ff"]}}
    names, kept = nw.cached_names(cfg, {"192.168.1.5": "11:22:33:44:55:66"})
    assert names == {} and kept == {}


def test_entry_survives_when_the_arp_table_has_no_opinion():
    """An address absent from ARP is unknown, not changed — the cache is all we have."""
    cfg = {"names": {"192.168.1.5": ["nas", "aa:bb:cc:dd:ee:ff"]}}
    names, _ = nw.cached_names(cfg, {})
    assert names == {"192.168.1.5": "nas"}


def test_cached_miss_is_remembered_as_a_miss():
    """discover() caches [null, mac] so a PTR-less device isn't re-resolved every start.

    The name comes back as None rather than the entry being skipped, or the fixed 3s
    zeroconf browse would run forever on a device that simply has no name.
    """
    cfg = {"names": {"192.168.1.5": [None, "aa:bb:cc:dd:ee:ff"]}}
    names, kept = nw.cached_names(cfg, {"192.168.1.5": "aa:bb:cc:dd:ee:ff"})
    assert names == {"192.168.1.5": None}
    assert kept == {"192.168.1.5": [None, "aa:bb:cc:dd:ee:ff"]}


def test_absent_names_key_is_not_an_error():
    """A fresh config, or one holding only aliases."""
    assert nw.cached_names({}, {}) == ({}, {})


# ───────────────────────────────────────────────────────────────────── config ──

@pytest.fixture(autouse=True)
def _restore_config_path():
    """The config tests repoint the module-level CONFIG at a tmp_path; put it back."""
    saved = nw.CONFIG
    yield
    nw.CONFIG = saved


@pytest.mark.parametrize("content", ["[]", '"hello"', "123", "null", "true"])
def test_config_that_is_valid_json_but_not_an_object_reads_as_empty(tmp_path, content):
    """Every caller does cfg.get(...), so a non-object must not reach them.

    load_config's whole job is to turn a broken config into an empty one. A truncated
    file already lands there via the JSONDecodeError, but a file holding a valid JSON
    array or string parses fine and then explodes with AttributeError at the first
    cfg.get() in discover() — netwatch refusing to start until you delete the file.
    """
    cfg_file = tmp_path / "netwatch.json"
    cfg_file.write_text(content)
    nw.CONFIG = cfg_file
    assert nw.load_config() == {}


@pytest.mark.parametrize("content", ["{ broken", "", "\x00"])
def test_unparseable_config_reads_as_empty(tmp_path, content):
    cfg_file = tmp_path / "netwatch.json"
    cfg_file.write_text(content)
    nw.CONFIG = cfg_file
    assert nw.load_config() == {}


def test_missing_config_reads_as_empty(tmp_path):
    """First run: no file, no complaint."""
    nw.CONFIG = tmp_path / "does-not-exist.json"
    assert nw.load_config() == {}


def test_config_round_trips(tmp_path):
    cfg_file = tmp_path / "netwatch.json"
    nw.CONFIG = cfg_file
    cfg = {"aliases": {"192.168.1.42": "Loft AP"},
           "names": {"192.168.1.5": ["nas", "aa:bb:cc:dd:ee:ff"]}}
    nw.save_config(cfg)
    assert nw.load_config() == cfg


def test_unwritable_config_does_not_crash(tmp_path):
    """A read-only home directory must not take the whole run down at discovery."""
    nw.CONFIG = tmp_path / "no-such-dir" / "netwatch.json"
    nw.save_config({"names": {}})               # must not raise


# ────────────────────────────────────────────────────────────────────── human ──

@pytest.mark.parametrize("seconds, want", [
    (0, "0s"),
    (59, "59s"),
    (60, "1m00s"),                              # zero-padded, so the column doesn't jitter
    (61, "1m01s"),
    (599, "9m59s"),
    (3599, "59m59s"),
    (3600, "1h00m"),
    (3661, "1h01m"),
    (86399, "23h59m"),
    (90061, "25h01m"),                          # an overnight run does not wrap at a day
])
def test_human(seconds, want):
    assert nw.human(seconds) == want


def test_human_truncates_rather_than_rounds():
    """59.9s must not read as 60s, which would render as "60s" and never as "1m00s"."""
    assert nw.human(59.9) == "59s"


# ───────────────────────────────────────────────────── name_text / event_text ──

def test_short_mode_dims_the_domain_rather_than_dropping_it():
    """The domain carries no information but you still want to see it is there."""
    t = nw.name_text(nw.Host(ip="192.168.1.5", name="nas.fritz.box"), full=False)
    assert t.plain == "nas.fritz.box"
    assert [(s.start, s.end, s.style) for s in t.spans] == [(3, 13, "dim")]


def test_full_mode_leaves_the_name_unstyled():
    t = nw.name_text(nw.Host(ip="192.168.1.5", name="nas.fritz.box"), full=True)
    assert t.plain == "nas.fritz.box" and t.spans == []


@pytest.mark.parametrize("name", ["[red]evil[/red]", "[bold]nas", "nas[/]"])
def test_square_brackets_in_a_name_are_not_read_as_rich_markup(name):
    """A name off the network could otherwise restyle or corrupt the whole frame.

    Text() rather than Text.from_markup() is the guard; this pins it, because the two
    look identical at a glance and only one of them is safe here.
    """
    assert nw.name_text(nw.Host(ip="192.168.1.5", name=name), full=True).plain == name
    assert nw.name_text(nw.Host(ip="192.168.1.5", name=name), full=False).plain == name


def test_unnamed_host_renders_as_its_address():
    """label falls back to ip, and the ip must not get the dim-domain treatment."""
    t = nw.name_text(nw.Host(ip="192.168.1.5"), full=False)
    assert t.plain == "192.168.1.5" and t.spans == []


@pytest.mark.parametrize("up, marker, word", [(True, "▲", "up"), (False, "▼", "down")])
def test_event_text_states(up, marker, word):
    e = nw.Event("12:34:56", nw.Host(ip="192.168.1.5", name="nas.fritz.box"), up=up)
    assert nw.event_text(e, full_names=False).plain == f"  {marker} 12:34:56  nas.fritz.box {word}"


def test_skipped_round_says_so_instead_of_naming_a_host():
    """A wedged fping is not an outage, and the log must not imply one."""
    assert "stalled" in nw.event_text(nw.Event("12:34:56"), full_names=False).plain


# ───────────────────────────────────────────────────────────────────── phrase ──

def make(ip, name):
    return nw.Host(ip=ip, name=name)


NAS, PRT, RTR, SWI, CAM = (make("192.168.1.1", "nas"), make("192.168.1.2", "printer"),
                           make("192.168.1.3", "router"), make("192.168.1.4", "switch"),
                           make("192.168.1.5", "camera"))


@pytest.mark.parametrize("changes, want", [
    ([(NAS, False)], "nas is down"),
    ([(NAS, True)], "nas is back"),
    ([(NAS, False), (PRT, False)], "nas and printer are down"),
    ([(NAS, False), (PRT, False), (RTR, False)], "nas, printer and router are down"),
    # Four is the last size worth naming in full; five would be a mouthful to listen to.
    ([(NAS, False), (PRT, False), (RTR, False), (SWI, False)],
     "nas, printer, router and switch are down"),
    ([(NAS, False), (PRT, False), (RTR, False), (SWI, False), (CAM, False)],
     "5 hosts are down: nas, printer, router and 2 others"),
])
def test_phrase_clause_shapes(changes, want):
    assert nw.phrase(changes, full_names=False) == want


def test_down_is_announced_before_back():
    """The bad news first — it is the half you are stood at the panel waiting for."""
    said = nw.phrase([(PRT, True), (NAS, False)], full_names=False)
    assert said == "nas is down. printer is back"


def test_a_host_that_flapped_is_announced_once_in_its_final_state():
    """Both edges land in one coalesce window; saying both would contradict itself."""
    assert nw.phrase([(NAS, False), (NAS, True)], full_names=False) == "nas is back"


def test_two_hosts_sharing_a_spoken_name_are_both_announced():
    """nas.fritz.box and nas.local are often one box on two interfaces — but not always.

    Coalescing is keyed by address for exactly this: keying by the spoken name would
    silently merge them and drop one of the two announcements.
    """
    a = make("192.168.1.1", "nas.fritz.box")
    b = make("192.168.1.2", "nas.local")
    assert nw.phrase([(a, False), (b, False)], full_names=False) == "nas and nas are down"


def test_phrase_speaks_names_not_raw_labels():
    """The whole point: the utterance goes through `spoken`, lexicon splitting and all."""
    h = make("192.168.1.9", "livingroomappletv.fritz.box")
    assert nw.phrase([(h, False)], full_names=False) == "living room apple T V is down"


def test_no_changes_is_silence():
    """An empty batch must produce nothing to say, not an empty utterance to queue."""
    assert nw.phrase([], full_names=False) == ""


def test_hostile_name_stays_short_enough_to_listen_to():
    """`spoken` caps at 64 characters *before* pronounce, which then expands some of them.

    "esp" becoming "E S P" grows the string by half, so the cap is a bound on speech
    length rather than an exact ceiling. What matters is that a kilobyte PTR record
    cannot turn into minutes of talking while the queue backs up behind it — a couple of
    seconds is fine. This pins the bound; tighten the number if `pronounce` ever grows
    an expansion bigger than SAY_AS.
    """
    h = make("192.168.1.9", "esp-" * 300)
    assert len(nw.phrase([(h, False)], full_names=False)) < 128


# ────────────────────────────────────────────────────────────── fping parsing ──

FPING_REPORT = """\
192.168.1.1 : xmt/rcv/%loss = 1/1/0%, min/avg/max = 0.451/0.451/0.451
192.168.1.2 : xmt/rcv/%loss = 1/0/100%
192.168.1.3 : xmt/rcv/%loss = 1/1/0%, min/avg/max = 12.3/45.6/78.9
"""


def test_fping_report_is_parsed_into_rtts():
    got = nw.parse_fping_report(FPING_REPORT, ["192.168.1.1", "192.168.1.2", "192.168.1.3"])
    assert got == {"192.168.1.1": 0.451, "192.168.1.2": None, "192.168.1.3": 45.6}


def test_avg_is_taken_not_min_or_max():
    """min/avg/max — reading the wrong field is invisible, just a permanently rosy RTT."""
    line = "192.168.1.1 : xmt/rcv/%loss = 1/1/0%, min/avg/max = 1.0/2.0/3.0"
    assert nw.parse_fping_report(line, ["192.168.1.1"]) == {"192.168.1.1": 2.0}


def test_a_host_fping_never_mentioned_reads_as_no_reply():
    """Absent from the report must mean down, not missing from the dict.

    poller() does results.get(h.ip), so a missing key and a None are the same to it —
    but only because every requested address is seeded. Drop the seeding and an
    unmentioned host silently keeps its previous state forever.
    """
    got = nw.parse_fping_report("", ["192.168.1.1", "192.168.1.2"])
    assert got == {"192.168.1.1": None, "192.168.1.2": None}


def test_a_reply_with_no_timing_still_counts_as_up():
    """recv is what decides alive; the timing block is a bonus fping may not print."""
    line = "192.168.1.1 : xmt/rcv/%loss = 1/1/0%"
    assert nw.parse_fping_report(line, ["192.168.1.1"]) == {"192.168.1.1": 0.0}


def test_zero_rtt_is_up_not_down():
    """A sub-millisecond reply reads as 0.0, which is falsy — alive is `is not None`."""
    line = "192.168.1.1 : xmt/rcv/%loss = 1/1/0%, min/avg/max = 0.0/0.0/0.0"
    got = nw.parse_fping_report(line, ["192.168.1.1"])
    assert got["192.168.1.1"] == 0.0 and got["192.168.1.1"] is not None


@pytest.mark.parametrize("noise", [
    "fping: can't create socket (must run as root?)",
    "192.168.1.9 : duplicate for [0], 64 bytes, 0.05 ms",
    "",
    "ICMP Host Unreachable from 192.168.1.254 for ICMP Echo sent to 192.168.1.9",
])
def test_noise_lines_are_ignored(noise):
    """fping writes warnings and errors to the same stream as the report."""
    assert nw.parse_fping_report(noise, ["192.168.1.9"]) == {"192.168.1.9": None}


# ────────────────────────────────────────────────────────────────── arp table ──

def test_linux_ip_neigh_is_parsed():
    text = """\
192.168.1.1 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE
192.168.1.5 dev eth0 lladdr 11:22:33:44:55:66 STALE
"""
    assert nw.parse_arp_output(text) == {"192.168.1.1": "aa:bb:cc:dd:ee:ff",
                                         "192.168.1.5": "11:22:33:44:55:66"}


def test_macos_arp_an_is_parsed():
    text = "? (192.168.1.1) at aa:bb:cc:dd:ee:ff on en0 ifscope [ethernet]\n"
    assert nw.parse_arp_output(text) == {"192.168.1.1": "aa:bb:cc:dd:ee:ff"}


def test_macos_unpadded_octets_are_zero_padded():
    """arp(8) on macOS prints 1:2:3:4:5:6, not 01:02:03:04:05:06.

    The OUI lookup is a dict hit on mac[:8], so an unpadded prefix simply never matches
    and every Espressif box on the network loses its vendor hint. Silent, and the reason
    each octet is re-parsed rather than trusted.
    """
    text = "? (192.168.1.1) at 1a:2:3c:4:5e:6 on en0 ifscope [ethernet]\n"
    assert nw.parse_arp_output(text) == {"192.168.1.1": "1a:02:3c:04:5e:06"}


def test_uppercase_macs_are_lowercased():
    """OUI keys are lowercase, so a mixed-case ARP table would silently miss them all."""
    text = "192.168.1.1 dev eth0 lladdr AA:BB:CC:DD:EE:FF REACHABLE\n"
    assert nw.parse_arp_output(text) == {"192.168.1.1": "aa:bb:cc:dd:ee:ff"}


@pytest.mark.parametrize("line", [
    "192.168.1.9 dev eth0  FAILED",                      # no lladdr yet
    "192.168.1.9 dev eth0 lladdr aa:bb:cc INCOMPLETE",   # truncated
    "aa:bb:cc:dd:ee:ff on en0",                          # mac with no address
    "",
])
def test_lines_without_both_halves_are_skipped(line):
    """An incomplete ARP entry is normal; it must not become a half-filled mapping."""
    assert nw.parse_arp_output(line) == {}


def test_ipv6_neighbours_are_ignored():
    """The address regex only matches dotted quads, and the rest of netwatch is v4."""
    text = "fe80::1 dev eth0 lladdr aa:bb:cc:dd:ee:ff router REACHABLE\n"
    assert nw.parse_arp_output(text) == {}


# ───────────────────────────────────────────────────────────────── oui vendor ──

def test_every_oui_prefix_matches_the_shape_arp_produces():
    """A mistyped prefix never matches and never errors — the hint just never appears.

    discover() looks up mac[:8] against these keys, and parse_arp_output emits lowercase
    zero-padded octets, so anything else in this table is dead weight nobody notices.
    """
    for prefix, vendor in nw.OUI.items():
        assert len(prefix) == 8, f"{vendor}: {prefix!r} is not 8 characters"
        assert prefix == prefix.lower(), f"{vendor}: {prefix!r} is not lowercase"
        assert nw.parse_arp_output(f"192.168.1.1 dev eth0 lladdr {prefix}:00:00:00 REACHABLE"), \
            f"{vendor}: {prefix!r} does not parse as MAC octets"


@pytest.mark.parametrize("mac, vendor", [
    ("b8:27:eb:11:22:33", "Raspberry Pi"),
    ("24:0a:c4:11:22:33", "Espressif"),
    ("00:11:32:11:22:33", "Synology"),
])
def test_vendor_lookup_uses_the_first_three_octets(mac, vendor):
    assert nw.OUI.get(mac[:8]) == vendor


def test_unknown_mac_has_no_vendor():
    assert nw.OUI.get("de:ad:be:ef:00:11"[:8]) is None


if __name__ == "__main__":
    # Self-contained: the shebang runs this file, and this hands it to pytest with any
    # arguments the caller passed, so `./test_netwatch.py -k segment` behaves as expected.
    sys.exit(pytest.main([__file__, *sys.argv[1:]]))
