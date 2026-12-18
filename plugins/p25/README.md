# P25 trunking plugin for SDR Scanner

Decodes P25 control channels (Phase 1 and Phase 2 systems; C4FM, CQPSK and simulcast): the system
and site, every voice grant, Motorola patches. Lists calls with talkgroup, radio ID, encryption and
emergency flags, writes a CSV call log, and follows calls on a spare receiver. Voice is played
through your own DSD-FME program (P25 voice uses proprietary codecs this program doesn't include).
Encrypted calls are muted or ignored, never decrypted.

- **Plugin id:** `p25` (version 2.1, by SDR Scanner; needs plugin API 5, SDR Scanner 0.9.6 or newer)
- **Works on:** FM channels; it reads the channel's IQ samples at 48 kHz.
- **Declares that it:** starts other programs, accepts network connections, reads or writes files outside its data folder (shown before you turn it on).
- **Audio:** it may play its own audio for the channels it decodes.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Follow voice calls | on | Receive each call on its voice channel (on a receiver that covers it, or on an extra receiver set to follow trunked voice calls). Talkgroups locked out in the Talkgroups tab are not followed. |
| DSD-FME program | (empty) | Full path of your dsd-fme executable (e.g. C:\dsd-fme\dsd-fme.exe). It decodes the voice; without it calls are logged and followed but not heard. Only enter programs you trust. |
| Extra DSD-FME options | (empty) | Added to the command line, e.g. -N for its text interface. Leave empty normally. |
| Encrypted calls | Mute (follow and log, no audio) | Encrypted calls can't be heard. Mute: follow and log them, play nothing. Ignore: log them but don't follow them (keeps receivers free for calls you can hear). |
| Follow private (radio-to-radio) calls | off | — |
| End a call after no updates for (s) | 3.0 | — |
| Control channel modulation | Auto | Auto tries both. Simulcast (LSM) and CQPSK systems are 'linear'; single-site systems are usually C4FM. |
| Write a CSV call log | on | One file a day, p25-calls-YYYY-MM-DD.csv, a row per call when it ends |
| CSV log folder | (empty) | Empty: the p25 folder in the recordings folder |
| Alert on talkgroups / radio IDs | (empty) | Comma-separated numbers or ranges, e.g. 17500, 17400-17499 |
| Alert on emergency calls | on | — |
| Advanced mode | off | Gather all the metadata the system sends in the clear (see [Advanced mode](#advanced-mode)) |
| Advanced: call details | on | Priority, service options, channel number, system and NAC columns; on Phase 1 voice channels also the encryption algorithm and key ID (experimental) |
| Advanced: talkgroup affiliations | on | Which radio joins which talkgroup, and radios moving to this site |
| Advanced: registrations | on | Radios registering on the system and leaving it (switched on and off) |
| Advanced: status, messages and radio commands | on | Status updates, short messages, call alerts (pages), radio checks, inhibits and monitoring |
| Advanced: data and phone calls | on | Data channel grants and pages (SNDCP), and telephone interconnect calls |
| Advanced: acknowledged, queued and denied requests | on | — |
| Advanced: system information | on | System time, services, this and adjacent sites, control and data channels, band plans, patches and the station's call sign (each time it changes) |
| Advanced: messages not decoded | off | Other messages as hex, for study |
| Wrap long text in the table | off | Long messages wrap onto several lines instead of being cut off at the column edge |

## Status at the top of the tab

A line for each control channel says whether it has been found yet (and with which modulation), then
the system, WACN, RFSS, site (with its name from the Sites tab) and NAC, and the system configuration
it uses; it notes when the control channel goes quiet. Further lines say why calls are silent (no
DSD-FME program, not found, stopped) or that the CSV log can't be written; those problems also go to
*Messages*.

## Talkgroups, sites and systems

The settings dialog has more tabs than *Settings*:

- **Talkgroups:** named talkgroup lists. *Paste from RadioReference…* takes the talkgroup table
  copied from a system's page (with its header row; category headings and the encrypted modes DE /
  TE are kept), *Import CSV…* a RadioReference export or a list saved here. Edit names, tags and
  priorities in the table; select several rows (Ctrl or Shift) and press *Edit selected…* (or
  right-click) to change their tag, category, priority, recording, alert, lock-out, encrypted flag,
  receiver or output device together: only what you tick changes. Double-click a talkgroup's number
  to change it. *Export CSV…* saves the list (or what the filter shows) in columns that import back.
- **Sites:** named site lists, pasted from the RadioReference site table (RFSS, Site, Name, County,
  Freqs; control channels end in `c`) with the system's name and ID. Edit one site, or several
  together (system, system ID, RFSS, county); *Export CSV…*; *Add control channels* adds a channel
  for each control channel of the selected sites, decoded by this plugin.
- **Systems:** a system configuration for each P25 system you listen to: a talkgroup list and a site
  list, ticked when in use. A control channel belongs to the ticked configuration whose sites have
  its frequency or its system ID and site (or else the first one), so each call's name, priority,
  lock-out and recording come from its own system's list, and new talkgroups heard are added to that
  list. *New system…* makes empty lists for it (or uses lists no system has yet); pick shared lists
  in the table instead if two systems share talkgroups.
- **Following:** how followed calls are received (their squelch, how many at once, when a call
  ends, and talkgroups that aren't in the list), shared by every trunking decoder.

The lists and systems are kept in the profile; *Radio → Talkgroups & trunking* of earlier versions
moved here, and its lists become the first system configuration.

## Advanced mode

Normally the tab lists calls. With **Advanced mode** on, the plugin also shows everything else the
system sends in the clear, each kind of data can be turned on or off with the *Advanced:* settings
above, and the table gets these extra columns:

| Column | |
|---|---|
| Event | What the row is: *Call*, *Affiliation*, *Registration*, *Status*, *Denied*, *System time*, *Adjacent site*… |
| Target | The radio a message is addressed to (the *Radio ID* column is the radio that sent it, or the one it is about) |
| Priority, Options | A call's priority (0–7) and service options (duplex, packet) |
| Channel | The channel number as sent (band plan–channel), next to its frequency in *MHz* |
| System, NAC | WACN.system ID and the network access code |
| Encryption | On Phase 1 voice channels: the algorithm and key ID, e.g. `AES-256 (0x84), key 0x1234` |
| Details | Everything else, in words: the talkgroup a radio joined, why a request was denied, the system clock… |

What it decodes, besides grants and band plans:

- **Affiliations and registrations:** group affiliation responses (radio → talkgroup, accepted or
  not), location registrations, unit registrations (with the radio's unit ID), registration
  commands, deregistrations.
- **Unit messages:** status updates (unit and user status), status queries, short messages, call
  alerts, radio unit monitor, extended functions (radio check, inhibit, uninhibit, detach),
  radio-to-radio call requests.
- **Data and phone:** SNDCP data channel grants and pages, telephone interconnect grants (with
  their call timer).
- **Responses:** acknowledgements, queued and denied requests, with the service and the reason.
- **System:** the system time and the local time offset (and how far the system clock is from this
  computer's), services available and supported, this site, adjacent sites, secondary control
  channels, the data channel, band plans, patches, and the Motorola station call sign.
- **Link control** on terminators (control and voice channels): status, messages, call alerts,
  extended functions, phone calls, secondary control channels, besides the call and site words.
- **Voice channel metadata (Phase 1, experimental):** the header (HDU) and the voice frames' link
  control (LDU1) and encryption sync (LDU2): the encryption algorithm and key ID, the radio ID and
  the call's priority. It is shown, never used to mute or follow (the encrypted flag of the grant
  does that). These are decoded with their Reed-Solomon codes; they were tested on synthetic
  signals only, as no off-air Phase 1 voice recording was at hand.

Repeats don't fill the table: each distinct activity has one row, updated with a count (*×12*);
system broadcasts are shown once and again only when they change. Rows involving a radio or
talkgroup in *Alert on talkgroups / radio IDs* are highlighted. With *Write a CSV call log* on, every
new row also goes to `p25-events-YYYY-MM-DD.csv` (time, site, system, NAC, event, talkgroup and its
name, radio ID, target, frequency, channel, details).

Right-click the column titles to hide single columns; the program keeps that choice.

Not decoded: Phase 2 voice channels' signalling (MAC messages, including their encryption
details), talker aliases, and vendor messages other than Motorola's patches and call sign (they
are listed raw with *Advanced: messages not decoded*). Nothing is ever decrypted.

## Files

- `__init__.py`, `demod.py`, `fec.py`, `messages.py`, `phase1.py`, `plugin.py`, `voice.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`). `fec.py` is the Reed-Solomon code of the voice frames' metadata.
- `tests/` — its tests (`conftest.py` makes the folder importable as `p25` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> p25
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/p25
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
