# netwatch

netwatch watches hosts on a local network and announces link state changes out loud. This
README covers installation, daily use, and configuration. It is for anyone running the tool
on macOS or Linux.

It exists for one situation: you are behind the rack with a cable in your hand and no view
of the screen. netwatch probes the hosts you select once a second, and speaks the name of
each host as it goes down or comes back.

```
netwatch · 4 hosts · up 4m18s · [s]peech on · [n]ames short · fping · [q]uit

HOST            IP                   RTT        FOR   LOSS RECENT
● garage-cam    192.168.1.87           —         8s    31% ▁▁▁▁▁▁▁▁▁▁▁▁
● cam-1         192.168.1.59      14.2ms      1h02m     2% ▀▀▀▀▁▀▀▀▀▀▀▀
● loft-ap       192.168.1.42       3.1ms      1h02m     0% ▀▀▀▀▀▀▀▀▀▀▀▀
● nas.fritz.box 192.168.1.10       0.9ms      1h02m     0% ▀▀▀▀▀▀▀▀▀▀▀▀

── log ──
  ▼ 21:14:02  garage-cam down
```

## Run it

netwatch needs only [uv](https://docs.astral.sh/uv/). Run it straight from GitHub, with no
clone and no install step:

```
uv run https://raw.githubusercontent.com/rnorth/netwatch/main/netwatch
```

uv reads the inline dependency block in the script and installs `dnspython`, `rich`, and
`zeroconf` into its own cache on the first run. Later runs reuse that cache and start in
under a second.

### Installing it locally

Running from a URL fetches the script every time. Keep a local copy for repeat use, or to
edit it:

1. Clone this repository.
2. Make the script executable: `chmod +x netwatch`.
3. Link it onto your PATH: `ln -s "$PWD/netwatch" ~/bin/netwatch`.

Edit the file in the repository rather than through the symlink. `./netwatch` and
`netwatch` (once linked) both still go through `uv run`, by way of the script's shebang.

### Without uv

- `ping`, or `fping` for lighter probing
- Python 3.10 or later, with `rich` and `dnspython` installed by hand
  (`pip install rich dnspython`)
- A speech binary: `say` on macOS, `spd-say` or `espeak` on Linux

`zeroconf` stays optional either way. Without it, hosts that announce themselves only over
mDNS show as bare addresses.

Two optional tools improve the experience regardless of how netwatch runs:

```
brew install fping fzf
```

`fping` replaces one `ping` process per host with a single process for the whole round.
`fzf` gives a better multi-select in `--pick` mode.

## Use

The examples below show `netwatch`, for a local install. Running from the URL takes the
same arguments after the script path:

```
uv run https://raw.githubusercontent.com/rnorth/netwatch/main/netwatch --pick
```

```
netwatch                     # watch every host that answers
netwatch nas ap- .20         # fuzzy-filter to a subset
netwatch --pick              # choose from a list
netwatch --discover-only     # print the inventory and exit
```

On startup netwatch sweeps the local /24, reads the ARP table for MAC addresses, and
resolves names for any address it does not already know. It then takes over the terminal
with a full-screen display. Press `s` to toggle speech, `n` to toggle full names, and `q`
or ctrl-c to quit.

Positional arguments are fuzzy filters, matched against both the name and the address of
every host. A substring match beats a scattered one. Passing several patterns watches the
union of their matches.

### The display

| Column | Meaning |
| --- | --- |
| `●` | Green for up, red for down, grey until the state is established |
| `HOST` | Name, or the address for an unnamed host. The domain part is dimmed |
| `RTT` | Round-trip time of the last successful probe |
| `FOR` | Time in the current state. `never seen` marks a host that answered the startup sweep and nothing since |
| `LOSS` | Percentage of probes lost since startup |
| `RECENT` | Sparkline of the last 24 probes |

Down hosts sort to the top. The log below the table holds the last 8 state changes.

The header shows each hotkey in brackets, as `[s]peech on`. When netwatch cannot read the
keyboard — stdin is a pipe, or it is running as a background job — the brackets are gone
and the header reads `ctrl-c to quit`.

The display owns the alternate screen, so it redraws in place and never scrolls. Redirecting
output to a file therefore captures nothing. To keep a record, use `--log`.

### Speech

Changes inside an 0.8 second window merge into one utterance, so a switch reboot produces
"5 hosts are down: nas, loft-ap, cam-1 and 2 others" rather than five separate sentences.
Up to four names are read out in full. Utterances are spoken one at a time and never
overlap.

If an utterance waits more than 10 seconds behind others, netwatch drops it. Stale
announcements describe a network that has already moved on, which is worse than silence
when you are acting on what you hear.

Speech is on by default. Press `s` to toggle it while netwatch runs. The header shows the
current state, as `[s]peech on` or `[s]peech off`. To start silent, pass `--no-speak`.

When no speech binary is installed, the header reads `speech n/a` and `s` does nothing.

### Names

netwatch takes the name of a host from the first of these that produces one:

1. An alias from the configuration file.
2. A reverse DNS PTR record from the configured resolver.
3. An mDNS service announcement collected over a 3 second browse.
4. The name cache from an earlier run.

Reverse DNS goes to the resolver directly rather than through `socket.gethostbyaddr`. On
macOS that call races unicast PTR against multicast DNS and returns whichever answers
first, which makes the resulting name a coin flip.

Resolution runs only for addresses that are neither aliased nor cached, so a warm start
skips both the DNS round trip and the mDNS browse. netwatch caches misses as well as hits.
If DHCP moves an address to a different MAC, the cached name for that address is dropped.

To re-resolve every name, run `netwatch --refresh-names`.

### Short names

Every host on one network shares a domain, so netwatch speaks only the first label of a
dotted name: `nas.fritz.box` is announced as "nas is down". The table still prints the
whole name, with the domain dimmed. Addresses and single-label names are untouched.

To see and hear whole names, press `n` or pass `--full-names`. The header shows which
mode is active, as `[n]ames short` or `[n]ames full`. The `--log` file always records the
whole name.

### Run-together names

`livingroomappletv` read aloud as one word is a noise, not a name. Before speaking,
netwatch splits a run-together name against a built-in vocabulary of the words home
networks are named from — rooms, device types, brands — so that one becomes "living room
apple T V". Hyphens, underscores and camelCase already split, and still do.

The split is all-or-nothing: a name that does not fall apart cleanly into known words is
spoken exactly as it is, rather than guessed at. So an unknown name is read as it always
was, never mangled into wrong words.

If netwatch misses a name you care about, add its words to `LEXICON` near the top of the
speech section — the vocabulary is meant to grow. For a one-off, or for a name no word
list will ever help with, give the host an alias in `~/.netwatch.json`; aliases go
through the same splitter, so write one the way you want it read.

## Configuration

Aliases and the name cache live in `~/.netwatch.json`.

```json
{
  "aliases": {
    "192.168.1.42": "Loft AP"
  }
}
```

Aliases outrank every other source of names, and netwatch never overwrites them. If a name
is wrong or unhelpful, pin it here. netwatch owns the `names` key and rewrites it on every
run.

## Options

| Option | Default | Effect |
| --- | --- | --- |
| `--subnet CIDR` | local /24 | Sweep a different range |
| `--hosts-file PATH` | — | Skip discovery and read one host or address per line |
| `--pick` | off | Select hosts from a list, using `fzf` when installed |
| `--discover-only` | off | Print the inventory and exit |
| `--interval SECONDS` | 1.0 | Minimum gap between rounds |
| `--timeout MS` | 1200 | Probe timeout |
| `--down-after N` | 3 | Consecutive misses that mark a host down |
| `--up-after N` | 1 | Consecutive hits that mark a host up |
| `--coalesce SECONDS` | 0.8 | Window for merging changes into one utterance |
| `--voice NAME` | system | `say(1)` voice, for example `Daniel` |
| `--no-speak` | off | Start silent (`s` still turns speech on) |
| `--no-mdns` | off | Skip the mDNS browse |
| `--full-names` | off | Show and speak whole hostnames, not just the first label |
| `--refresh-names` | off | Re-resolve every name instead of trusting the cache |
| `--log PATH` | — | Append state changes to a CSV file |

A round waits for its slowest host, so a large `--timeout` pushes the real gap between
rounds above `--interval`.

### Why the timeout is 1200ms

A host in 802.11 power save wakes on the DTIM cycle, which at a 102.4ms beacon and a DTIM
of 8 runs to roughly 819ms. Such hosts answer every probe, only late. A shorter timeout
cuts through the middle of that distribution and reports around 40% loss on a host with
nothing wrong with it. Lower the value for a wired-only set of hosts, and leave it alone
where anything runs on battery.

## Failure handling

If `fping` wedges, netwatch abandons the round rather than scoring it. Treating a stalled
prober as a total outage would announce a network-wide failure into your ear and freeze the
display on a lie. Skipped rounds appear in the log as `probe stalled`.

Names arrive from other machines on the network, so netwatch strips control characters from
every name before printing, speaking, logging, or caching it.

The `--log` file is written through a real CSV writer, so a name containing a comma or a
quote stays in its own column instead of shifting every column after it. A name that opens
with `=`, `+`, `-` or `@` is prefixed with an apostrophe: spreadsheets evaluate such a cell
as a formula however it is quoted, and these names are not ours to trust.

On SIGTERM or SIGHUP the display unwinds properly and restores the terminal.

## Tests

```
./test_netwatch.py                    # uv resolves deps on first run
./test_netwatch.py -k segment         # arguments go straight to pytest
```

The tests are a `uv` script like netwatch itself, so pytest and the runtime dependencies
come from the header rather than anything you have to install.

They cover the speech path, which is the part with an actual algorithm in it. The word
list is what will keep changing, and a lexicon regression is silent — a name simply stops
splitting, and nobody notices until they hear it.
