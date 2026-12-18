# NXDN plugin for SDR Scanner

Decodes NXDN: Type-C trunking control channels and conventional channels, NXDN48 (Kenwood NEXEDGE
4800, 6.25 kHz) and NXDN96 (12.5 kHz). Lists calls with talkgroup, unit ID, channel, emergency and
encryption, writes a CSV call log, and follows trunked calls on a spare receiver using your channel
plan. Voice is played through your own DSD-FME program (NXDN voice uses a proprietary codec this
program doesn't include). Encrypted calls are muted or ignored, never decrypted.

- **Plugin id:** `nxdn` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's IQ samples at 48 kHz.
- **Declares that it:** starts other programs, accepts network connections, reads or writes files outside its data folder (shown before you turn it on).
- **Audio:** it may play its own audio for the channels it decodes.

It is modelled on the P25 trunking plugin and works the same way.

## Setting it up

1. **Add a channel** on the system's control channel, or on a conventional NXDN channel: FM, with a
   **6.25 kHz** bandwidth for NXDN48 / NEXEDGE 4800 or **12.5 kHz** for NXDN96. Attach *NXDN* to it
   (channel dialog → *Decoders*). The plugin finds out which kind it is: the top of its tab says e.g.
   "CC (453.4000 MHz): NXDN48 control channel", then the system, site and RAN once they are decoded,
   the channel plan it uses, and what is missing.
2. **Channel plan** (trunked systems). Type-C control channels send channel *numbers*, not
   frequencies: the radios are programmed with the frequencies, and so must the plugin be. In
   *Plugins → Plugins… → NXDN → Settings…*, *Channel plans* tab, press *Paste from RadioReference…*
   and paste the site's frequencies as copied from the system's RadioReference page, e.g. for TN
   Homeland Security District 7, site 014 (Clarksville West):
   `453.400c	452.4375	453.125	453.475	461.7875	462.1375	463.2625	463.2875	464.150`.
   They are numbered 1, 2, 3… in the order given (*Number the channels from* changes the first
   number), and `c` marks the control channel. **Check the numbers:** RadioReference doesn't list
   NXDN channel numbers, and systems use their own (the off-air control channel this plugin was
   checked on calls itself channel 60). The top of the NXDN tab shows the number the control channel
   gives itself, and warns when the plan numbers its frequency differently. Give the site's name and number; pasting the whole site table (Site, Name, County,
   Freqs) adds every site at once. Numbered channels can be typed too: `1=451.0125, 2=451.0250`,
   or a range `1-40=451.0125/6.25` (channel 1 at 451.0125 MHz, then every 6.25 kHz). Double-click
   a site to correct its numbers. Each control channel uses the plan of the site it belongs to
   (the one whose control channel it is); a call on a channel that isn't in the plan is listed
   with its number and not followed, and the top of the tab lists the missing numbers. *Add control channels* adds a channel
   for the selected sites' control channels.
3. **Talkgroups and systems.** The *Talkgroups* tab holds talkgroup lists (names, priority, record,
   alert, lock-out...): paste the system's talkgroup table from RadioReference or import a CSV,
   select several rows and press *Edit selected…* to change them together, and *Export CSV…* to
   save a list. The *Systems* tab pairs a talkgroup list with a list of channel plans: one system
   configuration per system you listen to (the first is made for you). The *Following* tab sets
   how followed calls are received; it is shared with the other trunking decoders.
4. **A second dongle** to follow the calls: *Radio → Receivers → Extra receivers… → Add*, *Use for:
   Follow trunked voice calls*, as for P25. Without one, calls on frequencies the main dongle covers
   are still followed.
5. **DSD-FME** for the voice: set *DSD-FME program* to your `dsd-fme` executable. The plugin starts it
   with `-fi` (NXDN48) or `-fn` (NXDN96), sends it a clean copy of the symbols it recovered over a
   local TCP connection and plays the voice it sends back (local UDP). Without it, calls are listed
   and followed but silent. On conventional channels the digital noise is replaced by the voice (or
   by silence), unless you turn *Voice on conventional channels* off.

## Settings

Change them in *Plugins → Plugins… → Settings…* (the *Settings* tab). They are kept per user (never in
a shared profile); the talkgroups, channel plans and systems are kept in the profile.

