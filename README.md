# SDR Multi-Channel Scanner

Listen to many radio channels **at the same time** with a single RTL-SDR dongle.
Every channel inside the dongle's capture bandwidth (about 2 MHz at 2.4 MS/s) is
received in parallel, each with its own squelch, tone squelch, volume, pan and
output device. Channels too far apart to receive together are covered by
**scanning**: the dongle steps between sets of channels and stops wherever
something is heard. **Decoders** turn pagers, aircraft and ship data, trunked
radio systems and speech into text.

It runs on Windows (a ready-made program, no Python needed), Linux and macOS,
and works without a dongle too, on IQ recordings.

![Screenshot: the demo recording with channel lists, a priority channel and last-heard times](docs/screenshot.png)

**[Download for Windows](https://github.com/calebking-me/sdr-monitor-station/releases/latest)** ·
[Install](#install) · [Quick start](#quick-start) · [Decoders](#decoders) ·
[Writing plugins](#writing-plugins) · [Changelog](CHANGELOG.md)

## What it does

**Receive**

- **FM, AM and SSB.** Narrow (12.5 kHz) and wide (25 kHz) FM, or any filter
  width you type. AM with carrier-tracking AGC, so quiet and strong stations play
  at the same level. USB and LSB with AGC and a per-channel fine tune.
- **HF** through direct sampling (RTL-SDR Blog V3) or an upconverter; the **bias
  tee** can power an LNA or active antenna.
- **Squelch:** *Auto* sets it from the measured noise floor. Tone
  squelch on all 51 standard **CTCSS** tones and all 104 **DCS** codes; the tone
  or code each FM channel uses is shown, logged, and can be adopted with one
  click. A tone-squelched channel keeps the start of the transmission instead of
  cutting it off.
- **Audio your way:** an output device, volume and left/right pan per channel,
  solo and mute, a master volume, and **priority channels** that turn the others
  down while they talk. Noise reduction, notches, an equaliser, loudness
  levelling and a noise blanker per channel.
- **Click anywhere on the spectrum to listen**, without adding a channel.

**Find, organise and scan**

- **Presets** for FRS, GMRS, MURS, CB, NOAA weather, marine VHF, 2 m simplex,
  PMR446, aviation, ACARS, ADS-B and SSB calling frequencies. **CSV and CHIRP**
  import and export.
- **Channel lists** ("Local", "Marine", "CB"…) switched with Ctrl+1…9; drag to
  reorder; **edit many channels at once**; bookmarks on the spectrum.
- **Scanning across bands:** monitor 146, 162 and 462 MHz from one dongle, with
  scan speed, dwell, hold, priority checks, lock-outs, scan weighting and a
  time-of-day schedule. **Search** a range for activity and turn what it finds
  into channels.
- **Several dongles at once:** channels are shared out by frequency, and a spare
  dongle can follow trunked calls.

**Decode**

- **20 decoders** come with the program, each a plugin: POCSAG and FLEX pagers,
  Morse, DMR, **P25 trunking** and **NXDN** (both follow trunked calls), ACARS, ADS-B, AIS, APRS, marine
  DSC, ATIS, RDS, DTMF / 5-tone / SELCAL, an ISM-band analyser, digital-mode
  identifiers, signal meters, and speech-to-text **transcription** (Vosk comes
  with the program). See [Decoders](#decoders).

**Record and review**

- A recording per transmission (WAV, FLAC, Ogg or Opus), raw IQ recording,
  instant replay of the last 30 seconds, and a storage limit for the folder.
- An **activity log** with a built-in player, an activity timeline, a
  **Statistics** tab and a **Map** of everything that reports a position.

**Make it yours**

- **Six themes**, each light or dark (or high contrast), and a font for each kind
  of text. Spectrum above or beside the channels, a streamlined view, borderless
  and full-screen windows for a dedicated monitor.

**Connect**

- Sources: RTL-SDR, rtl_tcp, SpyServer, KiwiSDR, IQ files, and SoapySDR devices
  (Airspy, HackRF, SDRplay, LimeSDR…) when SoapySDR is installed.
- A local **web UI and API**, a **headless mode**, alerts to MQTT, webhooks,
  Telegram or e-mail, and audio streams (UDP, RTP, Icecast). All off until you
  turn them on.
- **Plugins:** add a feature with a Python file, without changing the program.

It never transmits, and never decrypts anything.

### New in 0.9.6

- **NXDN decoder.** A new *NXDN* decoder, modelled on *P25 trunking*, for NXDN48
  (Kenwood NEXEDGE 4800, 6.25 kHz) and NXDN96 (12.5 kHz): Type-C trunking control
  channels (calls followed on a spare dongle, using your channel plan) and
  conventional channels, with voice through DSD-FME. See [NXDN](#nxdn).
- **P25 Advanced mode.** The *P25 trunking* decoder can now gather everything a
  system sends in the clear: talkgroup affiliations, registrations, unit status,
  messages, call alerts, radio checks and inhibits, data and phone calls,
  denied and queued requests, the system clock, sites, band plans and the
  station's call sign, and on Phase 1 voice channels the encryption algorithm
  and key ID. Tick the kinds of data you want; each gets its own rows and
  columns. See [P25 trunking](#p25-trunking).
- **System configurations.** Talkgroups and sites moved from *Radio → Talkgroups
  & trunking* to tabs in the *P25 trunking*, *NXDN* and *DMR* settings, as named
  lists: a *Systems* tab pairs a talkgroup list with a site list for each system
  you listen to, so several systems can be set up at once. Select several
  talkgroups or sites to edit them together, and export either as CSV.
- **NXDN channel plans from RadioReference:** paste a site's frequencies as
  copied (`453.400c 452.4375 …`); they are numbered in order.
- **Choose a decoder table's columns:** right-click the column titles.

Earlier releases: see the [changelog](CHANGELOG.md).

## Contents

- [Install](#install) · [Quick start](#quick-start)
- [Channels](#channels): [adding](#adding-channels), [lists](#channel-lists),
  [editing several](#selecting-reordering-and-editing-several-channels),
  [priority and alerts](#priority-alerts-and-temporary-mute), [squelch](#squelch),
  [SSB and HF](#ssb-and-hf), [click to listen](#click-to-listen),
  [audio](#audio), [presets](#preset-lists), [CSV import](#importing-channels-from-csv)
- [Tuning and scanning](#tuning-and-scanning) · [Several dongles](#several-dongles)
- [Decoders](#decoders): [POCSAG](#pocsag-pagers), [Morse](#morse-code-cw),
  [DMR](#dmr), [P25 trunking](#p25-trunking), [NXDN](#nxdn), [ACARS](#acars), [ATIS](#atis),
  [Signal / SNR](#signal--snr), [Transcription](#transcription)
- [Recordings, logs and data](#recordings-logs-and-data) ·
  [Look and feel](#look-and-feel) · [Remote control, alerts and streams](#remote-control-alerts-and-streams)
- [Files and folders](#files-and-folders) · [Keyboard shortcuts](#keyboard-shortcuts)
- [Writing plugins](#writing-plugins) · [How it works](#how-it-works) ·
  [Security and privacy](#security-and-privacy) · [Development](#development) ·
  [Troubleshooting](#troubleshooting) · [License](#license)

---

## Install

### Windows: the ready-made program (no Python needed)

1. Download `SDRScanner-<version>-win64.zip` from the
   [latest release](https://github.com/calebking-me/sdr-monitor-station/releases/latest).
2. Extract it to a folder you own, for example in *Documents* or on the Desktop.
   Keep the `_internal` folder next to `SDRScanner.exe`. (A folder you can't
   write to, such as *Program Files*, works too, but then speech models are kept
   in your user folder instead of the program's.)
3. Install the WinUSB driver with Zadig, once per dongle (below).
4. Run `SDRScanner.exe`.

Windows SmartScreen may warn about an unrecognised app, because the program
isn't code-signed: click *More info → Run anyway*. Or build it yourself: see
[Building](#building).

**The WinUSB driver (Zadig).** Windows' own DVB-T TV driver blocks SDR access.

1. Plug in the dongle. Download Zadig from <https://zadig.akeo.ie/> and run it.
2. *Options → List All Devices*.
3. Pick **Bulk-In, Interface (Interface 0)**. It may be called "RTL2838UHIDIR"
   or "RTL2832U". Do *not* pick Interface 1, or your keyboard or mouse.
4. Check that the USB ID is `0BDA 2838` (or `0BDA 2832`), choose **WinUSB**, and
   click **Replace Driver**.

If you later plug the dongle into a different USB port, you may need to do this
again.

### Windows: from source

Python 3.10 or newer (tested with 3.12 and 3.13). In PowerShell, in the project
folder:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Then install the Zadig driver as above, and double-click `run_scanner.bat` (or
run `python -m sdrscanner`). `pyrtlsdr[lib]` brings a prebuilt `librtlsdr`, so
most users need nothing else.

### Linux

```bash
sudo apt install librtlsdr0 libportaudio2      # Debian/Ubuntu; Fedora: rtl-sdr portaudio
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
./run_scanner.sh
```

- Stop the kernel's DVB driver from claiming the dongle:
  `echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/blacklist-rtl.conf`,
  then unplug and replug it.
- To use the dongle without root, install the udev rules (the `rtl-sdr` package
  ships them), or add yourself to the `plugdev` group.

### macOS

Install the libraries with Homebrew (`brew install librtlsdr portaudio`), then
use a virtual environment and `pip install -r requirements.txt` as on Linux, and
run `python -m sdrscanner`. Test builds of a Linux AppImage and a macOS app are
made by the *Linux and macOS builds* workflow (*Actions* tab).

### RTL-SDR Blog V4, and other librtlsdr builds

The bundled library is the classic osmocom build. **RTL-SDR Blog V4** dongles
need the RTL-SDR Blog driver fork:

- **Windows:** download `Release.zip` (x64) from
  <https://github.com/rtlsdrblog/rtl-sdr-blog/releases>, and copy `rtlsdr.dll`
  (or `librtlsdr.dll`) and `libusb-1.0.dll` into the folder that holds
  `SDRScanner.exe` (or `run_scanner.bat`). It is used in place of the bundled
  one. Only the program's own folder is checked, never the current directory,
  so a stray DLL in Downloads can't be loaded by accident.
- **Linux:** install the rtl-sdr-blog build instead of the distribution's
  `librtlsdr`.

*Radio settings → Detect devices* lists the dongles the library sees, and
`SDRScanner.exe --self-test report.txt` (or `python -m sdrscanner --self-test`)
reports which librtlsdr was loaded.

## Quick start

**Without a dongle.** Generate a 60-second recording with six FM channels (some
with CTCSS) and one AM channel, plus a matching profile, and play it:

```bash
python -m sdrscanner.tools.gen_iq demo --seconds 60
```
```bash
python -m sdrscanner demo_profile.json --start
```

Any recording plays the same way: `python -m sdrscanner --iq capture.sigmf-meta`.

**With a dongle:**

1. **Radio → Radio settings:** choose the source, sample rate, gain and PPM
   correction (for HF, also direct sampling or an upconverter: see
   [SSB and HF](#ssb-and-hf)).
2. **Add channels:** *Channels → Add from preset…* (Ctrl+P) is the quickest
   start. See [Adding channels](#adding-channels) for the other ways.
3. Press **Start** (F5). If your channels span more than about 2 MHz, also press
   **⟳ Scan** (F6).
4. Hear something you haven't added yet? Click it on the spectrum.
5. To read pagers, aircraft messages or trunked calls, attach a
   [decoder](#decoders) to the channel.

The status bar shows the centre frequency, the usable span and any warning, for
example when channels don't fit in one tuning or sit on the DC spike.

![Screenshot: all 40 CB channels (AM) in the compact view](docs/screenshot-cb.png)

## Channels

### Adding channels

- **Add channel…** (Ctrl+N), or double-click the spectrum. Set the name,
  frequency, fine tune, mode (FM/AM/USB/LSB), bandwidth, squelch, hysteresis,
  hang time, tone squelch (CTCSS or DCS), de-emphasis, volume, pan, output
  device, priority, alert, recording, transmission hold, audio processing,
  decoders and channel lists.
- **Channels → Add from preset…** (Ctrl+P): see [Preset lists](#preset-lists).
- **Channels → Import CSV…** (Ctrl+I): see
  [Importing channels from CSV](#importing-channels-from-csv).
- From the **Search** tab: search a frequency range for activity, then turn what
  it finds into channels.
- From the spectrum: click to listen, then **Add as channel…**.

The **Channels** menu also enables or disables everything, sorts by frequency,
sets every squelch at once, and removes all channels; *File → Export channels to
CSV…* saves them.

### Channel lists

A channel list is a named group of channels: "Public safety", "Marine", "CB",
"Ham repeaters" and so on. A channel can be in any number of lists. Pick the
list to receive with **Monitor:** in the toolbar, Ctrl+1 … Ctrl+9, or Ctrl+`
for all channels.

- Only the channels in that list are received and shown. The dongle retunes for
  them, so switching from a 156 MHz marine list to a 27 MHz CB list just works.
- **Channels → Manage channel lists…** (Ctrl+L): new, rename, duplicate,
  delete, and tick the channels in each.
- Add channels to lists from a channel's right-click menu, the channel dialog or
  the bulk editor. **Channels → Add all enabled channels to list** adds every
  enabled channel at once.
- A preset or CSV import can put the new channels straight into a new list.
  Channels added while a list is active join it.
- Lists are saved in the profile and exported in the CSV `lists` column.

### Selecting, reordering and editing several channels

- **Select** by clicking a channel. Ctrl+click adds or removes one, Shift+click
  selects a range, Ctrl+A selects all.
- **Reorder** by dragging (the whole selection moves), with Alt+Up / Alt+Down,
  or from the right-click menu. The order is kept per profile and used by the
  timeline and CSV export. When a list is active, only its channels move.
- **Edit several at once:** Ctrl+E (or right-click → *Edit N channels
  together…*). Tick the settings to change, such as squelch (a fixed level or
  *noise floor + N dB*), tone squelch, bandwidth, mode, hold time, volume, pan,
  mute, record, priority, alert, output device or list membership. Only the
  ticked settings change, and FM-only settings skip AM channels.
- Right-click also offers duplicate, delete, *set squelch from noise floor*,
  temporary mute, lock-out, replay, *save the last 60 s as WAV*, decoders, and
  *use detected tone/code as tone squelch*.

### Priority, alerts and temporary mute

- **Priority** (★): while a priority channel is active, every other channel is
  turned down (*Radio settings → Priority and alerts*; default −15 dB, −60 dB is
  practically mute). With several dongles, this works across all of them.
- **Alert** (⚑): a desktop notification and/or the alert sound when the channel
  becomes active, at most once every 15 seconds per channel, and a line in the
  *Messages* tab. Alerts can also go out to other services: see
  [Remote control, alerts and streams](#remote-control-alerts-and-streams).
- **Temporary mute:** right-click → *Mute for* 5, 15 or 60 minutes. The M button
  shows `M⏱` until it ends by itself.
- **Lock-out:** right-click → *Lock out* (for good, or until the program
  closes) takes a channel out of reception and scanning.
- **Last heard:** each channel shows when it last had activity and how many
  transmissions it has had this session; hover for the total airtime.

### Squelch

- **Open level** (dBFS): the channel opens when its in-channel power reaches
  this level. **Auto** sets it 8 dB above the measured noise floor (the grey
  tick on the meter). Click Auto again, without moving the slider, to raise it
  1 dB per click; Shift+click lowers it 1 dB.
- **Hysteresis:** once open, the channel stays open until the signal drops this
  many dB below the open level, so it doesn't flap on weak signals.
- **Hang time:** how long the channel stays open after the signal goes, to
  bridge fades and pauses in speech.
- **CTCSS** (FM only): the channel only opens when its tone is present. The
  detected tone is shown for every FM channel either way, which helps you find
  out what a channel uses. A tone-squelched channel opens about 0.25–0.3 s
  after the carrier appears; its audio from key-up is kept meanwhile and played
  once the tone matches, so the first words aren't lost (*Radio settings → Keep
  the start of tone-squelched transmissions*).
- **DCS** (FM only): the channel only opens for its code. The detected code is
  shown (e.g. `♪ DCS 023N`) and logged. Polarity can be *Normal*, *Inverted* or
  *Either*. Several codes describe the same signal (023 = 340 = 766, and 023
  inverted = 047 normal), so either name works. It opens about 0.35–0.45 s
  after key-up, with the same kept start.
- **Transmission hold** (default 2 s): after the squelch closes, the recording
  and the log entry stay open this long. If the signal comes back, for example
  between the dots and dashes of a repeater's Morse ID, it continues the same
  file and log entry. 0 splits at every drop.

### SSB and HF

- **USB / LSB** channels receive single sideband. The bandwidth is the audio
  passband starting 300 Hz from the dial frequency: 2.4, 2.7 (default) or 3 kHz.
  The AGC evens out loud and weak stations and holds briefly between words.
  New SSB channels get a 1.5 s hang time, as SSB has no carrier between words.
- **Fine tune** (±5 kHz) shifts a channel without changing its frequency: the
  **Tune** box on an SSB channel, or the channel dialog for any mode. Turn it
  until voices sound natural; it doesn't interrupt the recording.
- **HF (below 24 MHz)** is outside the standard tuner's range. In *Radio
  settings → Tuner* use **direct sampling** (*Q branch* for the RTL-SDR Blog V3;
  *Automatic* switches it on only for tunings below 24 MHz, so HF and VHF can be
  scanned together) or an **upconverter offset** (e.g. 125 MHz for a Ham It Up;
  you keep entering the real frequencies). The RTL-SDR Blog V4 needs neither.
- **Bias tee** (*Radio → Bias tee*, or Radio settings) puts about 4.5 V on the
  antenna connector of RTL-SDR Blog dongles. It asks first, because a DC short
  can damage the dongle, and switches off when receiving stops.
- Presets: *SSB calling frequencies*, *CB SSB* (channels 36–40) and *HF marine
  distress and calling*. CSV and CHIRP files can use `USB`, `LSB` and a
  `fine_tune_hz` column.

### Click to listen

Click anywhere on the spectrum or waterfall to hear that frequency (or
right-click → *Listen at…*). A bar above the spectrum shows the frequency, the
level, the mode (guessed from the band: AM for airband and CB, LSB below 10 MHz,
USB up to 30 MHz, otherwise FM) and fine tune. **Add as channel…** keeps it;
**Stop** or Esc ends it. The squelch is open and nothing is logged or recorded.
While scanning, listening holds the scanner on the current set. With several
dongles, the one whose tuning covers the frequency is used.

### Audio

- **Master volume** (toolbar, Ctrl+Up / Ctrl+Down) and **mute all**
  (Ctrl+Shift+M) cover every channel of every dongle, and are saved in the
  profile.
- Each channel picks an **output device**; channels on the same device are
  mixed. **Pan** fades between left and right (at centre both sides play at full
  level). **Solo** mutes every channel that isn't soloed.
- **Audio processing** (channel dialog; defaults in Radio settings): noise
  reduction (audio and IF), automatic and manual notches, a 3-band equaliser,
  loudness levelling, a voice-only squelch and an impulse noise blanker.
- **Instant replay** (Ctrl+R) plays the last 30 seconds of the channel heard
  last; a channel's right-click menu replays that channel or saves its last
  60 s as a WAV file.

### Preset lists

| Preset | Channels | Mode | Fits in one tuning? |
|---|---|---|---|
| FRS (US/CA) | 22 | NFM 12.5 kHz | 1–7 + 15–22 together; 8–14 are 5 MHz higher (Scan covers both) |
| GMRS (US) | 22 | FM 25 kHz (8–14 narrow) | same split as FRS |
| MURS (US) | 5 | NFM / FM | spans 2.8 MHz: pick 151 or 154 MHz, or scan |
| CB (40 ch) | 40 | AM 8 kHz | yes (27 MHz; R820T/R828D tuners reach it) |
| NOAA Weather Radio | 7 | FM 25 kHz | yes |
| Marine VHF (US common) | 12 | FM 25 kHz | yes |
| 2 m amateur simplex (US) | 13 | FM 25 kHz | yes |
| PMR446 (Europe) | 16 | NFM 12.5 kHz | yes |
| Aviation (US common) | 11 | AM 8 kHz | yes; add your local tower and ATIS yourself |
| ACARS aircraft data link | 6 | AM 10 kHz, ACARS decoder attached | spans 2.6 MHz: scan |
| ADS-B aircraft (1090 MHz) | 1 | ADS-B decoder attached, muted | yes; needs 2 MS/s or more. With voice channels too, use an extra dongle |
| SSB calling (6 m – 70 cm) | 4 | USB 2.7 kHz | no: hundreds of MHz apart, scan |
| CB SSB (36–40) | 5 | LSB 2.7 kHz | yes |
| HF marine distress/calling | 6 | USB 2.7 kHz | needs direct sampling or an upconverter; spans 14 MHz, scan |

The picker plans the tuning for your current channels plus the selected ones and
marks each row *fits*, *outside capture band* or *already in your list* (with
scanning on: the scan set it joins). **Select only those that fit** keeps the
largest group that can be received at once.

### Importing channels from CSV

The first row is a header; columns can be in any order and only a frequency is
required. The delimiter can be `,`, `;` or tab; decimal commas (`462,5625`),
UTF-8 and Windows-1252 work. Lines starting with `#` are ignored.

```csv
name,frequency_mhz,mode,bandwidth_khz,squelch_db,ctcss_hz,volume_pct,pan_pct,enabled
Dispatch,460.1250,FM,12.5,-55,100.0,100,-50,yes
Tower,118.300,AM,8,-60,,120,50,yes
CB 19,27.185,AM,,,,,,yes
```

| Column (aliases) | Meaning |
|---|---|
| `frequency` / `frequency_mhz` / `freq` / `rx_frequency` | Required. Units in the header or the cell (`146.52`, `146.52 MHz`, `27185k`, `146520000 Hz`); plain numbers ≤ 6000 are MHz |
| `name` / `label` / `alpha_tag` | Defaults to the frequency |
| `mode` | `FM`/`NFM`, `AM`, `USB` or `LSB`. WFM and digital modes are rejected |
| `bandwidth` / `bandwidth_khz` / `bw` | Defaults: FM 12.5 kHz, AM 8 kHz, SSB 2.7 kHz |
| `squelch_db`, `hysteresis_db`, `hang_time_s`, `hold_time_s` | dBFS, dB, seconds, seconds |
| `ctcss_hz` / `tone` / `pl` | A standard tone in Hz, or `off` (FM only) |
| `dcs` / `dtcs` / `dpl` | A DCS code such as `023`, `D023N`, `754I` (FM only; wins over CTCSS) |
| `dcs_polarity` | `N`, `I` (or `R`) or `either`; overrides a suffix on the code |
| `fine_tune_hz` | ±5000 |
| `priority`, `alert`, `enabled`, `record` | yes/no, true/false, 1/0 |
| `lists` | Channel lists, separated by `\|` (e.g. `Local\|Repeaters`) |
| `deemphasis_us` | `750` (default) or `0`/`off` |
| `volume_pct`, `pan_pct` | 0–200 %; −100 (left) … +100 (right) |
| `audio_device`, `color` | The output device's name as in the channel dialog; `#rrggbb` |
| `decoders` / `decoder` / `plugins` | Decoder plugins by id, separated by `\|` (e.g. `pocsag` or `cw\|dmr`) |

**CHIRP exports** are recognised automatically: `Frequency` is the receive
frequency, `Mode` FM = 25 kHz and NFM = 12.5 kHz, `Tone` = TSQL uses `cToneFreq`
as tone squelch, `Tone` = DTCS uses `DtcsCode` (receive polarity from the second
letter of `DtcsPolarity`), cross mode uses the receive half of `CrossMode`, plain
`Tone` (transmit only) falls back to carrier squelch, and `Skip` = S imports the
channel disabled. Rows that can't be used are listed with the reason. *File →
Export channels to CSV…* writes the same format, so lists round-trip through a
spreadsheet.

## Tuning and scanning

### How the centre frequency is chosen

The usable part of a capture is about 85 % of the sample rate (about 2.04 MHz at
2.4 MS/s); the tuner's filter rolls off beyond that. The dongle also has a spike
of LO leakage exactly at the tuned frequency. With *automatic centre* on (the
default), the scanner picks the centre that keeps every enabled channel inside
the usable span and at least 15 kHz away from the DC spike, staying close to the
middle of the channels otherwise.

If the channels span more than one tuning, it covers the largest group that
fits, marks the rest *out of band* and warns; turn on scanning (F6) to cover them
all. Adding, moving or enabling channels while running retunes automatically.
For IQ file playback, the centre is fixed by the recording.

### Scanning between sets of channels

![Screenshot: scanning four sets of channels (2 m, NOAA, FRS 1–7 and FRS 8–14), stopped on an active channel](docs/screenshot-scan.png)

To monitor channels further apart than one tuning, for example a 2 m repeater,
NOAA weather and FRS, press **⟳ Scan** (F6).

- The monitored channels are split into **sets** that each fit one tuning.
  Channels close together share a set and are still received at the same time.
  The status bar shows the sets (hover to see which channels are in each).
- The dongle tunes to one set at a time. While nothing is heard, it moves on
  after the **Speed** time (*seconds per set*). When a channel opens, it stays;
  after the transmission ends, it waits the **Dwell** time for a reply. Both can
  be changed while it runs.
- **⏸ Hold** (F7) stays on the current set; **⏭ Next** (F8) and **⏮ Previous**
  (Shift+F8) move by hand.
- Channels with tone squelch are checked within about 0.3 s (CTCSS) or 0.45 s
  (DCS) of arriving. A carrier with the wrong tone or code is left at once, and
  remembered, so later passes don't wait for it again.
- **Priority checks:** every few seconds (default 2 s) the scanner briefly
  looks at the sets holding priority channels, even while it stays on a busy
  set, and goes back if nothing is there; the interrupted transmission carries
  on in the same recording.
- *Radio settings → Scanning* also has *Leave a busy set after* (so a channel
  that never stops can't stall the scan) and the retune settle time.
- Each set keeps its own waterfall, average and zoom.
- **Lock-outs** (for good, or until restart) skip channels; **scan weighting**
  checks some channels only every Nth pass or gives them their own dwell; a
  **schedule** (*Radio → Schedule…*) starts and stops receiving, switches lists
  or turns scanning on and off at set times of day.

A transmission on another set is only heard once the scanner gets there: a quiet
cycle takes *sets × time per set*, so fewer, wider sets (a higher sample rate) and
a shorter time per set miss fewer starts. Sets the tuner can't reach are skipped
with a message, and IQ file playback can't be scanned.

### Calibration and clean-up

- **Radio → Calibrate frequency…** measures your dongle's PPM error against a
  known carrier.
- DC-spike and IQ-imbalance correction (Radio settings), and **Radio → Spurs
  (birdies)…** notches the dongle's own spurious signals.

## Several dongles

Add more receivers in **Radio → Receivers → Extra receivers…**. Channels are
shared out by frequency: each one is received by the dongle whose tuning covers
it. An extra receiver can instead **follow trunked voice calls** (for
[P25 trunking](#p25-trunking) and DMR Tier III).

- **Radio → Receivers** turns each extra receiver on or off with one click (it
  keeps its settings), or all of them at once.
- **Make main receiver** swaps a dongle with the main one. The main one gets the
  channel list and scanning; an extra one keeps its role.
- **View → Spectrum shows / Waterfall shows** pick the receiver each displays;
  they may differ.
- Every setting works on every dongle: solo, priority, mute, master volume,
  replay, streams, the web API, and the per-dongle options (bias tee, direct
  sampling, upconverter, DC spike and IQ correction).

## Decoders

A decoder turns what a channel receives into text, in its own tab. These come
with the program:

| Decoder | Use it on | What you get |
|---|---|---|
| [POCSAG](#pocsag-pagers) | FM, paging frequencies | Pager messages at 512, 1200 and 2400 baud with strong error correction; CSV; alerts |
| FLEX paging | FM | FLEX transmissions found (sync, speed, frame information); contents not decoded yet |
| [Morse (CW)](#morse-code-cw) | any mode | Morse text; finds the pitch and speed by itself |
| [DMR](#dmr) | FM 12.5 kHz | Calls with talkgroup, radio ID, slot, talker alias; encrypted calls flagged; the digital buzz silenced |
| [P25 trunking](#p25-trunking) | a P25 control channel | System, sites and every grant; a call log and CSV; follows calls on a spare dongle |
| [NXDN](#nxdn) | FM 6.25 kHz (NXDN48, NEXEDGE 4800) or 12.5 kHz (NXDN96) | Type-C trunked and conventional calls: talkgroup, unit ID, encryption; follows calls; voice through DSD-FME |
| P25 / NXDN / dPMR | FM | Identifies the mode; P25 NAC and frame types |
| TETRA / VDL2 identifier | FM, AM | Recognises TETRA and VDL Mode 2 carriers |
| [ACARS](#acars) | AM 10 kHz, 131.550 / 131.725 MHz | Aircraft data-link messages, CRC-checked |
| ADS-B (aircraft) | 1090 MHz, 2 MS/s or more | Aircraft identity, altitude, position, speed; on the Map |
| AIS (ships) | FM 25 kHz, 161.975 / 162.025 MHz | Ship positions, names, call signs, destinations; on the Map |
| APRS | FM, 144.390 / 144.800 MHz | Positions (also compressed and Mic-E), status, messages, objects; on the Map |
| DSC (marine) | FM channel 70, or USB on HF | DSC calls; distress calls alert and appear on the Map |
| [ATIS](#atis) | FM, inland-waterway VHF | The 10-digit transmitter identity and its country |
| RDS (FM broadcast) | FM broadcast stations | Station name, radio text, programme type, PI code |
| DTMF / 5-tone / SELCAL | any mode | DTMF digits, ZVEI1 / CCIR / EEA calls, aviation SELCAL; alerts |
| ISM OOK analyzer | AM/FM, 433 / 868 / 915 MHz | Sensors and remotes: coding, timing, bits as hex |
| [Signal / SNR](#signal--snr) | any mode | A live signal and signal-to-noise gauge |
| Signal average | any mode | Average level over a period, with peak, minimum and best-so-far; an aiming tone |
| [Transcription](#transcription) | FM, AM, SSB | Speech to text, searchable, with keyword alerts |

Each decoder is a [plugin](#writing-plugins) in its own folder of `plugins/`,
with its own README (settings and details) and tests.

- **Attach a decoder** in the channel's settings (*Decoders*), or right-click a
  channel → *Decoders* (select several channels first to attach it to all).
  The channel shows its decoders (`⌁ POCSAG`).
- **Results** appear in the decoder's tab, newest first, with a filter box,
  *Clear* and *Export CSV…*. Rows that raised an alert are highlighted.
  Characters a decoder isn't sure of are underlined with a red wavy line.
  Right-click the column titles to choose the columns (the choice is kept).
- **Alerts** follow the channel alert options: a notification, a sound, a line in
  *Messages*, and any alert services you set up.
- **Plugins → Plugins…** turns decoders on and off and opens their settings,
  which are kept for your user account, never in profiles: a shared profile can
  attach a decoder to a channel, but can't change what it does.
- Each decoder runs on its own thread, so a slow one can't hold up the audio. If
  one can't keep up, it skips blocks, and *Plugins…* says how many.

Nothing is ever decrypted. dPMR, TETRA and VDL2 are identified, not
decoded (NXDN is decoded by *NXDN*); FLEX page contents and specific ISM sensor formats aren't decoded yet;
DMR Capacity Plus is recognised but not followed. Voice in DMR and P25 uses
proprietary codecs, so it is played through a decoder program you install
yourself.

### POCSAG pagers

![Screenshot: the POCSAG tab - pages received through fades, the damaged parts underlined](docs/screenshot-pocsag.png)

Decodes POCSAG pager messages at 512, 1200 and 2400 baud at once, in either
polarity. Put an FM channel on the paging frequency and attach *POCSAG*. Each
message shows its time, channel, capcode, function, type (numeric, alphanumeric
or tone only), speed, quality (*good*, *fixed N* bits, or *damaged*) and text.

How it gets weak and damaged pages through:

- **Bit timing and soft bits.** A timing loop follows the transmitter's bit clock
  (and its error), each bit is averaged over its whole length, and every bit gets
  a reliability, lowered when the signal within the bit is noisy (a fade).
- **Errors and erasures.** POCSAG code words (BCH plus a parity bit) have a
  minimum distance of 6, so they can correct 2 wrong bits, or fill in up to 5
  unknown ones, or 1 wrong and 3 unknown. Unreliable bits are treated as unknown
  instead of guessed, and a code word is only trusted when it is the only one
  that close (Forney's generalized distance).
- **What's known about the signal.** Sync words come every 544 bits: one too
  damaged to recognise is assumed to be where it should be. A word near the idle
  code word is idle, so a page ends cleanly. When several readings are possible,
  the one that is valid text wins.
- **Bit slips** are found by the number of corrections the words need and by
  where the next sync word turns up, and the batch is read again.
- **Pages never mix.** A damaged word doesn't split a message or join the next
  page's text onto it. A message whose address was lost is still shown, with its
  capcode as `???????`.

Characters it still isn't sure of are **underlined**, and a page with any is
marked *damaged*; a message whose start or end was lost begins or ends with an
underlined `…`. If the pager is received well off the channel's centre,
*Messages* says how far and which fine tune to set (a 12.5 kHz channel holds up
to about ±900 Hz off).

On a modelled channel (`tests/bench_pocsag.py`) it decodes every page from about
6 dB signal-to-noise ratio at all three speeds, and through 40 ms fades it
underlines the damage rather than showing wrong text.

| Setting | |
|---|---|
| Decode | *All the time* (default: catches weak pagers that never open the squelch), *while a signal is above the squelch level*, or *while the squelch is open* |
| Decode 512 / 1200 / 2400 baud | Turn off speeds not used where you listen |
| Error correction | *Best*: soft decisions and erasures, doubtful characters underlined. *Strict*: the standard 2-bit correction; damaged parts shown as `?` |
| Messages with damaged parts | Show them (underlined) or hide them |
| Message format | *Automatic* (function 0 numeric, the others alphanumeric), or always numeric, or always alphanumeric |
| Character set | ASCII, or the German, Swedish/Finnish or Danish/Norwegian letters some pagers send in place of `[ \ ] { \| } ~` |
| Show tone-only pages | Pages without a message |
| Only show capcodes, Hide capcodes | Capcodes or ranges, e.g. `1234567, 2000000-2000999` |
| Hide repeats within (seconds) | The same message to the same capcode is shown once; a clean repeat replaces a damaged first copy |
| Alert on capcodes, Alert on keywords | Capcodes or ranges; words or phrases (any case, optionally whole words only) |
| Save messages to CSV | One file per day, `pocsag_YYYY-MM-DD.csv`, in the *CSV folder* (empty: `<recordings folder>/pocsag`) |

### Morse code (CW)

Decodes Morse code on any channel: CW on USB/LSB, AM beacons, and the Morse IDs
of FM repeaters. It finds the tone's pitch (300–1500 Hz) and follows the sending
speed (5–60 WPM) by itself; a pause of 3 s starts a new line.

- *Tone pitch* fixes the pitch instead of searching (0 = search).
- *Starting speed* is where the speed tracking starts. A message of only dots or
  only dashes (`EEE`, `TTT`, `555`) has no timing to compare, so it's read at
  this speed.
- *Decode while there is no signal above the squelch* is for weak CW on an SSB
  channel with the squelch set above it.

It was tested with machine-sent Morse; hand-sent Morse with uneven timing may
decode less well, and a signal buried in noise turns into random letters.

### DMR

Decodes DMR (Tier II), the digital mode of many amateur and business repeaters.
Use an FM channel (12.5 kHz) on the repeater's output or a simplex frequency,
and attach *DMR*. Repeater and direct-mode (simplex) calls are followed.

- **Calls** are listed as they happen: time slot, colour code, group or private
  call, talkgroup, the caller's radio ID, the **talker alias** (the operator's
  name or call sign, when the radio sends it) and the duration.
- **Encrypted calls are flagged**, never decrypted.
- **Alerts** on talkgroups or radio IDs, e.g. `91, 3100, 3101000-3101999`.
- **The digital buzz is silenced** while DMR is received, so it doesn't drown
  out your other channels.
- **DMR Tier III** voice grants can be followed on temporary channels (decoder
  settings: follow, and a channel plan). Short-data messages, GPS positions and
  Capacity Plus aren't decoded.

**Voice** is coded with AMBE+2, a proprietary codec, so it isn't included. If
you have a decoder program that reads 48 kHz 16-bit mono FM discriminator audio
on its standard input and writes 16-bit audio to its standard output, enter its
command line under *Voice decoder command*, with its output sample rate and
channel count. It is run directly (no shell), one copy per DMR channel (up to
4), and its audio plays through the channel's volume, pan and device. Builds of
DSD that use standard input and output may work, e.g. dsd-neo with `-i -` and
`-o -` ([dsd-neo options](https://github.com/arancormonk/dsd-neo/blob/main/docs/cli.md));
this hasn't been tested here. Only enter programs you trust: the command is kept
in your own settings and never comes from a profile.

### P25 trunking

Decodes a **P25 control channel** and follows its calls: Phase 1 and Phase 2
systems (Phase 2 voice is TDMA; its control channels are Phase 1), on C4FM, CQPSK
and **simulcast (LSM)** transmitters. The receiver measures the phase change of
each symbol instead of using an FM discriminator, so the amplitude dips of
simulcast don't upset it.

From the control channel it decodes the band plans, the system (WACN, system
ID), the RFSS and site, adjacent sites, Motorola patches, and every voice grant:
group and private calls with talkgroup, radio ID, frequency, TDMA slot, and the
**encrypted** and **emergency** flags. The link control on voice channels is
decoded too.

- **Calls** are listed in the plugin's tab (time, site, talkgroup and its name,
  radio ID, frequency, slot, flags, status, duration). *Write a CSV call log*
  (on by default) appends each call to `p25-calls-YYYY-MM-DD.csv` in the *p25*
  folder of the recordings folder, or a folder you choose.
- **Following calls.** Each call is received on its voice channel as a temporary
  channel: by a dongle that already covers it, or one set to *follow trunked
  voice calls*. A typical set-up uses two dongles, the main one on the control
  channel and the second following calls. With more calls than voice receivers,
  the talkgroup list decides (1 = highest priority); locked-out talkgroups are
  never followed. On Phase 2 both slots are received and you hear only the call
  you want.
- **Talkgroups, sites and systems** are tabs in the decoder's settings
  (*Plugins → Plugins… → P25 trunking → Settings…*):
  - *Talkgroups*: named lists of talkgroups (names, tags, priority, record,
    alert, lock-out, receiver, output device), pasted from RadioReference or
    imported from CSV. Select several (Ctrl or Shift) and press *Edit selected…*
    to change them together: only the settings you tick change. *Export CSV…*
    saves a list (it imports back as it was).
  - *Sites*: named lists of sites, pasted from RadioReference, edited one at a
    time or several together, and exported as CSV.
  - *Systems*: a **system configuration** for each system you listen to, picking
    one talkgroup list and one site list; tick the ones in use. Each control
    channel belongs to the configuration whose sites have its frequency or
    system ID, so with two systems (say TACN and a city system) each call gets
    its own system's names, priorities and lock-outs, and new talkgroups heard
    are added to the right list.
  - *Following*: how followed calls are received (squelch, calls at once, hang
    time, what to do with talkgroups not in the list). Shared by every
    trunking decoder.
- **Voice** uses the IMBE and AMBE+2 codecs, which are proprietary and not
  included: set **DSD-FME program** to your own `dsd-fme` executable. One copy
  runs per followed channel (up to 6). The plugin sends it the recovered symbols
  over a local TCP connection (`-i tcp:127.0.0.1:<port>`) and gets the voice back
  over local UDP (`-o udp:127.0.0.1:<port>`), with `-f1` for Phase 1 or `-f2` plus
  the system's WACN / system ID / NAC for Phase 2 (to undo the TDMA scrambling,
  which is not encryption). Without a decoder program, calls are logged and
  followed but silent.
- **Encrypted calls** can't be heard and nothing is ever decrypted. Choose
  *Mute* (followed and logged, no audio) or *Ignore* (logged only, not followed,
  which keeps your voice receiver for calls you can hear).
- **Advanced mode** (a setting of the decoder) gathers all the other metadata the
  system sends in the clear, each kind behind its own tick box: talkgroup
  affiliations; registrations and deregistrations; status updates, short
  messages, call alerts, radio checks, inhibits and monitoring; data channel and
  phone call grants; acknowledged, queued and denied requests (with the reason);
  and system information: the system's clock and time zone, services, this and
  adjacent sites, control and data channels, band plans, patches and the
  station's call sign. Calls get priority, service option, channel, system and
  NAC columns, and on Phase 1 voice channels the encryption algorithm and key ID
  (for example `AES-256 (0x84), key 0x1234`; experimental, shown only). Each
  activity is one row, counted when it repeats, and with the CSV call log on it
  also goes to a daily `p25-events-YYYY-MM-DD.csv`. Not decoded: Phase 2 voice
  channels' signalling and talker aliases. Details:
  [plugins/p25/README.md](plugins/p25/README.md#advanced-mode).

**Set-up, step by step** (any P25 system, e.g. TACN in Tennessee):

1. Open *Plugins → Plugins…* → *P25 trunking* → *Settings…*.
2. On the system's RadioReference page, copy the **talkgroup** table (with its
   header row) and paste it in the *Talkgroups* tab (*Paste from
   RadioReference…*). Set priorities and lock out what you don't want (*Lock out
   encrypted* does the encrypted ones in one click; *Edit selected…* changes
   several at once).
3. Copy the **site** table and paste it in the *Sites* tab, with the system's
   name and ID. Select your nearest site and press *Add control channels*: a
   channel is added for each control channel, decoded by *P25 trunking*.
4. The *Systems* tab now has a system configuration using both lists. For a
   second system, press *New system…* and paste its talkgroups and sites into
   the new lists it makes.
5. In the *Settings* tab, set the DSD-FME program and how encrypted calls are
   handled. Press OK.
6. *Radio → Receivers → Extra receivers… → Add*, *Use for: Follow trunked voice
   calls*.
7. Start. The top of the *P25 trunking* tab shows the system and site once the
   control channel is decoded (and what is missing, such as the DSD-FME
   program), and the calls are listed below it.

If nothing decodes, try *Control channel modulation*, check the frequency and
PPM correction, and give the control channel a strong signal. The decoder was
checked on off-air TACN recordings (simulcast CQPSK) and synthetic control
channels; DSD-FME itself couldn't be run in testing, so the voice path was
tested against a stand-in program.

### NXDN

Decodes **NXDN**, the digital mode of Kenwood NEXEDGE and Icom IDAS radios, in both
widths: **NXDN48** (2400 symbols/s on 6.25 kHz channels, which Kenwood calls
NEXEDGE 4800) and **NXDN96** (4800 symbols/s, 12.5 kHz). It is modelled on
*P25 trunking* and works the same way:

- Put an FM channel (6.25 or 12.5 kHz) on a **Type-C trunking control channel** or
  on a **conventional** NXDN channel and attach *NXDN*. It finds the symbol rate
  and the kind of channel by itself. The top of the *NXDN* tab shows what each
  channel is (e.g. *NXDN48 control channel*), its system, site and RAN, the
  channel plan it uses, and what is missing: channels not in the plan, no
  DSD-FME program.
- **Calls** are listed with the talkgroup (or the unit called), the calling unit's
  ID, the channel and frequency, emergency and encryption (scrambler, DES or AES,
  and the key ID), in its tab and a daily `nxdn-calls-YYYY-MM-DD.csv`.
- **Following calls.** Type-C control channels send channel numbers, so each
  site needs its **channel plan**. In the decoder's settings (*Plugins →
  Plugins… → NXDN → Settings…*), *Channel plans* tab, press *Paste from
  RadioReference…* and paste a site's frequencies as copied from its system page,
  for example `453.400c 452.4375 453.125 453.475 …` (tab separated is fine): they
  are numbered 1, 2, 3… in the order given, and the `c` marks the control
  channel. A whole site table works too, and numbered channels can be typed
  (`1=451.0125, 2=451.0250` or `1-40=451.0125/6.25`). **Check the numbers:**
  RadioReference doesn't list NXDN channel numbers, and systems use their own
  (one off-air control channel calls itself channel 60). The top of the *NXDN*
  tab shows the number the control channel gives itself and warns when the plan
  numbers its frequency differently; double-click a site to change the numbers.
  *Add control channels* adds a channel for the selected sites' control channels. Calls are then followed like P25 calls: on a dongle that
  covers the frequency, or on an extra one set to *follow trunked voice calls*.
- **Talkgroups and systems** work as for P25: talkgroup lists in the *Talkgroups*
  tab (paste, import, edit several at once, export CSV), and a *Systems* tab
  that pairs a talkgroup list with a list of channel plans, one configuration per
  system. Each control channel uses the plan of the site it belongs to.
- **Voice** goes through your own **DSD-FME** (`-fi` for NXDN48, `-fn` for NXDN96),
  on followed calls and on conventional channels, where it replaces the digital
  noise. **Encrypted calls** are muted or ignored, never decrypted.
- **Advanced mode** adds priority, channel, RAN, system and encryption columns, and
  site, service, control channel, adjacent site, registration and disconnect rows.

The control channel decoding was checked on an off-air NEXEDGE 4800 control
channel recording (system and site, RAN, service and site information); traffic
channels and NXDN96 have been tested with synthetic signals only so far. If frames
are found but nothing decodes, the tab (and *Messages*) say so and ask for a short
IQ recording (*Radio → Record IQ*). Details:
[plugins/nxdn/README.md](plugins/nxdn/README.md).

### ACARS

Decodes **ACARS** (ARINC 618), the short text messages airliners and ground
stations exchange on the VHF airband: positions, ETAs, gate and fuel reports,
weather. Add the *ACARS aircraft data link* preset, or put an AM channel on
131.550 MHz (131.725 in Europe) and attach *ACARS*. Use a **10 kHz** filter:
aircraft can be a couple of kHz off frequency.

- Each block shows its direction (*Down* from the aircraft, *Up* from the
  ground), registration, flight, label (common ones named), block id, message
  number and text.
- Every block's CRC is checked; up to **two bit errors are corrected**, and only
  when the result also has good parity everywhere, so a guess is never shown.
  Blocks that still fail are hidden, or shown underlined if you choose.
- Retransmissions collapse into one row with a count. Filters for aircraft,
  flights and labels; alerts on aircraft, flights or words; an optional CSV log.

It was tested on synthetic transmissions, including through the program's own
AM receiver (reliable from about 15 dB carrier-to-noise), not yet on off-air
recordings. VDL Mode 2 (the newer 136 MHz digital link) is a different system.

### ATIS

Decodes **ATIS** (Automatic Transmitter Identification System, ETSI EN 300
698-1): the 10-digit identity a radio sends when keyed, on European
inland-waterway and some marine VHF channels. Put an FM channel on the frequency
and attach *ATIS*. Each burst shows the identity, the 3-digit **MID** (country
prefix) and the country; a telegram that fails its check has its doubtful digits
underlined (or is hidden). Repeats collapse into one row; there is an optional
CSV log and a MID filter. Validated on synthetic signals (clean to about 4 dB
SNR and ±200 Hz of mistuning).

### Signal / SNR

A live gauge for each channel it's attached to: the signal strength (dBFS) and
the signal-to-noise ratio, as a bar with a peak-hold marker. The noise floor is
learned from the quiet moments between transmissions. For aiming antennas over
a longer period, *Signal average* gives the average, peak, minimum and best level
over a period you choose, with an optional tone that rises as the signal gets
stronger.

### Transcription

Turns each voice transmission into text, searchable in the *Transcription* tab,
with alerts on spoken keywords (*mayday*, *fire*, a street name…). It uses
**Vosk**, an offline speech recogniser that comes with the program, so nothing
you hear leaves your computer. Vosk needs a **speech model** for your language:

1. *Plugins → Plugins…*, select **Transcription**, press **Settings…**.
2. Press **Download model…** next to *Vosk model*. The list comes from
   [alphacephei.com](https://alphacephei.com/vosk/models), the makers of Vosk,
   opened on your computer's language. Small models (about 40–80 MB) are quick
   and work on any computer; *Show large models* lists the bigger, more accurate
   ones, which need several GB of memory.
3. Pick one and press **Download**. It is checked against the list's MD5 sum,
   unpacked into the plugin's folder (`_internal\plugins\transcribe\models\` in
   the Windows program), and filled in. Press **OK**, then attach *Transcription*
   to the channels you want transcribed.

Already have a model? Unzip it anywhere and choose its folder with **Browse…**.
If the program's folder can't be written, models go to a per-user folder instead
(on Windows `%LOCALAPPDATA%\SDRScanner\transcribe-models\`). Running from source
with faster-whisper installed, the plugin can use that instead (*Recogniser*).

Radio audio is narrowband and often noisy, so transcripts are a search aid, not
a record: words are missed and misheard, more so on weak signals. Details:
[plugins/transcribe/README.md](plugins/transcribe/README.md).

## Recordings, logs and data

- **Recordings:** with recording on for a channel (its **REC** button), each
  transmission is saved as a file named `YYYYmmdd_HHMMSS_<channel>_<MHz>`, in
  `~/SDRScanner/recordings/` or a folder you choose. WAV by default; FLAC, Ogg or Opus in *File → Preferences →
  Recording & replay*. Per channel (in its dialog): pre-roll and post-roll, and
  keeping a recording only if a tone was decoded or a decoder found something.
- **Storage limit:** under the recordings folder in *Radio → Radio settings*
  (and in the preferences, which can also delete recordings older than a number
  of days). Past the limit, the oldest recordings are deleted, checked every few
  minutes and whenever a recording takes the folder over. Only recordings this
  program made, directly in the folder and at least two minutes old, are ever
  deleted.
- **IQ recording** of the whole capture (SigMF `cu8`, about 4.8 MB/s at
  2.4 MS/s), for playing back later.
- **Activity log:** every transmission with its start, channel, frequency,
  mode, duration, peak level, tone or code, and recording. Its player plays the
  selected recording (▶ or double-click) or carries on *one after another*, with
  pause, stop, ⏮ / ⏭ and *Mute live audio*; *File → Export activity log (CSV)*
  saves it.
- **Activity timeline:** when each channel was active, at a glance.
- **Statistics:** an activity and decode database with the busiest hours, per
  channel and per talkgroup.
- **Map:** everything that reports a position (aircraft, ships, APRS stations,
  distress calls). Map tiles from OpenStreetMap are only loaded if you turn them
  on. Aircraft, ships and call signs get their country from tables built into the
  program, without going online.

## Look and feel

The **View** menu:

| View menu | What it does |
|---|---|
| Theme | The design of the whole program: colours, shapes and fonts of every control, the spectrum, waterfall, meters and timeline. **Original** (the classic look), **Logbook** (a ruled paper logbook with typewritten readouts; a blueprint page in the dark), **Workbench** (test-bench instruments: putty panels, key-cap buttons, instrument orange), **Chart Room** (a nautical chart with water tints and chart magenta; a dimmed night chart in the dark), **Signal Box** (railway signalling: hard edges, bold rules, signal colours), **Bakelite** (a vintage wireless set: cream dial, walnut, brass and round knobs) |
| Appearance | **Light**, **Dark** or **High contrast**, for whichever theme is chosen. High contrast uses black, white and strong colours (the theme's fonts stay) |
| Fonts… | A font and size for each kind of text: the interface, channel names, numbers and readouts, and logs and decoder text. The fonts the themes use come with the program and are listed first |
| Text size, Language | Bigger or smaller text everywhere; the interface language |
| Layout | Spectrum above the channels, or beside them (for wide screens) |
| Show spectrum / waterfall / channel panel / toolbars / status bar | Hide what you don't need |
| Spectrum shows / Waterfall shows | Which receiver each displays (with several dongles) |
| Streamlined view (Ctrl+M) | Hides the menu bar, toolbars and panel tabs for a clean second-monitor display; Ctrl+M or right-click the spectrum brings them back |
| Compact channel strips | One line per channel, for long lists |
| Channel labels | Names on the spectrum for all channels, active ones only, or none |
| Waterfall colours | The theme's own, inferno, magma, plasma, viridis, cividis, turbo, grayscale |
| Peak hold, Zoom to channels (Ctrl+=), Show full band (Ctrl+0) | The mouse wheel zooms and dragging pans too |
| Pop out current panel | A panel in a window of its own |
| Save spectrum & waterfall image… | A picture of what's on screen |
| Window mode | **Normal**, **Borderless** (Ctrl+B) or **Full screen** (F11; Esc leaves). A borderless window moves by dragging the menu bar, or Alt+dragging anywhere |
| Always on top | Keep the scanner above other windows |
| Display settings… | FFT size, spectrum averaging, waterfall speed, automatic or fixed levels |

View settings are saved per user (`view.json`), separately from channel
profiles, so sharing a profile doesn't change anyone's layout.

## Remote control, alerts and streams

All of these are in **File → Preferences**, kept in your own settings (never in
a profile), and off until you turn them on.

- **Web UI and API** (*Web & data*): a local web page and a REST/WebSocket API
  to see and control the scanner. It listens on this computer only unless you
  allow others, and every request needs the access token. Prometheus `/metrics`
  too.
- **Headless mode:** `SDRScanner --headless` (or `python -m sdrscanner
  --headless`) runs without a window, controlled from the web UI. The address and
  token are printed and written to `headless.txt` in the settings folder.
  `--port` sets the port (default 8765); `--allow-remote` accepts other computers
  (the token is still required).
- **Alerts out** (*Alerts*): MQTT, webhooks, Telegram and e-mail, besides the
  desktop notification and sound.
- **Streams** (*Streaming*): channels' audio to UDP, RTP or an Icecast server.

**Update check.** At start-up the program asks GitHub's public release list
whether there is a newer version: one plain request, with nothing about you or
your computer, and nothing is downloaded. Turn it off in *View → Display
settings…*; *Help → Check for updates…* checks by hand.

**rtl_tcp:** run `rtl_tcp -a 0.0.0.0 -s 2400000` on the computer with the dongle,
choose *rtl_tcp server* in Radio settings and enter its address. Gain, PPM and
retuning work over the network. It carries 4.8 MB/s at 2.4 MS/s (use a wired link
or a lower sample rate), and has no authentication or encryption, so only use it
on a network you trust.

## Files and folders

| What | Where |
|---|---|
| Profiles (channels, lists, radio settings) | Any `.json` (*File → Save profile*). The last session: `%APPDATA%\SDRScanner\last_profile.json` (Windows), `~/.config/SDRScanner/` (Linux), `~/Library/Application Support/SDRScanner/` (macOS) |
| Your settings | Next to `last_profile.json`: `view.json` (the look), `prefs.json` (network features, readable only by you), `plugins.json` (which plugins are on, and their settings) |
| Recordings | `~/SDRScanner/recordings/` (configurable): per-transmission audio, IQ recordings, and decoders' files (e.g. `pocsag/`, `p25/`) |
| Bug reports | `~/SDRScanner/bug-reports/` (*Help → Report a bug…*) |
| Channel lists | CSV (*File → Import / Export channels*) |
| Your plugins | `plugins` next to `last_profile.json` (*Plugins → Open plugin folder*), a `plugins` folder next to the program, and `SDRSCANNER_PLUGIN_PATH` |
| Speech models | The transcription plugin's `models/` folder, or `%LOCALAPPDATA%\SDRScanner\transcribe-models\` |

**IQ playback** formats: SigMF (`cu8`, `ci8`, `ci16_le`, `cf32_le`); WAV IQ from
SDR#, SDR++ and HDSDR (centre frequency read from the `…_146520000Hz_…` file
name); raw `.cu8`/`.bin` (rtl_sdr), `.cs8`, `.cs16`, `.cf32`/`.cfile` (enter the
centre frequency and sample rate if the file name doesn't have them).

## Keyboard shortcuts

| Keys | |
|---|---|
| F5 | Start / stop |
| F6 · F7 · F8 / Shift+F8 | Scan on/off · hold · next / previous set |
| Ctrl+N · Ctrl+P · Ctrl+I | Add a channel · from a preset · from CSV |
| Ctrl+O / Ctrl+S | Open / save profile |
| Ctrl+L · Ctrl+1…9 · Ctrl+` | Channel lists · monitor list 1…9 · all channels |
| Ctrl+A · Ctrl+E · Alt+Up/Down · Del | Select all · edit the selected together · move · delete |
| Ctrl+Up / Ctrl+Down · Ctrl+Shift+M | Master volume · mute all |
| Ctrl+R | Replay the last 30 seconds |
| Click / double-click / right-click the spectrum | Listen (Esc stops) / add a channel / more |
| Shift+click Auto | Lower the squelch 1 dB |
| Ctrl+M · Ctrl+B · F11 | Streamlined view · borderless · full screen |
| Ctrl+= · Ctrl+0 | Zoom to channels · full band |
| Alt+drag | Move a borderless window |
| Ctrl+Shift+B | Report a bug |

The same list is under *Help → Keyboard shortcuts*.

---

## Writing plugins

Every decoder is a plugin, and you can add your own: a Python file (or folder)
in a plugin folder adds a feature without changing the program.

**The plugins that come with the program** are folders in the program's
`plugins/` folder (`plugins/p25`, `plugins/pocsag`, …): one self-contained
project each, with its code, its own `README.md` and its own `tests/`, ready to
be its own git repository. They are on by default; *Plugins → Plugins… →
Reload* loads a plugin's files again after you edit them, and `python -m pytest
plugins/p25` runs one plugin's tests. (In the Windows download they are in
`_internal\plugins\`.)

**Your own plugins** go in a plugin folder. *Plugins → Open plugin folder* opens
the per-user one:

- Windows: `%APPDATA%\SDRScanner\plugins\`
- Linux: `~/.config/SDRScanner/plugins/`
- macOS: `~/Library/Application Support/SDRScanner/plugins/`

Plugins are also loaded from a `plugins` folder next to the program and from the
folders in the `SDRSCANNER_PLUGIN_PATH` environment variable
(`os.pathsep`-separated). A plugin of several modules is a folder (a Python
package with `__init__.py`), so a plugin can be **its own git repository**:

```bash
cd plugins && git clone https://example.com/you/sdrscanner-myplugin.git myplugin
```

Plugins load when the program starts. A new plugin is off until you turn it on
under *Plugins → Plugins…*, which also shows what it declares it does (network,
files, programs, listening) and why one couldn't be loaded. Then attach it to
channels like any decoder. The **plugin hub** (*Plugins…*) installs plugins from
an index you choose, checked against its SHA-256, and a plugin can run in a
process of its own.

> **Plugins are programs.** A plugin runs with your rights: it can read and
> change your files and use the network. Only install plugins you trust. A
> profile can't add one.

This example lists each transmission with its strongest signal level and alerts
when one is louder than a level you choose:

```python
from datetime import datetime

from sdrscanner.plugins import Plugin, Setting


class LevelLog(Plugin):
    id = "level_log"                  # unique: lower case letters, digits and _
    name = "Level log"                # shown in menus, channel settings and its tab
    description = "Lists each transmission with its strongest signal level."
    version = "1.0"
    columns = (("time", "Time"), ("channel", "Channel"), ("seconds", "Seconds"), ("peak", "Peak (dBFS)"))
    settings = (Setting("alert_db", "Alert above (dBFS)", "float", 0.0, "0 = no alerts",
                        minimum=-120.0, maximum=0.0),)

    def start(self):
        self.on_air = {}              # channel id -> [start time, strongest level]

    def process(self, block):         # each block of each attached channel, on the plugin's own thread
        call = self.on_air.get(block.channel_id)
        if block.squelch_open:
            if call is None:
                call = self.on_air[block.channel_id] = [block.time, block.rssi_db]
            call[1] = max(call[1], block.rssi_db)
        elif call is not None:
            del self.on_air[block.channel_id]
            start, peak = call
            limit = self.host.setting("alert_db")
            loud = limit < 0 and peak > limit
            self.host.publish({"time": datetime.fromtimestamp(start).strftime("%H:%M:%S"),
                               "channel": block.channel_name, "seconds": round(block.time - start, 1),
                               "peak": round(peak, 1), "alert": loud})
            if loud:
                self.host.alert(f"{block.channel_name}: {peak:.0f} dBFS")

    def channel_removed(self, channel_id):
        self.on_air.pop(channel_id, None)
```

What a plugin class can set:

| Attribute | Meaning |
|---|---|
| `id`, `name` | Required. The id is stored in channels and settings; the name is shown |
| `description`, `version`, `author` | Shown under *Plugins…* |
| `api_version` | The plugin API it needs (see below). A plugin needing a newer API than the program has isn't loaded, with a message saying so |
| `input` | `"audio"` (default): the channel's demodulated audio, 48 kHz, before the squelch gate. `"discriminator"`: the FM demodulator's raw output (1.0 = the channel's nominal deviation), for data on FM channels. `"iq"` (API 3): complex IQ around the channel at `iq_rate` (0 = the whole capture) |
| `modes` | The channel modes it works on. Default `("FM", "AM", "USB", "LSB")` |
| `columns` | `(key, title)` pairs: the plugin gets a tab with a table of the records it publishes |
| `settings` | `Setting(key, label, kind, default, help, choices=…, minimum=…, maximum=…, button=…)`. Kinds: `"text"`, `"bool"`, `"int"`, `"float"`, `"choice"` (`choices=(("value", "Label"), …)`) and, from API 4, `"folder"` (a folder, with *Browse…*). `button=("Label", function)` (API 4) puts a button beside the setting: `function(parent, value)` runs on the GUI thread and returns a new value for the setting, or `None` |
| `replaces_audio` | `True` if it can play audio for its channels instead of theirs (`host.play`) |
| `events` | Program events to receive in `on_event` (API 3): `activity`, `open`, `decode`, `alert`, `position`, `message`, `status` |
| `permissions` | What it does beyond decoding, shown before it's turned on: `network`, `files`, `process`, `listen` |
| `trunking` | API 5: the program's trunking tabs in its settings: `"talkgroups"`, `"sites"` or `"channel_plans"` (sites with numbered channels) and `"following"`. With talkgroups or sites a *Systems* tab is added; the plugin reads the user's choices with `host.lookup()` |

Methods it can override (on the plugin's own thread unless noted):

| Method | Called |
|---|---|
| `start()` / `stop()` | When the plugin starts and stops |
| `process(block)` | For each block of each attached channel: about 18 a second per channel at 2.4 MS/s. Return quickly: a plugin that falls behind skips blocks |
| `channel_removed(channel_id)` | When a channel stops being received |
| `settings_changed()` | After the user changes its settings |
| `on_event(topic, payload)` | For the `events` it asked for |
| `create_panel(parent)` | GUI thread. Optional: your own Qt widget for the tab, with an `add_records(records)` method |
| `wants_audio_for(channel_id)` | Any thread. With `replaces_audio`: whether it plays this channel's audio now |
| `self_test(run)` | Class method, for `--self-test`: make a test signal, decode it with `run(samples, mode="FM", settings=None)`, and raise if the records are wrong |
| `visible_columns(setting)` | Class method, GUI thread (API 5): the keys of the `columns` to show with the current settings (`setting(key)` gives a value), e.g. extra columns only in an advanced mode; `None` shows all. Called when the tab is made and when the settings change. The user can hide more columns themselves |

`block` has `channel_id`, `channel_name`, `frequency` (Hz), `mode`, `rate`,
`samples` (a NumPy array), `time` (Unix time of the first sample), `rssi_db`,
`squelch_open`, `carrier` (a signal above the squelch level, without hang time
and tone squelch), `start` (the first sample's position in the channel's stream:
a jump means samples were skipped), `deviation_hz` and, for IQ input,
`iq_center`.

`self.host` gives the plugin:

| | |
|---|---|
| `setting(key)` | The current value of one of its settings |
| `publish(record)` | Adds a row (a dict) to its tab. A `"_key"` replaces the earlier row with the same key; `"alert": True` highlights it; `"_marks": {"column": [(start, end), …]}` underlines doubtful characters |
| `alert(text)`, `message(text)` | An alert (as set for channel alerts); a line in *Messages* |
| `status(key, text)` | API 5: a status line at the top of its tab (one per key, e.g. a channel id; `""` removes it): what a channel is, what it found, what is missing |
| `play(channel_id, samples, rate)` | Audio played instead of the channel's own (with `replaces_audio`) |
| `data_dir()` | A folder for its files: `<recordings folder>/<plugin id>` |
| `position(report)` | A position for the Map (API 3) |
| `follow(…)`, `end_follow(id)`, `lookup(kind, key)` | Trunking (API 3): receive a frequency for a while as a temporary channel; the user's talkgroup and site lists. API 5: `lookup("system", {...})` finds the system configuration a control channel belongs to, and `follow(…, system=id)` uses its talkgroups |

`sdrscanner.plugins` also has `word_wrap_setting(default)`, `parse_ranges`,
`in_ranges`, `spans` and `csv_safe`; `sdrscanner.plugins.toolkit` has building
blocks for data decoders (clock recovery, FSK/AFSK, NRZI and HDLC, CRCs,
Goertzel tones, country look-ups).

**API versions:** 1 (0.4.0); 2 (0.5.0): `deviation_hz`, `_marks`, the helpers,
`self_test`; 3 (0.8.0): IQ input, events, the Map, trunking, permissions;
4 (0.9.5): `"folder"` settings and setting buttons; 5 (0.9.6): `visible_columns`,
`trunking` tabs and system configurations (`lookup("system")`, `follow(system=…)`).

An exception in a plugin is reported in *Messages* and doesn't stop the scanner;
after 50 failures in a row the plugin is turned off. Settings are checked
against their kind and limits before the plugin sees them.

**Testing a plugin on its own.** `sdrscanner.plugins.testing` has
`import_plugin_folder(folder, "name")` (import the plugin under a name of your
choosing), `FakeHost` and `feed()` (feed blocks to the plugin and see what it
publishes), and `run_self_test(PluginClass)` (load it as the program does and
run its `self_test`). Each bundled plugin's `tests/conftest.py` shows the set-up.

**Distributing a plugin.** A plugin that imports nothing from `sdrscanner`
except `sdrscanner.plugins` can be shared on its own: as a `.py` file or a
folder, or as a Python package with an entry point (found when installed with
`pip`, running from source):

```toml
[project.entry-points."sdrscanner.plugins"]
level_log = "level_log:LevelLog"
```

Running from source, a plugin can use any installed package. The Windows program
includes NumPy, SciPy, PySide6, Vosk (with cffi), requests and the commonly used
parts of the standard library (`json`, `csv`, `sqlite3`, `socket`,
`urllib.request`, `smtplib`…).

## How it works

```
 reader thread                 DSP thread                                       audio callbacks
 ┌───────────┐  chunks   ┌────────────────────────────────────────────────┐   ┌──────────────┐
 │ RTL-SDR / ├──────────►│ FFT (shared) ─► all channels as matrix rows:   ├──►│ jitter buffer│─► device 1
 │ rtl_tcp / │  queue    │   bin select ×H ─► batched IFFT (= 48 kHz)     │   │ per device   │─► device 2
 │ IQ file   │           │   ─► FM discriminator / AM envelope / SSB, AGC │   └──────────────┘
 └───────────┘           │   ─► CTCSS/DCS, squelch, de-emphasis, voice BPF│
                         │   ─► volume/pan mix per device, recording, log │──► decoder plugins
                         └────────────────────────────────────────────────┘    (a thread each)
                                        │ snapshots (25 Hz)
                                        ▼
                                  Qt GUI thread
```

- **Channelizer** (`sdrscanner/dsp.py`): an overlap-save fast-convolution
  filter bank. One FFT of the wideband signal (51 200 points at 2.4 MS/s, 75 %
  hop) is shared by all channels. Each channel takes the bins around its
  frequency, applies its filter, and one 1024-point inverse FFT per channel
  filters and decimates it straight to 48 kHz. A per-frame phase correction and
  a fine NCO make the result identical to a continuous mixer, with no clicks at
  block boundaries.
- **Channel bank:** every channel is a row of the same matrices (batched IFFT,
  discriminator, filters, tone detectors), so the cost barely depends on the
  channel count: all 40 CB channels use about 15 % of one CPU core at 2.4 MS/s.
  Adding or removing a channel keeps every other channel's filter state.
- **FM:** quadrature discriminator, 750 µs de-emphasis (switchable), and a
  300–3000 Hz voice band-pass that also removes the CTCSS tone. **AM:** envelope
  divided by a tracked carrier level, so the output depends only on modulation
  depth. **SSB:** the channel filter is the low-pass shifted onto one sideband,
  rejecting the other by about 70 dB in the same step; the AGC attacks at once,
  holds 0.6 s and releases at 12 dB/s.
- **CTCSS:** the discriminator output is decimated to 3 kHz; the 51 tones are
  measured over 0.5 s, and a tone is accepted when it dominates the sub-audio
  band in several estimates in a row.
- **DCS** (`sdrscanner/dcs.py`): a 23-bit Golay (23,12) word (the 9-bit code,
  the fixed bits `100` and 11 check bits; DCS 023 = 0x763813), sent at 134.4
  bit/s. The detector slices the last 0.75 s into bits at six clock phases and
  looks up every 23-bit window in a table of all 2392 rotations of the 104
  codes, vectorised across channels. Noise matches about 0.03 % of windows, so
  false codes are effectively impossible.
- **Fast tone squelch:** a tone-squelched channel only needs to know whether
  *its* tone or code is there, so every 32 ms it checks just that, and opens
  after two agreeing checks. Until then its audio is kept (up to 1.5 s) and then
  played through a short delay line.
- **Scanning** (`planner.py`, `scan.py`): channels are sorted by frequency and
  packed into sets that fit the usable span (a set gives up its highest channels
  if the DC spike would land on one). The scan state machine (listen → active →
  dwell) runs on the DSP thread and counts *received* samples, not wall-clock
  time. A retune is a numbered request to the reader, which discards the settle
  time and tags later chunks, so nothing from before the retune is used; the
  channel bank is rebuilt in about a millisecond.
- **Threads:** the reader, the DSP, each decoder and each audio callback run off
  the GUI thread; the GUI polls a snapshot 25 times a second and never blocks.
  If the DSP falls behind, the oldest chunks are dropped and counted in the
  status bar. If the dongle is unplugged or rtl_tcp drops, the reader retries
  every 2 s.

## Security and privacy

Profiles, channel CSVs, IQ recordings, rtl_tcp streams and decoded signals may
come from other people, so they are treated as untrusted input:

- **Size limits and validation.** Profiles are capped at 5 MB and 256 channels,
  CSVs at 2 MB / 2000 rows, SigMF metadata at 1 MB. Every number must be finite
  and is clamped to a sane range; absurd IQ sample rates are refused.
- **Text** (channel and list names, decoded text such as APRS comments, ship
  names, RDS text, talker aliases) is length-limited, stripped of control and
  bidi characters, and never rendered as HTML. Decoders bound the work and
  memory a hostile or noisy signal can cause.
- **Malformed files** produce an error message, never a crash.
- **Exported CSVs** neutralise spreadsheet formulas (cells starting with `=`,
  `+`, `-`, `@`… get a leading `'`).
- **Recordings** have safe file names (no path separators), so a channel name
  can't write outside the recordings folder; existing files are never
  overwritten.
- **DLLs:** a user-supplied `librtlsdr` is only loaded from the program's own
  folder, never the current directory.
- **No code from data.** The program never runs shell commands and never
  evaluates or unpickles data (the only pickled data passes between the program
  and a plugin you chose to run in its own process). The only programs it starts
  are the DMR and P25 voice decoders you enter yourself, run without a shell;
  the P25 decoder talks to it over two sockets bound to 127.0.0.1.
- **Network features are yours, not a profile's.** Everything that sends data
  off the computer, listens for connections or deletes files (streams, alerts,
  the web API, recording clean-up, map tiles, the plugin index) is set in your
  own preferences (`prefs.json`, readable only by you), never in a profile
  someone gives you, and is off until you turn it on. The one request made by
  default is the [update check](#remote-control-alerts-and-streams), which you can turn off.
- **Web API:** listens on 127.0.0.1 unless you allow other computers; every call
  needs the access token (compared in constant time; repeated wrong tokens are
  refused for a minute); the Host header must name this computer while it is
  local-only (against DNS rebinding) and cross-origin requests are refused; the
  page uses a strict Content-Security-Policy and shows all data as plain text.
  It is plain HTTP: allowing other computers is for networks you trust.
- **Alerts:** webhooks need https (plain http only to this computer or the local
  network) and never follow redirects; e-mail uses TLS and won't send a password
  without it.
- **Plugins** are code and run with your rights. They load only from the
  program's `plugins/` folder and your plugin folders (new ones start off). Their
  settings (including the DMR and P25 decoder programs) live in your settings,
  never in profiles; a profile can only list which decoders a channel uses.
  The **plugin hub** uses https only, checks the index's SHA-256, unpacks
  archives safely (no paths outside the plugin folder, no links, only expected
  file types), can't replace built-in plugins, and asks before each install.
  Out-of-process plugins protect the program from a plugin that crashes or
  hangs; they are not a sandbox.
- **Speech models** are downloaded only when you press *Download*, from the
  address in Vosk's official list, over https; they are checked against the
  list's MD5 sum and unpacked only inside the models folder (no paths outside it,
  no links, size and free-space limits). Transcription itself runs on your
  computer.
- **CI:** the release workflow uses only GitHub's own actions and the `gh` CLI;
  the release tag is validated and passed through environment variables.

Still worth knowing: rtl_tcp is an unauthenticated plain-TCP protocol, and a
shared profile can point the source (rtl_tcp, SpyServer, KiwiSDR, SoapyRemote) at
someone else's server, or set a recordings folder that recordings are then
written to.

## Development

```bash
pip install -r requirements-dev.txt
```
```bash
python -m pytest
```

About 730 tests: the program's own (`tests/`) and each plugin's
(`plugins/<name>/tests/`). On a headless Linux box, set
`QT_QPA_PLATFORM=offscreen`. They cover:

- **DSP:** tone recovery at every sample rate, FM, AM and SSB, AGC, mixed
  multi-channel banks, seamless rebuilds, adjacent-channel rejection, squelch,
  CTCSS and DCS (the published 023 code word, aliases, noise, no false codes).
- **Planning, scanning and the engine:** live channel edits, retuning, audio
  routing, priority, mutes, lists, transmission hold, IQ record and playback,
  several receivers, restarts.
- **Files and input:** profiles (including fuzzed and hostile ones), CSV and
  CHIRP import, presets, every IQ file format, rtl_tcp against a fake server.
- **Security regressions.**
- **Plugins:** loading files, folders and packages, the README example above,
  settings validation (including folder settings and buttons), error isolation,
  slow plugins, the hub, each bundled plugin working on its own from a plugin
  folder, and every decoder against its guarantees (POCSAG error correction
  through noise, mistuning and fades; DMR and P25 codes; ACARS CRC correction;
  ATIS; ADS-B, AIS, APRS, DSC, RDS…). The transcription model download runs
  against a local web server: checksums, cut-short and unsafe downloads,
  cancelling.
- **Headless GUI tests:** window modes, view options, themes in light and dark,
  fonts, picker, selection, drag reordering, bulk edit, lists, alerts, the
  activity log player, the Plugins dialog and settings forms, decoder tabs.

`python tests/bench_pocsag.py` measures the POCSAG decoder on a modelled radio
channel at a range of signal-to-noise ratios, mistuned, with clock error and with
fades.

### Building

**Windows**, from PowerShell in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

The script creates a clean `.venv-build` environment, installs the dependencies
and PyInstaller, builds `dist\SDRScanner\SDRScanner.exe` from
`packaging\sdrscanner.spec`, runs its self-test, starts it once as a user would,
and zips the folder to `dist\SDRScanner-<version>-win64.zip`. Add `-OneFile` for
a single `SDRScanner.exe` (slower to start, and flagged by antivirus more often).
The program includes Python, Qt, NumPy/SciPy, PortAudio, librtlsdr (with libusb)
and Vosk; users only need the Zadig driver.

**Linux and macOS:** `python -m PyInstaller packaging/sdrscanner.spec`; the
*Linux and macOS builds* workflow makes an AppImage and a macOS app.

`--self-test` checks the FM, AM and SSB DSP chain, PortAudio, librtlsdr,
scanning with a simulated radio, every decoder's own test (and that Vosk loads),
a plugin loaded from a file, and the GUI with an IQ playback run. No dongle or
sound card is needed. It exits non-zero on failure and writes its report to the
file you name (the program has no console window).

### Continuous integration and releases

The *Windows build* workflow runs the tests on Windows, builds the program, runs
its self-test and uploads the zip, on every push to `main` and every pull
request (and on demand). To publish a release, push a tag such as `v0.9.5`, or
run the workflow on `main` with *release_tag* set; the tag must match the
version in `sdrscanner/__init__.py`, `pyproject.toml` and
`packaging/version_info.txt` (a test checks that they agree).

### Package layout

```
sdrscanner/
  config.py      data model, validation, JSON profiles
  planner.py     centre-frequency selection, DC-spike avoidance, scan sets
  scan.py        the scan state machine; search.py, schedule.py: searching and the schedule
  dsp.py         channelizer, channel bank (FM/AM/SSB, CTCSS, squelch), spectrum
  dcs.py         DCS codes and detector
  sources.py     RTL-SDR, rtl_tcp and IQ file sources; sources_net.py: SoapySDR, SpyServer, KiwiSDR
  audio.py       per-device output streams, jitter buffer, pan law
  activity.py    activity events, CSV export, recorders
  channel_io.py  channel CSV import (native + CHIRP) and export
  presets.py     built-in channel lists
  engine.py      reader/DSP threads, retuning, mixing, receivers, GUI snapshots
  selftest.py    --self-test
  plugins/       the plugin API (api.py, toolkit.py), loading and running (manager.py), testing.py, hub.py
  gui/           PySide6 + pyqtgraph interface (main window, spectrum, themes, dialogs)
  tools/         gen_iq.py (synthetic test signals), sim_source.py (simulated radio)
plugins/         the plugins that come with the program, one project each (code, README, tests/)
packaging/       PyInstaller spec, launcher, icon, Windows build script
docs/            screenshots; ROADMAP.md and PLAN.md (the 0.8 roadmap)
```

## Troubleshooting

**Reporting a problem:** *Help → Report a bug…* (Ctrl+Shift+B) saves your
description, a screenshot, the logs and the settings (without passwords, tokens,
keys or e-mail addresses) in one folder and a `.zip`; attach its `REPORT.md` and
`screenshot.png`, or the zip, to a GitHub issue. Nothing is sent anywhere by the
program.

| Symptom | Fix |
|---|---|
| "librtlsdr could not be loaded" | Install `pyrtlsdr[lib]`, or put `librtlsdr.dll`/`rtlsdr.dll` + `libusb-1.0.dll` next to `SDRScanner.exe` / `run_scanner.bat` (Windows). On Linux install `librtlsdr0`. `--self-test` shows which library is used |
| "Cannot open RTL-SDR #0" (retrying) | Windows: redo the Zadig step for Interface 0. Linux: blacklist `dvb_usb_rtl28xxu` and check the udev permissions. Close other SDR programs: only one can use the dongle |
| Channels are a few kHz off | Set *Frequency correction (ppm)*, or use *Radio → Calibrate frequency…* |
| Preset channels show "out of band" | The list spans more than one tuning (FRS, GMRS, MURS). Use **Select only those that fit**, raise the sample rate, or scan |
| Nothing on CB / 27 MHz | The tuner must reach 27 MHz (R820T/R828D do; E4000 starts at about 52 MHz), with a suitable antenna |
| Choppy audio, "dropped" counter rising | Lower the sample rate, use fewer channels or decoders, or close CPU-heavy programs. Watch *DSP load* in the status bar |
| A strong signal's image mirrored around the centre | RTL-SDR IQ imbalance: lower the gain, turn on IQ correction, or move the centre |
| Borderless window is hard to grab | Drag the empty part of the menu bar, Alt+drag anywhere, or press Ctrl+B |
| The menus have disappeared | Streamlined view is on: press Ctrl+M or right-click the spectrum |
| A known DCS channel never opens | Set its polarity to *Either*; some radios invert the code. Check the detected code (`♪ DCS …`) |
| One transmission makes several recordings | Raise the channel's *Transmission hold* |
| Transcription says it "needs a speech model" | *Plugins → Plugins… → Transcription → Settings… → Download model…*, or choose a model's folder with *Browse…* |
| "Audio disabled: PortAudio library not found" (Linux) | `sudo apt install libportaudio2` |

## License

SDR Scanner is under the [MIT License](LICENSE). It includes the fonts in
`sdrscanner/gui/fonts/` under the SIL Open Font License (each with its licence
file), and the Windows program bundles Vosk (Apache 2.0), Qt for Python (LGPL),
NumPy, SciPy, librtlsdr and PortAudio under their own licences.
