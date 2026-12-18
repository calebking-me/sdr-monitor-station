# Changelog

What changed in each release of SDR Scanner. Downloads are on the
[Releases](https://github.com/calebking-me/sdr-monitor-station/releases) page;
the [README](README.md) describes the program as it is now.

## 0.9.6

- **NXDN decoder.** A new *NXDN* plugin, modelled on *P25 trunking*: NXDN48
  (Kenwood NEXEDGE 4800, 6.25 kHz) and NXDN96 (12.5 kHz), Type-C trunking control
  channels and conventional channels. It lists calls (talkgroup or unit called,
  calling unit, channel and frequency, emergency, encryption type and key ID) in
  its tab and a daily CSV file, follows trunked calls on a spare dongle using
  your channel plan, reads the calls' signalling on the traffic channel, plays
  the voice through your own DSD-FME (on followed calls and conventional
  channels), mutes or ignores encrypted calls, and has an Advanced mode (site,
  service, control channel, adjacent site, registration rows). The control
  channel decoding was checked on an off-air NEXEDGE 4800 recording; traffic
  channels and NXDN96 so far only with synthetic signals.
- **P25 Advanced mode.** A new setting of the *P25 trunking* decoder gathers all
  the metadata a system sends in the clear, with a tick box per kind:
  - talkgroup affiliations and location registrations;
  - registrations, registration requests and deregistrations;
  - status updates and queries, short messages, call alerts, radio unit monitor,
    radio checks, inhibits, uninhibits and detaches, radio-to-radio call requests;
  - data (SNDCP) channel grants and pages, telephone interconnect calls;
  - acknowledged, queued and denied requests, with the service and the reason;
  - system information: the system's clock and time zone (and how far it is from
    this computer's), services, this and adjacent sites, secondary control and
    data channels, band plans, patches, the Motorola station call sign;
  - call details: priority, service options, channel number, system, NAC, and on
    Phase 1 voice channels the encryption algorithm and key ID, from the voice
    frames' header and encryption sync (experimental; shown only, never used to
    mute);
  - messages it doesn't know, as hex.

  Each activity is one row, counted when it repeats; system broadcasts appear
  again only when they change. With the CSV call log on, the rows also go to a
  daily `p25-events-YYYY-MM-DD.csv`. Link control on terminators is decoded more
  fully too (status, messages, call alerts, radio commands, phone calls,
  secondary control channels).
- **Choose a decoder table's columns:** right-click the column titles. The choice
  is kept, and *Export CSV…* writes the columns on screen.
- **Plugin API 5:** `Plugin.visible_columns()` picks the columns to show for the
  current settings; `Plugin.trunking` adds the program's trunking tabs to a
  plugin's settings, with `lookup("system", …)`, talkgroup and site lookups per
  system, and `follow(…, system=…)`; `host.status()` sets status lines at the
  top of the plugin's tab.
- **System configurations for trunking.** *Radio → Talkgroups & trunking* moved to
  tabs in the settings of the *P25 trunking*, *NXDN* and *DMR* decoders
  (*Plugins → Plugins… → Settings…*): *Systems*, *Talkgroups*, *Sites* (NXDN:
  *Channel plans*) and *Following*. Talkgroups and sites are now named lists, and
  a system configuration pairs one talkgroup list with one site list, so several
  systems can be set up at once; each control channel uses the configuration its
  frequency or system ID belongs to, and new talkgroups are added to its list.
  Earlier profiles' talkgroups and sites become the first configuration.
- Edit several talkgroups or sites at once (select them, *Edit selected…*; only the
  ticked settings change), change a talkgroup's number, and *Export CSV…* for
  talkgroup and site lists (the files import back as they were).
- **NXDN channel plans from RadioReference.** The *Channel plan* setting became the
  *Channel plans* tab: paste a site's frequencies as copied from RadioReference
  (`453.400c 452.4375 453.125 …`, numbered in the order given, `c` for the control
  channel) or a whole site table. Each control channel uses its own site's plan.
  RadioReference doesn't give NXDN channel numbers, so the tab shows the number
  the control channel gives itself and warns when the plan disagrees.
- A talkgroup missing from the list is no longer followed when *Follow unknown
  talkgroups* is off and *Add talkgroups not in the list* is off too.
- **Decoder status on its tab.** *NXDN* and *P25 trunking* show their status at the
  top of their tab instead of in *Messages*: what each channel is (looking for
  frames, NXDN48 control channel, P25 control channel and its modulation), the
  system, site and RAN or NAC, the channel plan or system configuration in use,
  and what is missing (channels not in the plan, the DSD-FME program). Problems
  still go to *Messages* too. Plugins set these lines with `host.status()`.
- Fix: in plugin settings, apostrophes and some other characters in the help
  text showed as codes ("can&#x27;t" instead of "can't").