| Setting | Default | What it does |
|---|---|---|
| NXDN type | Automatic | Automatic finds the symbol rate by itself. NXDN48 is Kenwood's NEXEDGE 4800 (6.25 kHz channels); NXDN96 uses 12.5 kHz channels. |
| Follow voice calls | on | Receive each trunked call on its traffic channel (on a receiver that covers it, or on an extra receiver set to follow trunked voice calls). Needs the site's channel plan: paste it from RadioReference in the Channel plans tab. Talkgroups locked out in the Talkgroups tab are not followed. |
| DSD-FME program | (empty) | Full path of your dsd-fme executable (e.g. C:\dsd-fme\dsd-fme.exe). It decodes the voice; without it calls are logged and followed but not heard. Only enter programs you trust. |
| Extra DSD-FME options | (empty) | Added to the command line. Leave empty normally. |
| Voice on conventional channels | on | On a conventional NXDN channel, play the voice through DSD-FME instead of the digital noise |
| Encrypted calls | Mute (follow and log, no audio) | Encrypted calls can't be heard. Mute: follow and log them, play nothing. Ignore: stop following them once the traffic channel shows the encryption (keeps receivers free). |
| Follow individual (unit-to-unit) calls | off | — |
| End a call after no updates for (s) | 5.0 | — |
| Write a CSV call log | on | One file a day, nxdn-calls-YYYY-MM-DD.csv, a row per call when it ends |
| CSV log folder | (empty) | Empty: the nxdn folder in the recordings folder |
| Alert on talkgroups / unit IDs | (empty) | Comma-separated numbers or ranges, e.g. 100, 200-299 |
| Alert on emergency calls | on | — |
| Advanced mode | off | Gather the rest of what the system sends in the clear, with extra columns and a row for each kind ticked below (written to a daily nxdn-events CSV file too, with the CSV call log on) |
| Advanced: call details | on | Priority, channel number, RAN, system and the encryption type and key ID |
| Advanced: registrations and disconnects | on | — |
| Advanced: system information | on | Site and service information, control channels and adjacent sites (when they change) |
| Advanced: messages not decoded | off | Other messages as hex |
| Wrap long text in the table | off | Long messages wrap onto several lines instead of being cut off at the column edge |

## What it shows

At the top of the tab, a line for each channel the plugin decodes says what it is (looking for frames,
NXDN48 or NXDN96, control channel or conventional), the system, site and RAN, the channel plan it uses
(or that it has none) and the channel numbers granted that aren't in the plan. Another line says why
calls are silent (no DSD-FME program, not found, stopped) and one appears if the CSV log can't be
written. Problems also go to *Messages*, to keep.

Each call has a row: when it started, the site (system-site), the talkgroup (or, for an individual
call, the unit called) and its name from the *Talkgroups* tab, the calling unit's ID, the
frequency, group or individual (conventional calls are marked so), emergency and encryption flags,
the status (following, encrypted (muted), not in the channel plan, ended…) and the length. On the
traffic channel the call's own signalling fills in the unit talking and the encryption (scrambler,
DES or AES, and the key ID), and its release ends the call.

Advanced mode adds the priority, channel number, RAN, system and encryption columns, and rows for
site and service information, control channels, adjacent sites, registrations, group registrations
and disconnects (and, if asked for, messages it doesn't decode, as hex). Right-click the column
titles to hide single columns.

## How it works

- **Demodulation** (`demod.py`): the FM discriminator of the channel, the root-raised-cosine matched
  filter (roll-off 0.2), symbol timing from the squared signal's line at the symbol rate, and the
  frequency offset and symbol size tracked, at 2400 (NXDN48) or 4800 (NXDN96) symbols/s.
- **Frames** (`frames.py`): the 10-symbol frame sync word (0xCDF59) and the LICH (channel type,
  function, direction, with its parity) of each 192-symbol frame; a flywheel accepts a frame only
  when another is a whole number of frames away, so noise can't start calls. The rest of the frame is
  descrambled (PN9) and the channels decoded: deinterleaving, depuncturing, a Viterbi decoder for the
  rate 1/2, constraint length 5 code, and the CRC: CAC on control channels (CRC-16), SACCH (CRC-6,
  four of them make a superframe message) and FACCH1 (CRC-12) on traffic channels.
- **Messages** (`messages.py`): voice call assignments (VCALL_ASSGN), voice calls (VCALL, with the
  encryption), releases, site, service and control channel information, adjacent sites,
  registrations and disconnects.

## How far it has been tested

The control channel was checked on an **off-air recording** of a NEXEDGE 4800 (NXDN48) Type-C
control channel: the demodulator, the frame sync, the LICH, the scrambler, the CAC's interleaving,
puncturing and CRC, and the service and site information messages (two of its frames are in the
tests). That recording corrected what had been written from the specification alone: the
scrambling starts at the LICH and its feedback taps bits 0 and 4, the CAC's puncturing removes the
second bit of pairs 2 and 6 of every 7, and the transmitter's pulses need a plain low-pass receive
filter rather than a root-raised-cosine one. On that recording about half the control channel blocks
decode (its symbol timing jumps now and then); the rest are dropped by the CRC, never misread.
Not checked off the air yet: traffic channels (SACCH and FACCH1: the decoder tries both likely
puncturing patterns and the CRC decides), call grants and NXDN96. If frames are found but nothing
decodes, the tab and *Messages* say so: please record the channel
for a minute (*Radio → Record IQ*) and report it (*Help → Report a bug*), so the decoding can be
checked against it. Not decoded: Type-D (IDAS) trunking, direct frequency assignment (DFA) messages,
data calls' contents, talker aliases. Nothing is ever decrypted.

## Files

- `__init__.py`, `demod.py`, `frames.py`, `messages.py`, `plugin.py`, `voice.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `nxdn` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> nxdn
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/nxdn
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
