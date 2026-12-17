# SDR Multi-Channel Scanner

Monitor many FM, AM and SSB voice channels **at the same time** with a single RTL-SDR
dongle. Every channel inside the dongle's capture bandwidth (about 2 MHz at
2.4 MS/s) is demodulated in parallel. Each channel has its own squelch, CTCSS or
DCS tone squelch, volume, left/right fade and audio output device. Channels that
are too far apart to receive at once are covered by **scanning**: the dongle
steps between sets of channels and stops wherever something is heard.

![Screenshot: the demo recording with channel lists, a priority channel and last-heard times](docs/screenshot.png)

![Screenshot: all 40 CB channels (AM) in the compact view](docs/screenshot-cb.png)

![Screenshot: scanning four sets of channels (2 m, NOAA, FRS 1–7 and FRS 8–14), stopped on an active channel](docs/screenshot-scan.png)

- **FM, AM and SSB.** Narrow (12.5 kHz) and wide (25 kHz) FM for land-mobile,
  amateur, marine, FRS/GMRS and MURS. AM for aviation and CB, with
  carrier-tracking AGC so quiet and strong stations play at the same level.
  **USB/LSB** with AGC and a per-channel **fine tune** for amateur, CB and marine
  SSB. HF works with **direct sampling** (RTL-SDR Blog V3) or an **upconverter**,
  and the **bias tee** can power an LNA or active antenna.
- **Preset channel lists.** One click adds FRS, GMRS, MURS, CB (all 40 AM
  channels), NOAA weather, marine VHF, 2 m amateur simplex, PMR446, common US
  aviation frequencies, SSB calling frequencies, CB SSB or HF marine SSB.
- **CSV import/export.** Add many channels at once from a spreadsheet or a
  **CHIRP** export. Before anything is added, the picker shows which channels
  fit in the capture band.
- **Spectrum + waterfall** of the whole captured band, with mouse-wheel zoom,
  peak hold and selectable colour maps. Each channel is marked and lights up
  while its squelch is open. **Click anywhere to listen** without adding a
  channel, double-click to add one, right-click for more.
- **CTCSS and DCS.** Tone squelch on all 50 CTCSS tones and all 104 DCS codes,
  in normal or inverted polarity. A tone-squelched channel opens about 0.3 s
  after key-up, and the start of the transmission is kept, not cut off. The
  tone or code each FM channel is using is shown live, logged, and can be
  adopted as its squelch with one click.
- **Scanning across bands.** Monitor 146 MHz, 162 MHz and 462 MHz from one
  dongle. Channels are split into sets that each fit one tuning. The dongle steps
  between the sets and stays on a set while something is heard there, with an
  adjustable **scan speed** (time per set) and **dwell time** (how long to wait
  for a reply), plus Hold, Next and Previous. **Priority checks** look at
  priority channels every few seconds, even while the scanner stays elsewhere.
- **Channel lists.** Group channels ("Local", "Marine", "CB"…) and switch between
  them from the toolbar or with Ctrl+1…9. Only the chosen list is received, and
  the dongle retunes for it.
- **Channel strips** show a live signal meter, activity LED, detected tone/code
  and when the channel was last heard, with squelch, volume, pan, mute, solo and
  record controls. A compact one-line layout is available for long lists.
- **Organise channels in bulk.** Select several, drag them to reorder, or **edit
  any setting of many channels at once**.
- **Master volume and mute-all** on the toolbar (Ctrl+Up/Down, Ctrl+Shift+M).
- **Priority channels** turn the others down while they are active. **Alert
  channels** pop up a notification. **Temporary mute** silences a channel for
  5, 15 or 60 minutes.