- Fix: on a channel with a CTCSS tone or DCS code, a transmission with the right
  tone played its first fraction of a second over and over instead of the rest
  of the transmission, and kept looping after it ended. This happened with
  "Keep the start of tone-squelched transmissions" on, which is the default.

## 0.9.5

- **Transcription works out of the box.** Vosk, the speech recogniser, now comes
  with the program (with `cffi`, which loads it), so the *Transcription* decoder
  needs nothing installed. In its settings (*Plugins → Plugins… → Transcription →
  Settings…*), **Download model…** lists the speech models from alphacephei.com
  (opened on your computer's language; small ones first), downloads the one you
  pick into the plugin's folder, checks it against the list's MD5 sum and unpacks
  it safely. Or choose the folder of a model you already have with **Browse…**.
  See [Transcription](README.md#transcription).
- **Plugin API 4:** a *folder* setting (with *Browse…*) and a button beside any
  setting that runs the plugin's own code, e.g. to download something, and can
  fill the setting in. See [Writing plugins](README.md#writing-plugins).
- **Themes and Appearance, the right way round.** *View → Theme* now picks the
  design (Original or one of the five below) and *View → Appearance* picks
  Light, Dark or High contrast **for that theme**: every theme has a light and a
  dark version, so switching between light and dark no longer throws the theme
  away. Your 0.9.4 choice carries over.
- **Five new themes** that take their look from radio's paper-and-hardware past
  rather than neon-on-black screens: **Logbook**, **Workbench**, **Chart Room**,
  **Signal Box** and **Bakelite**. Each has its own fonts, shapes (ruled rows,
  key caps, round knobs, hard-edged blocks…) and waterfall colours in both light
  and dark.
- **New fonts** come with the program (Alegreya, Courier Prime, Barlow, Chivo
  Mono, Atkinson Hyperlegible, Archivo, Red Hat Mono, Jost, PT Mono; all under
  the SIL Open Font License). *View → Fonts…* lists them first as recommended.
- **A rewritten README**, and this changelog.
- Fixes: a status-bar message could be drawn over the receiver readouts; wide
  readout fonts clipped the squelch and pan values on the channel rows; every
  right-click menu stayed in memory, so theme changes got slower the longer the
  program ran.

## 0.9.4

- **Appearances** (*View → Appearance*): five new looks besides the **Original**,
  each restyling every part of the program (menus, toolbar, tabs, buttons,
  fields, sliders, tables, scrollbars, channel rows, spectrum, waterfall, meters
  and timeline; replaced by new designs in 0.9.5): **Tidepool**, **Meadow Morning**, **Mission Control**,
  **Midnight Mica** and **Sunset Arcade**.
- **Fonts** (*View → Fonts…*): choose the font and size of each kind of text:
  the interface, channel names, numbers and readouts, and logs and decoder text.
  The fonts the appearances use come with the program.

## 0.9.3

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
  [Writing plugins](README.md#writing-plugins)). They are still on by default, ship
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

## 0.9.2

- **Two dongles with P25 fixed.** With an extra receiver, each receiver's report of
  its own channels made every decoder drop the other receiver's channels many times
  a second: a P25 control channel lost its band plan before the next call
  ("band plan not received yet"), calls were ended and restarted, and the voice
  dongle's calls were dropped. Decoders on any receiver keep their state now.
- **P25 CSV log:** the folder is created once instead of checked before every call,
  a folder pasted with quotes works, and if the log can't be written the message
  names the file.

## 0.9.1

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

## 0.9

- **P25 trunking.** A new *P25 trunking* decoder reads P25 control channels
  (Phase 1 and Phase 2 systems; C4FM, CQPSK and simulcast) and follows the calls:
  a second dongle set to *follow trunked voice calls* retunes to each call while
  the first stays on the control channel. Voice is played through your own
  **DSD-FME** program. There's a call log in the plugin's tab, a daily **CSV call
  log**, and **encrypted calls muted or ignored** (your choice). See
  [P25 trunking](README.md#p25-trunking).
- **RadioReference.** Paste talkgroups and sites copied from a RadioReference
  system page (Radio > Talkgroups & trunking): names, categories, encrypted
  talkgroups (with one-click lock-out), site names in the call log, and the
  sites' control channels added as channels.

## 0.8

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
not decoded (no voice, no messages; P25 is decoded by *P25 trunking*, from 0.9); FLEX page contents and specific ISM sensor
formats are not decoded yet; Capacity Plus is recognised but not followed.
Nothing is ever decrypted, and the program never transmits.

Out of scope: D-STAR, encrypted traffic and transmit. DMR calls are decoded,
but DMR voice audio needs a separate decoder program (see [DMR](README.md#dmr));
encrypted voice is flagged, never decrypted.