- **Transmission hold.** A short drop (such as a repeater's morse ID) stays in
  one recording and one log entry instead of creating a new file each time.
- **Activity timeline** showing when each channel was active, and an
  **activity log** (with CTCSS/DCS) that exports to CSV. It plays its recordings
  inside the program, one at a time or one after another.
- **View options:** six themes, each light or dark (or high contrast), and a font for each kind of text; spectrum above or beside the channels;
  show/hide any panel; a **streamlined view** without the menu bar, toolbar and
  tabs; a **borderless window** mode, full screen, and always-on-top (for a
  dedicated monitor).
- **Any channel bandwidth.** 12.5 and 25 kHz are presets; type any filter width
  (e.g. 15 kHz) in the channel dialog.
- **Decoders.** Attach a decoder to any channel: **POCSAG** pager messages
  (strong error correction, with doubtful characters underlined like a spelling
  checker does; saved to CSV if you like, with alerts on capcodes or keywords),
  **Morse code (CW)**, **DMR** (repeater and direct-mode/simplex calls with
  talkgroup, radio ID, time slot and talker alias; encrypted calls flagged; the
  digital buzz silenced), **ACARS** aircraft data-link messages, **ATIS**
  transmitter-identification bursts, and a
  **Signal / SNR** gauge. Each decoder lists what it finds in its own tab.
- **Plugins.** Every decoder is a plugin: its own folder in `plugins/` (code,
  README and tests), which can be its own git repository. You can add your own:
  a Python file (or folder) in a plugin folder adds a feature without changing
  the program.
- **Recording:** per-transmission WAV files, and raw IQ (SigMF) for playback.
- **Sources:** USB dongle, rtl_tcp, or IQ file playback (no hardware needed).
- **Update check.** Optionally checks GitHub for a newer release at start-up
  (off with one click; nothing about you or your computer is sent).

### New in 0.9.5

- **Themes and Appearance, the right way round.** *View → Theme* now picks the
  design (Original or one of the five below) and *View → Appearance* picks
  Light, Dark or High contrast **for that theme**: every theme has a light and a
  dark version, so switching between light and dark no longer throws the theme
  away. Your 0.9.4 choice carries over.
- **Five new themes** that take their look from radio's paper-and-hardware past
  rather than neon-on-black screens: **Logbook**, **Workbench**, **Chart Room**,
  **Signal Box** and **Bakelite** (see [View options](#view-options)). Each has
  its own fonts, shapes (ruled rows, key caps, round knobs, hard-edged blocks…)
  and waterfall colours in both light and dark.
- **New fonts** come with the program (Alegreya, Courier Prime, Barlow, Chivo
  Mono, Atkinson Hyperlegible, Archivo, Red Hat Mono, Jost, PT Mono; all under
  the SIL Open Font License). *View → Fonts…* lists them first as recommended.
- Fixes: a status-bar message could be drawn over the receiver readouts; wide
  readout fonts clipped the squelch and pan values on the channel rows; every
  right-click menu stayed in memory, so theme changes got slower the longer the
  program ran.

### New in 0.9.4

- **Appearances** (*View → Appearance*): five new looks besides the **Original**,
  each restyling every part of the program (menus, toolbar, tabs, buttons,
  fields, sliders, tables, scrollbars, channel rows, spectrum, waterfall, meters
  and timeline; replaced by new designs in 0.9.5): **Tidepool**, **Meadow Morning**, **Mission Control**,
  **Midnight Mica** and **Sunset Arcade**.
- **Fonts** (*View → Fonts…*): choose the font and size of each kind of text:
  the interface, channel names, numbers and readouts, and logs and decoder text.
  The fonts the appearances use come with the program.

### New in 0.9.3

- **ADS-B preset** (Channels > Add from preset): a muted 1090 MHz channel with the
  ADS-B decoder attached; aircraft appear in its tab and on the Map.
- **Mute and volume on every receiver.** The toolbar mute and the master volume
  only reached an extra dongle's audio (e.g. P25 calls followed on a second
  dongle) after stopping and restarting; they apply at once now. Temporary channel
  mutes and instant replay (Ctrl+R) now cover the extra receivers too.
- **Several dongles, your way.** Radio > Receivers turns each extra receiver on or
  off with one click (it keeps its settings), or all of them at once; in
  *Extra receivers…* tick or untick each one, and **Make main receiver** swaps a
  dongle with the main one (each position keeps its job: the main one gets the
  channel list and scanning, an extra one keeps its role, e.g. following trunked
  calls). **View > Spectrum shows / Waterfall shows** (also on the spectrum's
  right-click menu) picks the receiver each displays; they may differ, e.g. the
  control channel's band on the spectrum and the voice dongle on the waterfall.
- **Every plugin in its own folder.** The decoders moved out of the program into
  `plugins/<name>` (`plugins/p25`, `plugins/pocsag`, …): one project each, with
  its own README and tests, ready to become its own git repository (see
  [Writing plugins](#writing-plugins)). They are still on by default, ship
  inside the Windows download, and can now be edited and reloaded
  (*Plugins → Plugins… → Reload*) like any plugin.
- **Play the Activity log.** The log has a player: ▶ plays the selected
  recording (or double-click a row), and *One after another* carries on through
  the log, oldest or newest first, skipping transmissions that weren't recorded
  or whose file is gone. Pause, stop, ⏮ / ⏭, and *Mute live audio* keeps the
  receivers quiet while a recording plays (recordings and streams carry on). No
  other program needed; the right-click menu still offers *Open with another
  program*.
- **Add all enabled channels to a list:** *Channels → Add all enabled channels to
  list* (any list, or a new one), or *Add all enabled* in *Manage channel lists*.
- **Report a bug** (*Help*, or **Ctrl+Shift+B**): describe the problem, and a
  folder (and .zip) is saved with your words, a screenshot of the window, the
  logs (Messages tab, errors, the program's output, recent activity), the
  receivers, plugins and versions, and the settings, laid out in one REPORT.md
  that's easy for a person or Claude to read. Passwords, tokens, keys and e-mail
  addresses are left out, and nothing is sent anywhere.
- **Storage limit for the recordings folder**, right under the folder in
  *Radio → Radio settings* (also in *Preferences*), with how much the recordings
  use now. Past the limit, the oldest recordings are deleted: checked every few
  minutes and as soon as a recording takes the folder over, in the background.
  Only recordings this program made, directly in the folder, are ever deleted,
  never one less than two minutes old. The limit is yours (not in profiles); it
  works in headless mode too.
- **Several dongles: everything works on every one.** A soloed channel silences
  the channels of the other dongles too, and a priority channel on air on one
  dongle turns down the others. Audio streams (UDP / RTP / Icecast) carry the
  channels of every dongle (they had only the main one's). Clicking the spectrum
  to listen uses the dongle whose tuning covers that frequency (the one the
  spectrum shows first), in the web API too, whose status now covers every
  receiver. *Extra receivers…* has the main receiver's per-dongle options too:
  bias tee (e.g. for an ADS-B amplifier), direct sampling, upconverter, DC spike
  and I/Q correction. Extra receivers use the display FFT size, restart when a
  profile is opened while receiving, start with a search, and stop when the main
  receiver stops by itself.

### New in 0.9.2

- **Two dongles with P25 fixed.** With an extra receiver, each receiver's report of
  its own channels made every decoder drop the other receiver's channels many times
  a second: a P25 control channel lost its band plan before the next call
  ("band plan not received yet"), calls were ended and restarted, and the voice
  dongle's calls were dropped. Decoders on any receiver keep their state now.
- **P25 CSV log:** the folder is created once instead of checked before every call,
  a folder pasted with quotes works, and if the log can't be written the message
  names the file.

### New in 0.9.1

- **Lighter on the CPU.** Decoders that take raw IQ (P25 trunking) cost about a
  sixth of what they did: two P25 channels went from ~94% to ~15% DSP load. Auto
  notch and IF noise reduction are about a third cheaper, the wideband FFTs run on
  several cores, and the spectrum/waterfall redraws use about a third less of the
  GUI thread, which also leaves more time for the DSP thread. Results are unchanged.
- **P25 fixes.** A new call is no longer dropped when its voice channel still
  sends the previous call's end frames; a call that turns encrypted mid-call is
  muted or dropped as set; Phase 2 voice waits for the system IDs it needs; a call
  whose receiver was taken is picked up again; DSD-FME is reused between calls.
- **Smoother decoded voice** (P25 and DMR decoder programs): no more tiny steps at
  every 20 ms packet, and a rare crash of the receiver thread is fixed.

### New in 0.9

- **P25 trunking.** A new *P25 trunking* decoder reads P25 control channels
  (Phase 1 and Phase 2 systems; C4FM, CQPSK and simulcast) and follows the calls:
  a second dongle set to *follow trunked voice calls* retunes to each call while
  the first stays on the control channel. Voice is played through your own
  **DSD-FME** program. There's a call log in the plugin's tab, a daily **CSV call
  log**, and **encrypted calls muted or ignored** (your choice). See
  [P25 trunking](#p25-trunking).
- **RadioReference.** Paste talkgroups and sites copied from a RadioReference
  system page (Radio > Talkgroups & trunking): names, categories, encrypted
  talkgroups (with one-click lock-out), site names in the call log, and the
  sites' control channels added as channels.

### New in 0.8

- **Cleaner audio.** Per-channel noise reduction (audio and IF), automatic and
  manual notches, a 3-band equaliser, loudness levelling, a voice-only squelch and
  an impulse noise blanker (Channel dialog > Audio processing; Radio settings).
- **Calibration.** Radio > Calibrate frequency measures your dongle's PPM error
  against a known carrier; DC-spike and IQ-imbalance correction; Radio > Spurs
  notches the dongle's own birdies.
- **Search** a frequency range for activity (Search tab) and turn finds into
  channels; **lock-outs** (permanent or until restart); **scan weighting**
  (check some channels every Nth pass, per-channel dwell); a time-of-day
  **schedule** (Radio > Schedule).
- **Recording and audio.** FLAC/Ogg/Opus recordings, retention by age or size,
  pre-roll and post-roll, record only when a tone or a decoder was heard,
  **instant replay** (Ctrl+R), streaming to UDP, RTP or Icecast, and speech
  **transcription** (optional faster-whisper or Vosk) - see File > Preferences.
- **Data.** An activity and decode database with a **Statistics** tab (busiest
  hours, per channel and talkgroup), a **Map** of everything that reports a
  position (OpenStreetMap tiles only if you turn them on), offline country
  look-ups for aircraft, ships and call signs, and Prometheus `/metrics`.
- **Remote control.** A local **web UI and REST/WebSocket API** (off by default,
  token required, this computer only unless you allow others) and a
  **headless mode**: `SDRScanner --headless` runs without a window (the address
  and token are printed and written to `headless.txt` in the settings folder).
- **Alerts out** to MQTT, webhooks, Telegram or e-mail (Preferences > Alerts).
- **More sources.** SoapySDR devices (Airspy, HackRF, SDRplay, LimeSDR... when
  SoapySDR is installed), SpyServer, KiwiSDR, and **several receivers at once**
  (Radio > Receivers > Extra receivers): channels are shared out by frequency.
- **Trunking.** DMR Tier III voice grants are followed on temporary channels
  (DMR decoder settings: follow + channel plan) — and P25 from 0.9; a **talkgroup list** with names,
  priorities, recording, output device, receiver and lock-out, CSV import
  (RadioReference exports), and unknown talkgroups logged
  (Radio > Talkgroups & trunking).
- **New decoders:** APRS, AIS (ships), ADS-B (aircraft, needs 2 MS/s at
  1090 MHz), maritime DSC (VHF and HF), DTMF / 5-tone / SELCAL, RDS (broadcast
  FM station name and radio text), a P25 / NXDN / dPMR identifier (P25 NAC and
  frame types), a TETRA / VDL2 identifier, FLEX sync detection, an ISM-band OOK
  analyzer, and **Signal average** - the average level of a channel over a
  period you choose, with peak, minimum, best-so-far and an aiming tone, for
  pointing antennas.
- **Interface.** High-contrast appearance, text size, S-meter, bookmarks shown on the
  spectrum, panels that pop out into their own windows, spectrum image export,
  translation support.
- **Plugins.** A plugin hub (install from an index you choose, checked against
  its SHA-256), reload after editing, an option to run a plugin in its own
  process, and plugins' declared permissions shown before you turn them on.
- **Builds** for Linux (AppImage) and macOS from CI, besides Windows.

What the new decoders don't do: NXDN, dPMR, TETRA and VDL2 are identified,
not decoded (no voice, no messages; P25 is decoded by *P25 trunking*, below); FLEX page contents and specific ISM sensor
formats are not decoded yet; Capacity Plus is recognised but not followed.
Nothing is ever decrypted, and the program never transmits.

Out of scope: D-STAR, encrypted traffic and transmit. DMR calls are decoded,
but DMR voice audio needs a separate decoder program (see [DMR](#dmr));
encrypted voice is flagged, never decrypted.

---

## Install

### Windows: ready-made .exe (no Python needed)

1. Download `SDRScanner-<version>-win64.zip` from the repository's *Releases*
   page. Every build of `main` is also attached to its run of the
   *Windows build* workflow on the *Actions* tab.
2. Extract the zip anywhere, for example `C:\Program Files\SDRScanner` or your
   Desktop. Keep the `_internal` folder next to `SDRScanner.exe`.
3. Install the WinUSB driver with Zadig (step 3 below). It's needed once per
   dongle.
4. Run `SDRScanner.exe`.

Windows SmartScreen may warn about an unrecognised app because the exe isn't
code-signed. Click *More info → Run anyway*. You can build the exe yourself
instead; see [Building the Windows .exe](#building-the-windows-exe).

### Windows: from source

Python 3.10 or newer is required (tested with 3.12 and 3.13).

1. **Install Python** from python.org. Tick "Add python.exe to PATH".
2. **Get the code and install dependencies** (PowerShell, in the project folder):
   ```powershell
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
   `pyrtlsdr[lib]` installs `pyrtlsdrlib`, which includes a prebuilt
   `librtlsdr` DLL, so most users need nothing else.
3. **Install the WinUSB driver with Zadig.** This is required once per dongle.
   Windows' default DVB-T TV driver blocks SDR access.
   1. Plug in the dongle. Download Zadig from <https://zadig.akeo.ie/> and run it.
   2. *Options → List All Devices*.
   3. Pick **Bulk-In, Interface (Interface 0)**. It may be called "RTL2838UHIDIR"
      or "RTL2832U". Do *not* pick Interface 1 or your keyboard/mouse.
   4. Check that the USB ID is `0BDA 2838` (or `0BDA 2832`), choose **WinUSB** as
      the target driver, and click **Replace Driver**.
   5. If you later plug the dongle into a different USB port, you may need to
      repeat this.
4. **Run it:** double-click `run_scanner.bat`, or run `python -m sdrscanner`.

#### Using your own librtlsdr.dll (RTL-SDR Blog V4, newer drivers)

The DLL bundled with `pyrtlsdrlib` is the classic osmocom build. **RTL-SDR Blog
V4** dongles need the RTL-SDR Blog driver fork:

1. Download the latest Windows release from
   <https://github.com/rtlsdrblog/rtl-sdr-blog/releases> (`Release.zip`, x64).
2. Copy `rtlsdr.dll` (or `librtlsdr.dll`) and `libusb-1.0.dll` from the zip
   into the folder that holds `SDRScanner.exe` (exe build) or `run_scanner.bat`
   (source checkout).

A `rtlsdr.dll`/`librtlsdr.dll` in that folder is used automatically in place of
the bundled one. You don't need to uninstall anything or change `PATH`. Only
the application's own folder is checked, never the current working directory,
so a stray DLL in your Downloads folder cannot be loaded by accident.

To check that the library loads, open *Radio settings → Detect devices*. Your
dongle should be listed. You can also run `SDRScanner.exe --self-test report.txt`
(or `python -m sdrscanner --self-test`). It reports which librtlsdr was loaded
and how many dongles it sees.

### Linux

```bash
sudo apt install librtlsdr0 libportaudio2      # Debian/Ubuntu; Fedora: rtl-sdr portaudio
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
./run_scanner.sh
```

- Stop the kernel's DVB driver from claiming the dongle:
  `echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/blacklist-rtl.conf`,
  then unplug and replug the dongle.
- To use the dongle without root, install the udev rules (the `rtl-sdr` package
  ships them), or add your user to the `plugdev` group.
- For RTL-SDR Blog V4, install the rtl-sdr-blog driver build instead of the
  distro `librtlsdr`.

---

## Quick start without hardware

Generate a 60-second synthetic recording plus a matching profile. It has six FM
channels (some with CTCSS) and one AM channel.

```bash
python -m sdrscanner.tools.gen_iq demo --seconds 60
```
```bash
python -m sdrscanner demo_profile.json --start
```

You can also play any recording with `python -m sdrscanner --iq capture.sigmf-meta`.

## Using it

1. **Radio settings**: choose the source (RTL-SDR, rtl_tcp or IQ file), sample
   rate, gain/AGC, and PPM correction. For HF, also direct sampling or an
   upconverter offset (see [SSB and HF](#ssb-and-hf)).
2. **Add channels** in any of these ways:
   - **Add channel…** (Ctrl+N), or double-click the spectrum. Set the name,
     frequency, fine tune, mode (FM/AM/USB/LSB), bandwidth, squelch, hysteresis,
     hang time, tone squelch (CTCSS or DCS), de-emphasis, volume, pan, output
     device, priority, alert, recording, transmission hold and channel lists.
   - **Channels → Add from preset…** (Ctrl+P). See [Preset lists](#preset-lists).
   - **Channels → Import CSV…** (Ctrl+I). See
     [Importing channels from CSV](#importing-channels-from-csv).
3. Press **Start** (F5). If your channels are spread over more than one
   tuning (about 2 MHz), press **⟳ Scan** (F6) as well. See
   [Scanning](#scanning-between-sets-of-channels).
4. To hear something you haven't added as a channel yet, click it on the
   spectrum. See [Click to listen](#click-to-listen).
5. To read pagers, Morse code or DMR calls, attach a decoder to the channel.
   See [Decoders](#decoders).

The status bar shows the chosen centre frequency, the usable span, and any
warning. You get a warning when channels don't fit in the capture bandwidth or
sit on top of the DC spike. The **Channels** menu can also enable or disable
everything, sort by frequency, set every squelch at once, remove all channels,
or export the list to CSV.

### Channel lists

A channel list is a named group of channels: "Public safety", "Marine",
"CB", "Ham repeaters" and so on. A channel can be in any number of lists. Pick
the list to receive with **Monitor:** in the toolbar, Ctrl+1 … Ctrl+9, or
Ctrl+` for all channels.

- Only the channels in that list are received and shown. The dongle retunes for
  them, so switching from a 156 MHz marine list to a 27 MHz CB list just works.
- Manage lists with **Channels → Manage channel lists…** (Ctrl+L): new, rename,
  duplicate, delete, and tick the channels that belong to each.
- Add channels to lists from a channel's right-click menu, the channel dialog,
  or the bulk editor. **Channels → Add all enabled channels to list** puts every
  enabled channel in a list (or a new one) at once; so does *Add all enabled* in
  the lists dialog.
- When adding a preset or importing a CSV you can put the new channels straight
  into a new list and start monitoring it.
- New channels added while a list is active join that list.
- Lists are saved in the profile and exported in the CSV `lists` column.

### Selecting, reordering and editing several channels

- **Select** channels by clicking a strip. Ctrl+click adds or removes one, and
  Shift+click selects a range. Ctrl+A selects all.
- **Reorder** by dragging strips (the whole selection moves), with Alt+Up /
  Alt+Down, or with the right-click menu (move up, down, to top, to bottom).
  Order is kept per profile and used by the timeline and CSV export. When a list
  is active, only its channels move; the others keep their places.
- **Edit several at once:** Ctrl+E (or right-click → *Edit N channels
  together…*) opens the bulk editor. Tick the settings to change, such as
  squelch (a fixed level or *noise floor + N dB*), tone squelch, bandwidth,
  mode, hold time, volume, pan, mute, record, priority, alert, output device or
  list membership. Only the ticked settings change, and only on the ticked
  channels. FM-only settings skip AM channels.
- Right-click also offers duplicate, delete, *set squelch from noise floor*,
  temporary mute, and *use detected tone/code as tone squelch*.

### Priority, alerts and temporary mute

- **Priority** (★): while a priority channel is active, every other channel is
  turned down. The level is set in *Radio settings → Priority and alerts*
  (default −15 dB; −60 dB is practically mute).
- **Alert** (⚑): when the channel becomes active you get a desktop notification
  and/or the system alert sound, at most once every 15 seconds per channel. The
  alert is also written to the Messages tab.
- **Temporary mute:** right-click → *Mute for* 5, 15 or 60 minutes. The M
  button shows `M⏱` until the mute ends by itself.
- **Last heard:** each strip shows when the channel last had activity and how
  many transmissions it has had this session. Hover for total airtime.

### Preset lists

| Preset | Channels | Mode | Fits in one capture? |
|---|---|---|---|
| FRS (US/CA) | 22 | NFM 12.5 kHz | 1–7 + 15–22 together; 8–14 are 5 MHz higher (Scan covers both) |
| GMRS (US) | 22 | FM 25 kHz (8–14 narrow) | same split as FRS |
| MURS (US) | 5 | NFM / FM | spans 2.8 MHz: pick 151 MHz or 154 MHz, or turn on Scan |
| CB (40 ch) | 40 | AM 8 kHz | yes (27 MHz; R820T/R828D tuners reach it) |
| NOAA Weather Radio | 7 | FM 25 kHz | yes |
| Marine VHF (US common) | 12 | FM 25 kHz | yes |
| 2 m amateur simplex (US) | 13 | FM 25 kHz | yes |
| PMR446 (Europe) | 16 | NFM 12.5 kHz | yes |
| Aviation (US common) | 11 | AM 8 kHz | yes; add your local tower/ATIS yourself |
| ACARS aircraft data link | 6 | AM 10 kHz, ACARS decoder attached | spans 2.6 MHz: 129–131 MHz in two sets, turn on Scan |
| ADS-B aircraft (1090 MHz) | 1 | ADS-B decoder attached, muted (data only) | yes; needs 2 MS/s or more; aircraft on the Map. With voice channels too, use an extra receiver |
| SSB calling (6 m – 70 cm) | 4 | USB 2.7 kHz | no: hundreds of MHz apart, turn on Scan |
| CB SSB (36–40) | 5 | LSB 2.7 kHz | yes |
| HF marine distress/calling | 6 | USB 2.7 kHz | needs direct sampling or an upconverter; spans 14 MHz, so scan |

The picker plans the centre frequency for your current channels plus the
selected ones, and marks each row *fits*, *outside capture band*, or *already in
your list*. With scanning on, it shows the scan set each selected channel
joins instead. **Select only those that fit** keeps the largest group that can be
received at once. Set the squelch for the new channels in the picker, then
fine-tune each one with its **Auto** button.

### Importing channels from CSV

The first row must be a header. Columns can be in any order, and only a
frequency column is required. The delimiter can be `,`, `;` or tab; decimal
commas (`462,5625`) work, as does UTF-8 or Windows-1252 text. Lines starting
with `#` are ignored.

```csv
name,frequency_mhz,mode,bandwidth_khz,squelch_db,ctcss_hz,volume_pct,pan_pct,enabled
Dispatch,460.1250,FM,12.5,-55,100.0,100,-50,yes
Tower,118.300,AM,8,-60,,120,50,yes
CB 19,27.185,AM,,,,,,yes
```

| Column (aliases) | Meaning |
|---|---|
| `frequency` / `frequency_mhz` / `freq` / `rx_frequency` | Required. Units can be in the header or the cell (`146.52`, `146.52 MHz`, `27185k`, `146520000 Hz`). Plain numbers ≤ 6000 are MHz. |
| `name` / `label` / `alpha_tag` | Defaults to the frequency |
| `mode` | `FM`/`NFM` or `AM`. WFM and digital modes are rejected. |
| `bandwidth` / `bandwidth_khz` / `bw` | Defaults: FM 12.5 kHz (`NFM` → 12.5 kHz), AM 8 kHz |
| `squelch_db`, `hysteresis_db`, `hang_time_s`, `hold_time_s` | dBFS, dB, seconds, seconds |
| `ctcss_hz` / `tone` / `pl` | Standard tone in Hz, or `off` (FM only) |
| `dcs` / `dtcs` / `dpl` | DCS code such as `023`, `D023N`, `754I` (FM only; wins over CTCSS) |
| `dcs_polarity` | `N`, `I` (or `R`) or `either`; overrides a suffix on the code |
| `priority`, `alert` | yes/no |
| `lists` | Channel lists to put the channel in, separated by `\|` (e.g. `Local\|Repeaters`) |
| `deemphasis_us` | `750` (default) or `0`/`off` |
| `volume_pct`, `pan_pct` | 0–200 %, −100 (left) … +100 (right) |
| `enabled`, `record` | yes/no, true/false, 1/0 |
| `audio_device`, `color` | Output device name as shown in the channel dialog; `#rrggbb` |
| `decoders` / `decoder` / `plugins` | Decoder plugins for the channel, by id, separated by `\|` (e.g. `pocsag` or `cw\|dmr`). See [Decoders](#decoders) |

**CHIRP exports** are recognised automatically. For those, `Frequency` is the
receive frequency, `Mode` FM = 25 kHz and NFM = 12.5 kHz, and `Tone` = TSQL uses
`cToneFreq` as tone squelch. `Tone` = DTCS uses `DtcsCode` as DCS squelch, with
the receive polarity taken from the second letter of `DtcsPolarity` (R =
inverted). Cross mode uses the receive half of `CrossMode` (`…->Tone` or
`…->DTCS`, with `RxDtcsCode`). Plain `Tone` (transmit tone only) falls back to
carrier squelch, and `Skip` = S imports the channel disabled. Rows that can't
be used are listed with the reason and skipped. **File → Export channels to
CSV…** writes the same format, so lists round-trip and can be edited in a
spreadsheet.

### View options

| View menu | What it does |
|---|---|
| Theme | The design of the whole program: colours, shapes and fonts of every control, the spectrum, waterfall, meters and timeline. **Original** (the classic look), **Logbook** (a ruled paper logbook with typewritten readouts; a blueprint page in the dark), **Workbench** (test-bench instruments: putty panels, key-cap buttons, fader caps, instrument orange), **Chart Room** (a nautical chart with water tints and chart magenta; a dimmed night chart in the dark), **Signal Box** (railway signalling graphics: hard edges, bold rules, signal red, green and yellow), **Bakelite** (a vintage wireless set: cream dial, walnut, brass and round knobs). Every theme has a light and a dark version |
| Appearance | **Light**, **Dark** or **High contrast**, for whichever theme is chosen. High contrast uses black, white and strong colours for the best legibility (the theme's fonts stay) |
| Fonts… | A font and size for each kind of text: the interface, channel names, numbers and readouts (frequencies, levels, status bar), and logs and decoder text. *Theme's own* follows the theme; the recommended fonts (listed first) come with the program: Alegreya, Alegreya Sans, Courier Prime, Barlow, Barlow Semi Condensed, Chivo Mono, Atkinson Hyperlegible Next and Mono, Archivo, Archivo Narrow, Red Hat Mono, Jost and PT Mono |
| Layout | Spectrum above the channels, or side by side (good for wide screens) |
| Show spectrum / waterfall / channel panel / toolbars / status bar | Hide what you don't need (one panel always stays visible) |
| Streamlined view (Ctrl+M) | Hides the menu bar, toolbars and panel tabs for a clean second-monitor display |
| Compact channel strips | One line per channel, for long lists such as the 40 CB channels |
| Channel labels | Names on the spectrum for all channels, active channels only, or none |
| Waterfall colours | The theme's own, inferno, magma, plasma, viridis, cividis, turbo, grayscale |
| Peak hold | Slowly decaying maximum trace on the spectrum |
| Zoom to channels (Ctrl+=) / Show full band (Ctrl+0) | The mouse wheel zooms and dragging pans too |
| Window mode | **Normal**, **Borderless** (Ctrl+B) or **Full screen** (F11; Esc leaves) |
| Always on top | Keep the scanner above other windows |
| Display settings… | FFT size (1024–8192), spectrum averaging, waterfall speed, automatic or fixed levels |

**Borderless window** removes the title bar and frame, which is handy for a
station display on a second monitor. The menu bar acts as the title bar: drag
its empty area to move the window, and double-click it to maximise. Minimise,
maximise and close buttons sit at its right end. Drag any window edge or corner
to resize.

**Streamlined view** (Ctrl+M, or right-click the spectrum) hides the menu bar,
toolbar and the tab bar above the channel panel. Combined with borderless or
full screen it leaves just the spectrum, waterfall and channels. Everything
stays reachable: Ctrl+M or right-click brings the bars back, and other
shortcuts keep working. A borderless window can be moved by **Alt+dragging**
anywhere in it.

View settings are saved per user (`view.json` next to the last profile),
separately from channel profiles, so sharing a profile doesn't change anyone's
layout.

### How the centre frequency is chosen

The usable part of the capture is about 85% of the sample rate (about
2.04 MHz at 2.4 MS/s). The tuner's anti-alias filter rolls off beyond that.
The dongle also has a spike of LO leakage exactly at the tuned frequency. With
*automatic centre* on (the default), the scanner picks the centre that:

1. keeps every enabled channel inside the usable span, and
2. leaves at least 15 kHz between the DC spike and any channel, and otherwise
   stays close to the middle of the channel group.

If the channels span more than the usable bandwidth, it covers the largest
group that fits, marks the rest as *out of band*, and shows a warning. Turn on
[scanning](#scanning-between-sets-of-channels) (F6) to cover all of them. When
you add, move or enable channels while running, the dongle is retuned
automatically. For IQ file playback, the centre is fixed by the recording.

### Scanning between sets of channels

One tuning covers about 2 MHz. To monitor channels further apart, for example
a 2 m repeater, NOAA weather and FRS, press **⟳ Scan** (F6) in the Scanner
toolbar.

- The channels being monitored (the active list, or all) are split into
  **sets**. Each set is a group of channels that fit in one tuning together.
  Channels close to each other share a set and are still received at the same
  time. The status bar shows the sets; hover over it to see which channels are
  in each one.
- The dongle tunes to one set at a time. While nothing is heard, it moves on
  after the **Speed** time (*seconds per set*). When a channel in the set opens,
  the scanner stays. After the transmission ends, it waits the **Dwell** time
  for a reply before moving on. Both can be changed while it runs.
- The toolbar shows where it is, e.g. `Set 2/3 · 462.556–462.719 MHz · active`.
  Channels in other sets show `scanning · set N` on their strip.
- **⏸ Hold** (F7) stays on the current set. **⏭ Next set** (F8) and
  **⏮ Previous set** (Shift+F8) move by hand, also while holding.
- Channels with CTCSS/DCS tone squelch have their tone checked within about
  0.3 s (CTCSS) or 0.45 s (DCS) of the scanner arriving. When such a channel has
  a carrier, the scanner stays until it knows whether the tone matches, even
  with a short time per set.
  - If the carrier has a different tone or code, the scanner moves on at once.
    It also remembers that carrier, so it doesn't wait for it again on later
    passes, until the channel is seen without a carrier.
- **Priority checks.** Every few seconds the scanner briefly (about 0.25 s)
  looks at the sets holding priority (★) channels, even while it stays on a busy
  set.
  - If a priority channel is active, it stays there.
  - If not, it goes back to where it was. The transmission it interrupted
    carries on in the same recording and log entry, with a short gap.
  - Set the interval in *Radio settings → Scanning → Check priority channels
    every* (default 2 s; *off* disables the checks). There are no checks while
    holding.
- Clicking the spectrum to listen pauses the scan until you stop listening.
- **Radio settings → Scanning** has the same settings and these:
  - *Leave a busy set after*: move on from a set that has been busy this long,
    so a channel that never stops (a weather broadcast, a stuck transmitter)
    can't stop the scan. The default is *never*.
  - *Retune settle time*: samples discarded after each retune. *Automatic* is
    50 ms for USB and 150 ms for rtl_tcp.
- Each set keeps its own waterfall, average and zoom. When the scanner comes
  back to a set, its history is still there.
- Recordings, the log, alerts and priority work as usual for the set being
  received. A transmission still open when the scanner moves on ends at that
  point.

Things to know:

- A transmission on another set is only heard once the scanner gets there. A
  full cycle while quiet takes *sets × time per set* (shown in the status bar).
  Fewer, wider sets (a higher sample rate) and a shorter time per set mean
  fewer missed starts.
- Scanning always picks the centre of each set automatically. The manual centre
  setting is only used without scanning.
- A set the dongle can't tune to (outside the tuner's range) is skipped, with a
  message.
- IQ recordings stop at the next retune, and IQ file playback can't be scanned.

### Squelch

- **Open level** (dBFS): the channel opens when its in-channel power reaches
  this level. Click **Auto** to set it 8 dB above the measured noise floor (the
  grey tick on the meter).
  - Click **Auto** again, without moving the slider, to raise it 1 dB per click.
  - **Shift+click** lowers it 1 dB.
  - Once you've moved the slider, the next click starts from the noise floor
    again.
  - While scanning, a channel waiting in another set uses its last measurement.
- **Hysteresis**: once open, the channel stays open until the signal drops this
  many dB below the open level. This stops it flapping on weak signals.
- **Hang time**: how long the channel stays open after the signal goes away.
  This bridges short fades and pauses in speech.
- **CTCSS** (FM only): when set, the channel only opens if that tone is present.
  The detected tone is shown on the strip for every FM channel either way, which
  helps you find out what tone a channel uses.
  - A tone-squelched channel only checks for *its own* tone, on a short window,
    so it opens about 0.25–0.3 s after the carrier appears.
  - Its audio from key-up is kept meanwhile and played once the tone matches,
    so the first words aren't lost. The channel is then heard about that much
    later, and the recording and log entry start at key-up.
  - To turn this off, untick *Radio settings → Keep the start of tone-squelched
    transmissions*.
- **DCS** (FM only): when set, the channel only opens for that code. Every
  standard code is supported, and the detected code is shown on the strip
  (e.g. `♪ DCS 023N`) and logged. Polarity can be *Normal*, *Inverted* or
  *Either*. Several codes describe the same signal (023 = 340 = 766, and 023
  inverted = 047 normal), so either name works. A DCS-squelched channel opens
  about 0.35–0.45 s after key-up, with the same kept start as CTCSS.
- **Transmission hold** (default 2 s): after the squelch closes, the recording
  and the log entry stay open this long. If the signal returns, for example
  between the dots and dashes of a repeater's morse ID or after a short fade, it
  continues the same WAV file (the gap is written as silence) and the same log
  entry. Set it to 0 to split at every drop.

### SSB and HF

- **USB / LSB** channels receive single sideband.
  - **Bandwidth** is the audio passband, starting 300 Hz from the dial
    frequency: 2.4, 2.7 (default) or 3 kHz.
  - The **AGC** evens out loud and weak stations. It holds the level briefly
    between words, so pauses don't turn into roaring noise.
  - SSB has no carrier between words, so new SSB channels get a 1.5 s squelch
    hang time.
- **Fine tune** (±5 kHz) shifts a channel without changing its frequency. On SSB
  channels it's the **Tune** box on the strip: turn it until voices sound
  natural. It works while listening, without interrupting the recording. Every
  mode has it in the channel dialog and the bulk editor.
- **HF (below 24 MHz)** is outside the standard RTL-SDR tuner's range. In
  *Radio settings → Tuner*, use one of:
  - **Direct sampling:** *Q branch* for the RTL-SDR Blog V3 (or *I branch* for
    modified dongles). *Automatic* switches it on only for tunings below 24
    MHz, so HF and VHF channels can be scanned together.
  - **Upconverter offset**, e.g. 125 MHz for a Ham It Up. You keep entering the
    real frequencies; the dongle is tuned higher.

  The RTL-SDR Blog V4 has an upconverter built in and needs neither.
- **Bias tee** (*Radio → Bias tee*, or Radio settings) puts about 4.5 V on the
  antenna connector of RTL-SDR Blog dongles to power an LNA or active antenna.
  - It asks before switching on, because a DC short can damage the dongle.
  - It's switched off again when receiving stops.
  - Over rtl_tcp it's sent to the server.
- Presets: *SSB calling frequencies* (50.125, 144.200, 222.100 and 432.100 MHz,
  USB; turn on Scan), *CB SSB* (channels 36–40, LSB) and *HF marine distress and
  calling* (USB).
- CSV and CHIRP files can use the modes `USB` and `LSB`, and a `fine_tune_hz`
  column.

### Click to listen

Click anywhere on the spectrum or waterfall to hear that frequency right away,
without adding a channel. You can also right-click → *Listen at…*.

- A bar above the spectrum shows the frequency and the signal level. It has
  controls for mode (guessed from the band: AM for airband and CB, LSB below
  10 MHz, USB up to 30 MHz, otherwise FM) and fine tune.
- **Add as channel…** turns it into a real channel with the same settings.
  **Stop** (or Esc) ends listening.
- Clicking somewhere else moves the listen point.
- The squelch is open, so you hear the noise too. Nothing is logged or recorded.
- While scanning, listening holds the scanner on the current set.

### Decoders

A decoder turns what a channel receives into text. Six come with the program:
[POCSAG](#pocsag-pagers) (pagers), [Morse code](#morse-code-cw), [DMR](#dmr),
[ACARS](#acars) (aircraft data link), [ATIS](#atis) (transmitter IDs) and a
[Signal / SNR](#signal--snr) gauge.
Decoders are [plugins](#writing-plugins), so more can be added.

- **Attach a decoder** in the channel's settings (*Decoders*), or right-click a
  channel → *Decoders*. Select several channels first to attach it to all of
  them. The strip shows the channel's decoders (`⌁ POCSAG`).
- **Results** appear in the decoder's own tab, newest first, with a filter box,
  *Clear* and *Export CSV…*. Rows that raised an alert are highlighted.
  Characters a decoder isn't sure of are underlined with a red wavy line (hover
  over them for a reminder). Each decoder has a *Wrap long text in the table*
  setting.
- **Alerts** follow the same options as channel alerts: a pop-up
  notification, a beep, and a line in *Messages*.
- **Plugins → Plugins…** turns decoders on and off and opens their settings.
  The settings are stored for your user account, not in profiles. A shared
  profile can attach a decoder to a channel, but it can't change what the
  decoder does.
- By default, the Morse and DMR decoders only look at a channel while its
  squelch is open, so noise doesn't produce false results; each has an option to
  decode all the time. POCSAG decodes all the time by default: it finds pager
  signals reliably in noise, and this catches weak pagers that never open the
  squelch.
- Every decoder runs in its own thread, so a slow one can't hold up the audio.
  If one can't keep up, it skips blocks, and *Plugins…* shows how many.

#### POCSAG pagers

![Screenshot: the POCSAG tab - pages received through fades, the damaged parts underlined](docs/screenshot-pocsag.png)

Decodes POCSAG pager messages at 512, 1200 and 2400 baud at once, in either
polarity. Put an FM channel on the paging frequency and attach *POCSAG*. Each
message shows its time, channel, capcode, function, type (numeric, alphanumeric
or tone only), speed, quality (*good*, *fixed N* bits, or *damaged*) and text.

How it gets weak and damaged pages through:

- **Bit timing and soft bits.** A timing loop follows the transmitter's bit clock
  (and its error), each bit is averaged over its whole length, and every bit gets
  a reliability: how clearly it was received, lowered when the signal within the
  bit is noisy (a fade).
- **Errors and erasures.** POCSAG code words (BCH plus a parity bit) have a
  minimum distance of 6, so they can correct 2 wrong bits, or fill in up to 5
  unknown ones, or 1 wrong and 3 unknown. Unreliable bits are treated as unknown
  instead of guessed, and a code word is only trusted when it is the only one
  that close (Forney's generalized distance).
- **What's known about the signal.** Sync words come every 544 bits: one too
  damaged to recognise is assumed to be where it should be, and more wrong bits
  are accepted there than when searching. A word near the idle code word is
  idle, so a page ends cleanly. When several readings are possible, the one that
  is valid text wins (printable characters, ordinary digits, only padding after
  the end-of-message character).
- **Bit slips.** The code is cyclic, so a word read a bit out of step can look
  valid; slips are found by the number of corrections the words need and by
  where the next sync word turns up, and the batch is read again.
- **Pages never mix.** A damaged word is judged by what is around it: it doesn't
  split a message, or join the next page's text onto it. A message whose address
  was lost is still shown, with its capcode as `???????`.

Characters it still isn't sure of are **underlined**; a page with any is marked
*damaged*. A message whose start was lost begins with an underlined `…` (and
one whose end may be missing ends with one). If the pager is received well off the channel's centre, *Messages*
says how far, and which fine tune to set. On a 12.5 kHz channel decoding holds
up to about ±900 Hz off (then one of the two tones falls outside the channel
filter); a 25 kHz channel tolerates much more, at the cost of a little
sensitivity. The hint appears from 600 Hz, before it gets that far.

On a modelled channel (`tests/bench_pocsag.py`) it decodes every page from about
6 dB signal-to-noise ratio in the channel at all three speeds (7 dB at 2400 baud
when the signal is also 800 Hz off and its clock 300 ppm out). Through 40 ms
fades it underlines the damage rather than showing wrong text, and above 6 dB
it practically never shows wrong text without underlining it.

| Setting | |
|---|---|
| Decode | *All the time* (default), *while a signal is above the squelch level*, or *while the squelch is open* |
| Decode 512 / 1200 / 2400 baud | Turn off speeds not used where you listen (saves processing) |
| Error correction | *Best*: soft decisions and erasures, doubtful characters underlined. *Strict*: only the standard 2-bit correction; damaged parts shown as `?` |
| Messages with damaged parts | Show them (underlined) or hide them |
| Message format | *Automatic*: function 0 is numeric and the others alphanumeric (the usual convention). Or always numeric, or always alphanumeric |
| Character set | ASCII, or the German, Swedish/Finnish or Danish/Norwegian letters some pagers send in place of `[ \ ] { \| } ~` |
| Show tone-only pages | Pages without a message |
| Only show capcodes, Hide capcodes | Capcodes or ranges, e.g. `1234567, 2000000-2000999` |
| Hide repeats within (seconds) | The same message to the same capcode again is shown once; a clean repeat replaces a damaged first copy. 0 = show every one |
| Alert on capcodes | Capcodes or ranges |
| Alert on keywords | Words or phrases, e.g. `fire, smoke`. A message containing any of them alerts (any case); optionally *whole words only* |
| Save messages to CSV | One file per day, `pocsag_YYYY-MM-DD.csv`, in *CSV folder* (empty = `<recordings folder>/pocsag`), with date, time, channel, frequency, capcode, function, type, baud, message, quality and the positions of doubtful characters |
| Wrap long text in the table | On by default |

#### Morse code (CW)

Decodes Morse code on any channel: CW on USB/LSB, AM beacons, and the Morse IDs
of FM repeaters. It finds the tone's pitch (300–1500 Hz) and follows the
sending speed (5–60 WPM) by itself. A pause of 3 s starts a new line.

- *Tone pitch* fixes the pitch instead of searching for it (0 = search).
- *Starting speed* is where the speed tracking starts. A message made only of
  dots or only of dashes (`EEE`, `TTT`, `555`, `000`) has no timing to compare
  with, so it's read at this speed. Set it near the expected speed for those.
- *Decode while there is no signal above the squelch* is for weak CW on an SSB
  channel whose squelch is set above it. Normally only audio with a signal above
  the squelch level is decoded, because the noise after an FM carrier drops
  would otherwise look like dots and dashes.

It was tested with machine-sent Morse. Hand-sent Morse with uneven timing may
decode less well, and a signal buried in noise turns into random letters. Long
lines wrap in the table (*Wrap long text in the table*).

#### DMR

Decodes DMR (Tier II), the digital mode of many amateur and business
repeaters. Use an FM channel (12.5 kHz) on the repeater's output, or on a
simplex frequency, and attach *DMR*. Both repeater and direct-mode (simplex,
MS-to-MS) calls are followed.

- **Calls** are listed as they happen: time slot, colour code, group or
  private call, talkgroup (or destination ID), the caller's radio ID, the
  **talker alias** (the operator's name/callsign, when the radio sends it) and
  the duration. Direct-mode calls are shown as *Direct* with no slot.
- **Encrypted calls are flagged** (`encrypted` in the call type) but not
  decrypted — encrypted traffic is scrambled to be private, and this program
  does not break that.
- **Alerts** on talkgroups or radio IDs: e.g. `91, 3100, 3101000-3101999`.
- **The digital buzz is silenced** while a DMR signal is received (*Silence the
  digital noise*, on by default), so it doesn't drown out your other channels.
- Short-data text messages, GPS positions and trunked systems (Capacity Plus,
  Tier III) aren't decoded.

**Voice.** DMR voice is coded with AMBE+2, a proprietary codec, so this program
can't play it on its own. If you have a decoder program that reads 48 kHz
16-bit mono FM discriminator audio on its standard input and writes 16-bit
audio to its standard output, enter its command line under *Voice decoder
command*, with its output sample rate and number of channels. The program is
run directly (not through a shell, so no pipes or redirection). One copy runs
for each DMR channel, up to 4. It starts when DMR is first heard on the channel
and stops when the channel hasn't been received for a minute. Its audio plays
through the channel's volume, pan and output device. Builds of DSD that can
use standard input and output may work: for example, dsd-neo documents `-i -`
and `-o -` for that ([dsd-neo options](https://github.com/arancormonk/dsd-neo/blob/main/docs/cli.md)).
This hasn't been tested here. Only enter programs you trust: the command is
kept in your own settings and never comes from a profile.

#### P25 trunking

Decodes a **P25 control channel** and follows its calls. It works on Phase 1
and Phase 2 systems (Phase 2 voice channels are TDMA; their control channels
are Phase 1), and on C4FM, CQPSK and **simulcast (LSM)** transmitters: the
receiver measures the phase change of each symbol instead of using an FM
discriminator, so the amplitude dips of linear modulation that make simulcast
hard for C4FM receivers don't upset it.

What it decodes from the control channel: the band plans (channel numbers to
frequencies), the system (WACN, system ID), the RFSS and site, adjacent sites,
Motorola patches (supergroups) and every voice grant and grant update: group and
private calls with talkgroup, radio ID, frequency, TDMA slot, and the
**encrypted** and **emergency** flags. The link control sent on voice channels
(TDULC) is decoded too.

**Calls** are listed in the plugin's tab as they happen (time, site,
talkgroup and its name, radio ID, frequency, slot, flags, status, duration):
filter the table with the box above it, and *Export CSV…* saves what's shown.
With *Write a CSV call log* (on by default) each call is also appended to
`p25-calls-YYYY-MM-DD.csv` when it ends, in the *p25* folder of the recordings
folder or a folder you choose: start, end, seconds, system, site, talkgroup,
name, radio ID, frequency, slot, group/private, encrypted, emergency, status.

**Following calls.** Each call is received on its voice channel as a temporary
channel. A receiver that already covers the frequency takes it; otherwise a
receiver set to **follow trunked voice calls** retunes to it. A typical set-up
uses two dongles: the main one on the control channel, the second (Radio > Receivers >
Extra receivers > Add, *Use for: Follow trunked voice calls*) following the
calls. With more call than voice receivers, the talkgroup list decides: a call
with a better priority (1 = highest) takes a receiver from one with a worse
one; locked-out talkgroups are never followed. On Phase 2 both slots of a
carrier are received together, and you hear only the call you want.

**Voice** uses the IMBE (Phase 1) and AMBE+2 (Phase 2) codecs, which are
proprietary, so this program doesn't include them: set **DSD-FME program** to
your own `dsd-fme` executable (e.g. `C:\dsd-fme\dsd-fme.exe`). One copy runs
per followed channel (up to 6). The plugin sends it a clean copy of the symbols
it recovered (over a local TCP connection, as `-i tcp:127.0.0.1:<port>`) and
gets the voice back over local UDP (`-o udp:127.0.0.1:<port>`), with `-f1` for
Phase 1 or `-f2` plus the system's WACN / system ID / NAC (`-X`) for Phase 2,
which uses them to undo the TDMA scrambling (not encryption). Extra options can
be added. Without a decoder program calls are logged and followed but silent.

**Encrypted calls** can't be heard, and nothing is ever decrypted. Choose:
*Mute* (followed and logged, no audio: you see who is talking) or *Ignore*
(logged only, not followed, which keeps your voice receiver for calls you can
hear). Talkgroups RadioReference lists as encrypted can also be locked out in
one click (Radio > Talkgroups & trunking > *Lock out encrypted*).

**Set-up, step by step** (TACN, TN Homeland Security District 7, or any P25
system):

1. On the system's RadioReference page, copy the **talkgroup** table (with its
   header row) and paste it in Radio > Talkgroups & trunking > *Paste from
   RadioReference…*. Set priorities, lock out what you don't want.
2. Copy the **site** table and paste it in the *Sites* tab (*Paste sites from
   RadioReference…*, with the system's name and system ID). Select your nearest
   site and press *Add control channels of selected sites*: a channel is added
   for each control channel, decoded by *P25 trunking*.
3. Radio > Receivers > Extra receivers… > *Add*, *Use for: Follow trunked voice calls* (the
   second dongle's device index).
4. In Plugins → Plugins…, select *P25 trunking* and press *Settings…*: set the
   DSD-FME program and how encrypted calls are handled.
5. Start. The status messages show the system and site once the control
   channel is decoded; calls appear in the *P25 trunking* tab.

If nothing decodes, try *Control channel modulation* (auto switches every few
seconds), check the frequency and PPM correction, and give the control channel
a strong signal. The decoder was checked on off-air TACN recordings (simulcast
CQPSK: link control, adjacent sites, grant updates, Phase 2 TDMA voice channel
sync) and on synthetic control channels; DSD-FME itself couldn't be run in
testing here, so the voice path was tested against a stand-in program.

#### ACARS

Decodes **ACARS** (ARINC 618), the short text messages airliners and ground
stations exchange on the VHF airband: positions, ETAs, gate and fuel reports,
weather, and the ground stations' squitters. Add the *ACARS aircraft data link*
preset (it attaches the decoder), or put an AM channel on 131.550 MHz (131.725
in Europe) and attach *ACARS*. Use a **10 kHz** filter: aircraft transmitters
can be a couple of kHz off frequency, and the default 8 kHz AM filter then cuts
into the signal.

- Each block is listed with its direction (*Down* from the aircraft, *Up* from
  the ground), the aircraft registration, the flight, the label (common ones
  named, e.g. *H1 Message to/from terminal*), the block id (`+` when more blocks
  of the message follow), the message number and the text. Line breaks in the
  text are shown as `⏎`.
- Every block's CRC (the BCS) is checked; up to **two bit errors are
  corrected**, and only when the result also has good parity everywhere, so a
  guess is never shown as a message. Blocks that still fail are hidden, or shown
  with the bad characters underlined if you choose (*Blocks that fail the CRC*).
- Retransmissions of the same block collapse into one row with a count.
- Filters: only some aircraft or flights (`N123*, BA*`), hide labels (e.g.
  `SQ, _d`), hide blocks without text. Alerts on aircraft/flights or on words in
  the text. Optional CSV log, one file per day.

The modem is 2400 bit/s MSK, decided bit by bit against the 2400 Hz tone's
phase, so a noise hit spoils one bit rather than the rest of the block.
Published descriptions of ACARS disagree on how the tones map to bits; the
decoder tries each and keeps only blocks whose CRC checks out. It was tested on
synthetic transmissions, including through this program's own AM receiver
(reliable from about 15 dB carrier-to-noise, with a 200 ppm clock error and a
carrier offset), not yet on off-air recordings. VDL Mode 2 (the newer
136 MHz digital link) is a different system and isn't decoded.

#### ATIS

Decodes **ATIS** (Automatic Transmitter Identification System, ETSI EN 300
698-1) — the 10-digit transmitter identity a radio sends automatically when it
is keyed, on European inland-waterway and some marine VHF channels. Put an FM
channel on the frequency and attach *ATIS*.

- The identity, the 3-digit **MID** (country prefix) and the country are listed
  for each burst, with a quality flag; a telegram whose error check fails is
  shown with its doubtful digits underlined (or hidden, your choice).
- Repeats of the same identity collapse into one row with a count.
- Optionally logs to CSV, and can be limited to chosen MIDs.
- The data link is maritime DSC (ITU-R M.493): 1200-baud FSK with 1300/2100 Hz
  tones. The decoder is validated on synthetic signals (clean to about 4 dB
  SNR, and to ±200 Hz of mistuning).

#### Signal / SNR

A live gauge for every channel the decoder is attached to: the signal strength
(dBFS) and the signal-to-noise ratio in dB, shown as a bar with a peak-hold
marker. The noise floor is learned from the quiet moments between
transmissions. Settings: how fast the noise floor adapts, the gauge's full
scale, and the peak marker. Attach it to the channels you want to watch.

### Audio routing

**Master volume** (toolbar slider, Ctrl+Up / Ctrl+Down) scales every channel.
The speaker button (Ctrl+Shift+M) mutes all channels. Both are saved in the
profile.

Each channel picks an output device. Channels on the same device are mixed.
**Pan** fades the channel between left and right: at centre, both sides play at
full level. **Solo** on any channel mutes every channel that isn't soloed.

### Files

| What | Where / format |
|---|---|
| Profiles | Any `.json` (*File → Save profile*). The last session is saved to `%APPDATA%\SDRScanner\last_profile.json` or `~/.config/SDRScanner/` |
| View settings | `view.json` in the same folder |
| Channel lists | CSV (*File → Import / Export channels*) |
| Transmission recordings | `~/SDRScanner/recordings/` (configurable), `YYYYmmdd_HHMMSS_<channel>_<MHz>.wav` |
| IQ recordings | Same folder, SigMF `cu8` (`.sigmf-data` + `.sigmf-meta`), about 4.8 MB/s at 2.4 MS/s |
| Activity log | *File → Export activity log (CSV)*; its player plays the recordings in the program |
| Recordings storage limit | *Radio → Radio settings*, under the recordings folder (kept in your preferences) |
| Bug reports | `~/SDRScanner/bug-reports/bug-report-<date>-<time>/` (REPORT.md, screenshot.png, report.json, settings.json) and a `.zip` of it (*Help → Report a bug…*, Ctrl+Shift+B) |
| Plugin settings | `plugins.json` next to `last_profile.json` (which plugins are on, and their settings) |
| Your plugins | The `plugins` folder next to `last_profile.json` (*Plugins → Open plugin folder*), a `plugins` folder next to the program, and `SDRSCANNER_PLUGIN_PATH`: `.py` files and plugin folders |
| Decoder results | A decoder tab's *Export CSV…*; POCSAG can also save every message (see [POCSAG](#pocsag-pagers)) |

Supported IQ playback formats: SigMF (`cu8`, `ci8`, `ci16_le`, `cf32_le`); WAV IQ
from SDR#/SDR++/HDSDR (centre frequency read from the `..._146520000Hz_...`
file name); and raw `.cu8`/`.bin` (rtl_sdr), `.cs8`, `.cs16`, `.cf32`/`.cfile`.
Enter the centre frequency and sample rate in settings if the file name doesn't
contain them.

### rtl_tcp

Run `rtl_tcp -a 0.0.0.0 -s 2400000` on the machine with the dongle. Then choose
*rtl_tcp server* in Radio settings and enter its address. Gain, PPM and retuning
all work over the network. rtl_tcp carries 4.8 MB/s at 2.4 MS/s, so use a wired
link or a low sample rate. rtl_tcp has no authentication or encryption, so only
use it on a network you trust.

### Keyboard shortcuts

F5 start/stop · Ctrl+N add channel · Ctrl+P presets · Ctrl+I import CSV ·
Ctrl+O/Ctrl+S open/save profile · Ctrl+L channel lists · Ctrl+1…9 / Ctrl+` monitor a
list / all · Ctrl+A select all · Ctrl+E edit selected · Alt+Up/Down move · Del delete
selected · F6 scan on/off · F7 hold · F8 / Shift+F8 next / previous scan set ·
Ctrl+Up / Ctrl+Down master volume · Ctrl+Shift+M mute all · click the spectrum to
listen (Esc stops) · Shift+click Auto lowers the squelch 1 dB ·
Ctrl+M streamlined view · Ctrl+B borderless · F11 full screen (Esc leaves) ·
Ctrl+Shift+B report a bug ·
Alt+drag move a borderless window · Ctrl+= zoom to channels · Ctrl+0 full band.
They're also listed under *Help → Keyboard shortcuts*.

---

## Writing plugins

**The plugins that come with the program** are folders in the program's own
`plugins/` folder (`plugins/p25`, `plugins/pocsag`, …): one self-contained
project each, with its code, its own `README.md` and its own `tests/`. Each can
become its own git repository: clone (or keep) the repository as a folder of
`plugins/`, and the program loads it. These are on by default; *Plugins →
Plugins… → Reload* loads a bundled plugin's files again after you edit them,
and `python -m pytest plugins/p25` runs one plugin's tests. (In the Windows
download they are in `_internal\plugins\` inside the program's folder.)

A plugin of your own is a Python file in a plugin folder. *Plugins → Open plugin folder*
opens the per-user one:

- Windows: `%APPDATA%\SDRScanner\plugins\`
- Linux: `~/.config/SDRScanner/plugins/`
- macOS: `~/Library/Application Support/SDRScanner/plugins/`

Plugins are also loaded from a `plugins` folder next to the program (when
running from source, that is the repository's own `plugins/`, whose plugins
count as the program's own) and from any folders
listed in the `SDRSCANNER_PLUGIN_PATH` environment variable
(`os.pathsep`-separated). Because a plugin folder is just a Python package, a
third-party plugin can be **its own git repository** cloned into a plugin
folder:

```bash
cd plugins && git clone https://example.com/you/sdrscanner-myplugin.git myplugin
```

Plugin files are loaded when the program starts. A plugin made of several
modules is a folder (a Python package, with `__init__.py`). A new plugin is off
until you turn it on under *Plugins → Plugins…*. Then attach it to channels like
a built-in decoder. If a plugin can't be loaded, *Plugins…* and *Messages* say
why.

> **Plugins are programs.** A plugin runs inside the scanner with your rights:
> it can read and change your files and use the network. Only install plugins
> you trust. The scanner only loads plugins from your plugin folder, and a
> profile can't add one.

This example lists each transmission with its strongest signal level and
alerts when one is louder than a level you choose:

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
| `id`, `name` | Required. The id is stored in channels and settings; the name is shown to the user |
| `description`, `version`, `author` | Shown under *Plugins…* |
| `input` | `"audio"` (default): the channel's demodulated audio, 48 kHz, before the squelch gate. `"discriminator"`: the FM demodulator's raw output (1.0 = the channel's nominal deviation, no de-emphasis or filtering), for data signals on FM channels |
| `modes` | The channel modes it works on. Default `("FM", "AM", "USB", "LSB")` |
| `columns` | `(key, title)` pairs: the plugin gets a tab with a table of the records it publishes |
| `settings` | `Setting(key, label, kind, default, help, choices=…, minimum=…, maximum=…)`, where kind is `"text"`, `"bool"`, `"int"`, `"float"` or `"choice"` (`choices=(("value", "Label"), …)`). The settings form under *Plugins…* is built from these |
| `replaces_audio` | `True` if the plugin can play audio for its channels instead of their own (see `host.play`) |
| `api_version` | The plugin API version it needs (default 1; 2 for what SDR Scanner 0.5.0 added: `deviation_hz`, `_marks`, the helpers, `self_test`). A plugin needing a newer API than the program has isn't loaded |

Methods it can override. All but the last two run on the plugin's own thread:

| Method | Called |
|---|---|
| `start()` / `stop()` | When the plugin starts (turned on, or the program starts) and when it stops |
| `process(block)` | For each block of each attached channel: about 18 blocks a second per channel at 2.4 MS/s (fewer at lower sample rates). Return quickly: a plugin that falls behind skips blocks |
| `channel_removed(channel_id)` | When a channel stops being received (detached, deleted, disabled, or another list or scan set) |
| `settings_changed()` | After the user changes the plugin's settings |
| `create_panel(parent)` | GUI thread. Optional: your own Qt widget for the tab instead of the table. It needs an `add_records(records)` method |
| `wants_audio_for(channel_id)` | Any thread. With `replaces_audio`: whether the plugin plays this channel's audio right now |
| `self_test(run)` | A class method that `--self-test` calls: make a test signal, decode it with `run(samples, mode="FM", settings=None)` (which returns the records), and raise if they're wrong |

`block` has `channel_id`, `channel_name`, `frequency` (Hz), `mode`, `rate`
(48000), `samples` (a float32 NumPy array), `time` (Unix time of the first
sample), `rssi_db` (dBFS), `squelch_open`, `carrier` (a signal above the
squelch level, without the hang time and tone squelch), `start` (the position
of the first sample in the channel's stream: a jump means samples were
skipped), and `deviation_hz` (what 1.0 means in discriminator samples: 2.5 kHz
on 12.5 kHz channels, 5 kHz on 25 kHz ones).

`self.host` gives the plugin:

| | |
|---|---|
| `setting(key)` | The current value of one of its settings |
| `publish(record)` | Adds a row (a dict) to its tab. A record with a `"_key"` replaces the earlier row with the same key, for something that is still going on. `"alert": True` highlights the row. `"_marks": {"message": [(start, end), ...]}` underlines those characters of a column as doubtful |
| `alert(text)` | An alert: notification, beep and *Messages*, as set for channel alerts |
| `message(text)` | A line in *Messages* |
| `play(channel_id, samples, rate)` | Audio played instead of the channel's own (with `replaces_audio`) |
| `data_dir()` | A folder for the plugin's files: `<recordings folder>/<plugin id>` |

`sdrscanner.plugins` also has helpers: `word_wrap_setting(default)` (the
*Wrap long text in the table* setting, which the program applies to the tab),
`parse_ranges("1, 5-9")`, `in_ranges(value, ranges)`, `spans(flags)` (runs of
`True` as `_marks` ranges) and `csv_safe(value)` (a CSV cell a spreadsheet won't
run as a formula).

An exception in a plugin is reported in *Messages* and doesn't stop the
scanner. After 50 failures in a row, the plugin is turned off. Settings are
checked against their kind and limits before the plugin sees them. The
decoders in `plugins/` are complete examples.

**Testing a plugin on its own.** `sdrscanner.plugins.testing` has what a
plugin's tests need: `import_plugin_folder(folder, "name")` (import the plugin's
folder under a name of your choosing, whatever the folder is called),
`FakeHost` and `feed()` (feed blocks straight to the plugin and see what it
publishes), and `run_self_test(PluginClass)` (load it into a plugin manager as
the program does and run its `self_test`). Each bundled plugin's
`tests/conftest.py` shows the three lines that set this up.

**Distributing a plugin.** A plugin that imports nothing from `sdrscanner`
except `sdrscanner.plugins` can be shared on its own: as a `.py` file or a
folder to put in the plugin folder, or as a Python package that declares an
entry point (then it is found when installed with `pip`, running from source):

```toml
[project.entry-points."sdrscanner.plugins"]
level_log = "level_log:LevelLog"
```

The bundled plugins are written that way, one self-contained package each, so
each can be its own project; a test checks that each still works when copied
into a plugin folder on its own.

Running from source, a plugin can use any installed package. The Windows
build includes NumPy, SciPy (signal processing), PySide6 and the commonly used
parts of the Python standard library (including `json`, `csv`, `sqlite3`,
`socket`, `urllib.request` and `smtplib`).

## How it works

```
 reader thread                 DSP thread                                       audio callbacks
 ┌───────────┐  chunks   ┌────────────────────────────────────────────────┐   ┌──────────────┐
 │ RTL-SDR / ├──────────►│ FFT (shared) ─► all channels as matrix rows:   ├──►│ jitter buffer│─► device 1
 │ rtl_tcp / │  queue    │   bin select ×H ─► batched IFFT (= 48 kHz)     │   │ per device   │─► device 2
 │ IQ file   │           │   ─► FM discriminator / AM envelope / SSB, AGC │   └──────────────┘
 └───────────┘           │   ─► CTCSS, squelch, de-emphasis, voice BPF    │
                         │   ─► volume/pan mix per device, WAV, log       │
                         └────────────────────────────────────────────────┘
                                        │ snapshots (25 Hz)
                                        ▼
                                  Qt GUI thread
```

- **Channelizer** (`sdrscanner/dsp.py`): an overlap-save fast-convolution
  filter bank. One FFT of the wideband signal (51 200 points at 2.4 MS/s, 75%
  hop) is shared by all channels. Each channel takes the bins around its
  frequency and applies its channel filter, and then one 1024-point inverse FFT
  per channel extracts, filters and decimates it straight to 48 kHz. A per-frame
  phase correction and a fine NCO make the result identical to a continuous
  mixer, so there are no clicks at block boundaries.
- **Channel bank**: every channel is a row of the same matrices (batched IFFT,
  discriminator, filters, CTCSS detector), so the per-frame cost barely depends
  on the channel count. In testing, all 40 CB channels used about 15% of one
  CPU core at 2.4 MS/s, or about 20% with the GUI running.
  Adding or removing a channel keeps every other channel's filter state, so
  nothing glitches.
- **FM**: quadrature discriminator, then 750 µs de-emphasis (switchable), then
  a 300–3000 Hz voice band-pass, which also removes the CTCSS tone.
- **AM**: envelope detector divided by a tracked carrier level. That AGC makes
  the output level depend only on modulation depth, not signal strength. Then
  the same voice band-pass.
- **SSB**: each SSB channel's filter is the low-pass shifted onto one sideband
  (300 Hz to 300 Hz + bandwidth above or below the dial frequency), so the other
  sideband is rejected by about 70 dB in the same fast-convolution step. The
  audio is then just the real part.
  - The AGC follows the peak level: it attacks at once, holds for 0.6 s, then
    releases at 12 dB/s.
  - Fine tune moves a channel's FFT bins and NCO in place, without rebuilding
    it, so a recording carries on while you tune.
- **CTCSS**: the discriminator output is low-passed and decimated to 3 kHz into
  a ring buffer. The 51 standard tones are measured over a 0.5 s window, and a
  tone is accepted only when it dominates the sub-audio band in several
  estimates in a row.
- **DCS** (`sdrscanner/dcs.py`): a code word is a 23-bit Golay (23,12) word: the
  9-bit code with the fixed bits `100`, plus 11 check bits from generator 0xC75
  (DCS 023 = 0x763813). It is sent continuously, least significant bit first,
  at 134.4 bit/s.
  - The detector slices the last 0.75 s of the sub-audio stream into bits at six
    clock phases and looks up every 23-bit window in a sorted table of all 2392
    rotations of the 104 standard codes. This is vectorised across channels.
  - A clean stream matches on every window, so a code is reported after at
    least 23 agreeing windows in two consecutive checks. Noise matches about
    0.03% of windows, so false codes are effectively impossible.
  - Polarity convention: *normal* means a 1 bit raises the carrier frequency.
- **Fast tone squelch**: a channel with tone squelch only needs to know whether
  *its* tone or code is there. Every 32 ms it checks just that, and the channel
  opens after two agreeing checks in a row. The full detectors keep running and
  can veto it.
  - CTCSS: on a 0.25–0.3 s window, is the wanted tone the strongest of the 51
    tones, and does it dominate the sub-audio band?
  - DCS: do at least 12 bit windows of the last 0.35–0.75 s match the wanted
    code?
  - A clearly different tone or code is recognised just as fast, which ends the
    scanner's wait.
  - Until the tone is accepted, the channel's audio is kept (up to 1.5 s). It is
    then played through a short delay line, so nothing is lost.
- **Scanning** (`sdrscanner/planner.py`, `sdrscanner/scan.py`):
  - `plan_scan` sorts the channels by frequency and fills each set with every
    remaining channel that fits in the usable span above the lowest one. If the
    DC spike would land on a channel, the set gives up its highest channels.
  - After every block of samples, the DSP thread runs the scan state machine
    (listen → active → dwell). It counts *received* samples, not wall-clock
    time, so a busy computer doesn't shorten a visit.
  - To move on, it ends the set's open transmissions and sends the reader thread
    a numbered retune request. The reader retunes, throws away the settle
    time's worth of samples, and tags every later chunk with the request
    number. Chunks taken before the retune are dropped.
  - The channel bank is then rebuilt for the new set. Filter designs are
    cached, so a rebuild takes about a millisecond.
- **Threads**: the USB/network/file reader, the DSP, and each PortAudio
  callback run off the GUI thread. The GUI polls a snapshot 25 times a second
  and never blocks. If the DSP falls behind, the oldest chunks are dropped and
  counted in the status bar.
- **Disconnects**: if the dongle is unplugged or the rtl_tcp connection drops,
  the status changes to "waiting for source". The reader retries every 2 s and
  carries on when the device is back.

## Security notes

Profiles, channel CSVs, IQ recordings and rtl_tcp streams may come from other
people, so they are treated as untrusted input:

- **Size limits.** Profiles are capped at 5 MB, CSVs at 2 MB / 2000 rows, SigMF
  metadata at 1 MB, and profiles at 256 channels.
- **Validation.** Every number must be finite and is clamped to a sane range.
  Absurd IQ sample rates are refused, so a crafted file can't trigger a huge
  allocation.
- **Text.** Names and other strings (channel names, list names) are
  length-limited, and control and bidi characters are stripped. DCS codes must
  be valid octal codes. Lists may only reference existing channels, and there
  are at most 64 lists.
- **Malformed files** produce an error message, never a crash. Drag-and-drop
  data is validated against the channels on screen.
- **No HTML.** User-supplied text (channel names, device names, file names) is
  never rendered as HTML in the interface.
- **Exported CSVs** neutralise spreadsheet formula injection: cells starting
  with `=`, `+`, `-`, `@` and similar get a leading `'`.
- **Recordings.** File names are reduced to a safe fragment (no path
  separators), so a channel name can't write outside the recordings folder.
  Existing files are never overwritten.
- **DLLs.** A user-supplied `librtlsdr` is only loaded from the application's
  own folder, never the current directory.
- **No code execution from data.** The program never runs shell commands and
  never evaluates or unpickles data (the only pickled data is what passes between
  the program and a plugin you chose to run in its own process). The only programs it can start are the
  DMR and P25 voice decoders you enter yourself, run without a shell. The P25 decoder program talks to
  this program over two sockets bound to 127.0.0.1 (a random port each), which accept connections and
  datagrams from this computer only; no keys or other secrets are ever passed to it.
- **Plugins** are code, and run with your rights. They are only loaded from the
  program's own `plugins/` folder (on by default) and your plugin folders (new
  ones start turned off). Plugin settings (including
  the DMR and P25 decoder programs) live in your user settings, never in profiles. A
  profile can only list which decoders a channel uses. Plugin settings are
  checked against each setting's type and limits, and plugin records are shown
  as plain text.
- **CI.** The release workflow uses only GitHub's own actions and the `gh` CLI.
  The release tag is validated and passed through environment variables, never
  inlined into scripts.

- **Network features are yours, not a profile's.** Everything that sends data
  off the computer, listens for connections or deletes files - streams, alerts,
  the web API, recording clean-up, map tiles, the plugin index - is set in your
  own preferences (`prefs.json`, readable only by you), never in a profile
  someone gives you, and all of it is off until you turn it on.
- **Web API.** Listens on 127.0.0.1 unless you allow other computers; every call
  needs the access token (compared in constant time; repeated wrong tokens are
  refused for a minute); the Host header must name this computer while it is
  local-only (stops DNS rebinding) and cross-origin requests are refused; the
  web page uses a strict Content-Security-Policy and shows all data as plain
  text; request bodies, WebSocket frames and connections are limited; controls
  are checked against a fixed list. It is plain HTTP: allowing other computers
  is for networks you trust (or put it behind an HTTPS proxy).
- **Alerts.** Webhooks need https (plain http only to this computer or the local
  network) and never follow redirects; e-mail uses TLS and refuses to send a
  password without it.
- **Plugin hub.** https only, size limits, the SHA-256 from the index must
  match, archives are unpacked safely (no paths outside the plugin folder, no
  links, only expected file types), built-in plugin names can't be replaced, and
  you confirm each install, seeing where it comes from and what it declares.
- **Decoded data is untrusted.** Text from the air (APRS comments, ship names,
  RDS text, talker aliases...) is length-limited and shown as plain text;
  decoders bound the work and memory a hostile or noisy signal can cause.
- **Out-of-process plugins** protect the program from a plugin that crashes or
  hangs; they are not a security sandbox.

Still worth knowing: rtl_tcp is an unauthenticated plain-TCP protocol, and a
shared profile can point the source (rtl_tcp, SpyServer, KiwiSDR, SoapyRemote)
at someone else's server. A shared
profile can set a recordings folder, and recordings (`.wav`/`.sigmf-*` files)
are then written there.

## Development

```bash
pip install -r requirements-dev.txt
```
```bash
python -m pytest
```

The suite has 434 tests:

- **DSP**: tone recovery at every supported sample rate, FM and AM including
  AGC, mixed multi-channel banks, seamless bank rebuilds, adjacent-channel
  rejection, squelch and CTCSS.
- **DCS**: the published 023 codeword, table structure, documented inversion
  and rotation aliases, parsing, decoding in noise, no false codes, and tone
  squelch with right, wrong and either polarity.
- **Planner and config validation**, including fuzzed and hostile profiles.
- **CSV import/export**, including CHIRP files and a fuzzer.
- **Presets**.
- **Every IQ file format**, including a corrupt-WAV fuzzer.
- **rtl_tcp** against a fake server, including reconnects.
- **Engine behaviour** under live channel edits and retuning, audio routing
  (pan, mute, solo), priority ducking, temporary mutes, channel lists,
  transmission hold (merging and splitting), DCS end to end, IQ record and
  playback, and restarts.
- **Security regressions**.
- **Plugins**: loading users' plugin files and folders and installed packages
  (and reporting broken ones), the README example, settings validation, profiles
  that try to configure plugins, error isolation, slow plugins, audio from
  plugins, lost-sample detection, and each built-in decoder working on its own
  from a plugin folder (and importing only the plugin API).
- **Decoders**: POCSAG's errors-and-erasures decoding against its guarantees,
  weak, mistuned and fading signals on a modelled radio channel (no wrong text,
  no pages from noise), the sync flywheel, bit slips, damaged idle and address
  words, content-based choices, every setting and the CSV file; Morse at
  5–60 WPM, in noise, and messages of only dots or dashes;
  DMR error-correcting codes against published values, repeater and direct
  (simplex) mode, talker-alias text (8-bit, UTF-8 and UTF-16), encrypted calls
  flagged but never decrypted, noise, clock error, call tracking, alerts and a
  voice decoder program; ATIS end to end (the M.493 symbol code, the AFSK modem,
  decoding through noise and mistuning, and no telegrams from noise); and the
  Signal / SNR meter's noise-floor tracker and gauge; ACARS (the CRC and its
  error locator, every described tone-to-bit mapping, noise and clock error,
  one- and two-bit correction, no blocks from noise, a transmission through
  the program's AM receiver, filters, alerts, repeats, CSV and long
  transmissions without losing or doubling blocks).
  An end-to-end run decodes a pager, a DMR repeater and a repeater's Morse ID
  through the whole receiver, and checks that the DMR buzz is silenced.
- **Headless GUI tests**: window modes, the streamlined view and Alt+drag, view
  options, picker, selection, drag reordering (including within a list), bulk
  edit, channel lists, alerts, learning tones, last heard, playing recordings
  from the log, HTML escaping, and the Plugins menu, dialog, settings forms and
  decoder tabs.

On a headless Linux box, run with `QT_QPA_PLATFORM=offscreen`.

`python tests/bench_pocsag.py` measures the POCSAG decoder on the modelled radio
channel: how many pages come through correct, marked, wrong or not at all, at a
range of signal-to-noise ratios, mistuned, with clock error and with fades.

### Building the Windows .exe

From PowerShell in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

The script:
1. creates a clean `.venv-build` environment and installs the dependencies
   plus PyInstaller;
2. builds `dist\SDRScanner\SDRScanner.exe` from `packaging\sdrscanner.spec`;
3. runs the exe's self-test;
4. zips the folder to `dist\SDRScanner-<version>-win64.zip`.

Add `-OneFile` for a single `SDRScanner.exe`. It starts slower because it
unpacks itself on every launch, and antivirus flags it more often.

The bundle includes Python, Qt, NumPy/SciPy, PortAudio (from `sounddevice`) and
librtlsdr (from `pyrtlsdrlib`, with libusb statically linked). Users only need
the Zadig driver.

The *Windows build* GitHub Actions workflow (`.github/workflows/windows-build.yml`)
does the same on every push and pull request. It runs the test suite on
Windows, builds the exe, runs its self-test, and uploads the zip as an
artifact.

To publish a GitHub release with the zip, either push a tag such as `v0.7.0`,
or run the workflow manually on `main` (*Actions → Windows build → Run
workflow*) with *release_tag* set. A manual run creates the tag for you. In both
cases the tag must match the app version. When you bump the version, update
`sdrscanner/__init__.py`, `pyproject.toml` and `packaging/version_info.txt`
(a test checks they agree).

`--self-test` checks the FM, AM and SSB DSP chain, PortAudio, librtlsdr loading,
scanning (with a simulated radio), the decoders (a pager message, a Morse word
and a DMR call, plus a plugin loaded from a file), and the GUI with an IQ
playback run. No dongle or sound card is needed. It exits non-zero on failure,
and because the exe has no console window, it writes its report to the file
you name.

Package layout:

```
sdrscanner/
  config.py      data model, validation, JSON profiles
  planner.py     centre-frequency selection, DC-spike avoidance, band warnings
  dsp.py         channelizer, channel bank (FM/AM demod, CTCSS, squelch), spectrum
  sources.py     RTL-SDR, rtl_tcp, IQ file sources
  audio.py       per-device output streams, jitter buffer, pan law
  activity.py    activity events, CSV export, WAV + IQ recorders
  channel_io.py  channel CSV import (native + CHIRP) and export
  presets.py     built-in channel lists
  engine.py      reader/DSP threads, retuning, mixing, GUI snapshots
  native.py      librtlsdr DLL discovery (user-supplied DLL overrides the bundled one)
  selftest.py    --self-test installation check
  plugins/       plugin API (api.py), loading and running plugins (manager.py), test helpers (testing.py)
  gui/           PySide6 + pyqtgraph interface (main window, spectrum, picker, themes, view settings, plugins)
  tools/gen_iq.py  synthetic multi-channel FM/AM test-signal generator
plugins/         the plugins that come with the program, one project each (code, README, tests/):
  p25/           P25 trunking (control channel, grants, follow, DSD-FME voice)
  pocsag/        receiver (bit clock, soft bits), framer (sync, slips), code (errors and erasures), text
  dmr/ cw/ acars/ adsb/ ais/ aprs/ atis/ dsc/ flex/ ism/ rds/ tones/ …
packaging/       PyInstaller spec, launcher, icon, Windows build script
```

## Troubleshooting

**Reporting a problem:** *Help → Report a bug…* (Ctrl+Shift+B) saves your
description, a screenshot, the logs and the settings (without passwords, tokens
or e-mail addresses) in one folder; attach its REPORT.md and screenshot.png, or
its .zip, to a GitHub issue or a chat with Claude.

| Symptom | Fix |
|---|---|
| "librtlsdr could not be loaded" | Install `pyrtlsdr[lib]`, or put `librtlsdr.dll`/`rtlsdr.dll` + `libusb-1.0.dll` next to `SDRScanner.exe` / `run_scanner.bat` (Windows). On Linux install `librtlsdr0`. Run `--self-test` to see which library is picked up. |
| "Cannot open RTL-SDR #0" (retrying) | Windows: redo the Zadig step for Interface 0. Linux: blacklist `dvb_usb_rtl28xxu` and check udev permissions. Close other SDR programs, since only one can use the dongle. |
| Channels are a few kHz off | Set *Frequency correction (ppm)*. Tune a known signal and adjust until it sits centred in its marker. |
| Preset channels show "out of band" | The list spans more than one capture (FRS, GMRS, MURS). In the picker, use **Select only those that fit**, or raise the sample rate. |
| Nothing on CB / 27 MHz | Your tuner must reach 27 MHz (R820T/R828D do; E4000 starts at about 52 MHz). Use a suitable HF/CB antenna. |
| Choppy audio, "dropped" counter rising | Lower the sample rate, use fewer channels, or close CPU-heavy programs. Check the *DSP load* figure in the status bar. |
| Image of a strong signal mirrored around the centre | This is RTL-SDR IQ imbalance. Lower the gain, or move the channel by changing the manual centre. |
| Borderless window is hard to grab | Drag the empty part of the menu bar, Alt+drag anywhere, or press Ctrl+B to get the normal frame back. |
| The menus have disappeared | Streamlined view is on: press Ctrl+M or right-click the spectrum. |
| A known DCS channel never opens | Set its polarity to *Either polarity*. Some radios invert the code. Also check the strip's detected code (`♪ DCS …`). |
| One transmission makes several recordings | Raise the channel's *Transmission hold* (bulk editor → *Transmission hold* for many channels at once). |
| "Audio disabled: PortAudio library not found" (Linux) | `sudo apt install libportaudio2` |
