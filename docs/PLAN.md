# Implementation plan: the ROADMAP, plus a signal-averaging plugin

This plan turns all 50 items in [ROADMAP.md](ROADMAP.md) into work, plus
**#51: an averaging signal-level meter** (for aiming antennas). The order
follows dependencies: the shared foundations come first, because several
features sit on top of them.

Ground rules for every phase:

- Commit at the end of each phase, with the full test suite green.
- Every feature gets tests. Where real hardware, real servers or off-air
  signals are needed, tests use simulators, fakes or synthetic signals, and the
  matching GitHub issue says so.
- Anything that opens a network port, sends data off the machine or looks
  things up online is **off by default**. Servers listen on localhost only and
  require a token.
- Hard lines don't move: no decryption, no bundled proprietary voice codec, no
  transmitting.

## Phase 0: foundations

| Piece | What it adds | Needed by |
|---|---|---|
| Per-channel audio chain | A post-demodulation processing stage per channel (state kept across frames and bank rebuilds) | #1, #5, #6, #7, #36, #39 |
| Per-channel DSP settings | New `ChannelConfig` fields (NR, notches, NB, EQ, VAD, priority weight, lockout), validated like the existing ones | Phases 1–2 |
| Plugin API v3 | IQ input (narrowed around the channel, or the whole capture) for wideband decoders; positions output for the map; a "follow this frequency" request for trunking; a plugin can declare permissions | #18, #28, #31, #34, #40, #49 |
| Event bus | One place where activity, decodes and alerts are published, so the SQLite logger, metrics, API and alert plugins all subscribe instead of each hooking the engine | #41–#46 |

## Phase 1: signal quality (#1–#9)

- **#1 Audio NR**: per-channel spectral-subtraction denoiser (STFT, a noise estimate that keeps adapting).
- **#2 IF NR**: per-channel complex-baseband spectral gating before the detector.
- **#3 Auto-notch**: LMS adaptive line enhancer that removes steady tones from the audio.
- **#4 Manual notches**: up to four biquad notches per channel (frequency, width, depth).
- **#5 Noise blanker**: impulse detection on the channel IQ, blanking with interpolation.
- **#6 EQ and loudness**: 3-band EQ plus slow per-channel loudness levelling.
- **#7 Voice squelch**: a voice-activity detector (energy, spectral flatness, voicing) as an extra gate.
- **#8 Calibration**: ppm measurement against a reference carrier, IQ-imbalance and DC correction.
- **#9 Spur blacklist**: frequencies the squelch, search and scanner ignore. Can be learned from an "empty band" capture.

## Phase 2: scanning and discovery (#13–#17)

- **#13 Search mode**: sweep a range in capture-sized steps, find peaks above the noise floor, and log hits.
- **#14 Discoveries → channels**: create channels from hits, with mode and bandwidth guessed and CTCSS/DCS measured.
- **#15 Lockouts**: per-channel and per-frequency, temporary (this session) or permanent.
- **#16 Per-channel priority, dwell and weighting**: per-channel weighting feeds into the scan controller's timing.
- **#17 Scheduling**: time-of-day rules that start/stop the receiver, switch lists or change scan settings.

## Phase 3: audio and recording (#35–#39)

- **#35 Streaming**: UDP/RTP PCM, Icecast (Ogg), and a choice of output device for virtual cables. Mumble/Discord are reached via the virtual cable.
- **#36 Instant replay**: a ring buffer per channel and a "replay last N s" action.
- **#37 Formats and retention**: FLAC and Opus/Ogg via libsndfile, plus a size- or age-based cleanup policy.
- **#38 Transcription**: an optional plugin using a locally installed engine (faster-whisper or Vosk), with keyword alerts. No model is bundled.
- **#39 Pre/post-roll and triggers**: a configurable pre-roll from the ring buffer, post-roll, and decoder-triggered recording.

## Phase 4: data and analytics (#40–#43)

- **#40 Map view**: positions from decoders (ACARS, ADS-B, AIS, APRS, radiosondes, DSC) with tracks. Offline by default; OpenStreetMap tiles are opt-in.
- **#41 Statistics**: hourly/daily heatmaps, airtime and counts per channel and talkgroup.
- **#42 SQLite and metrics**: an SQLite activity/decode log, plus a Prometheus `/metrics` endpoint (localhost only).
- **#43 Lookups**: aircraft (ICAO 24-bit address → country, registration patterns), MMSI → country, and callsign prefix → country, all offline. Online lookups are opt-in only.

## Phase 5: remote control and alerting (#44–#46)

- **#45 API**: an HTTP REST and WebSocket server (stdlib only), token-authenticated and on localhost by default.
- **#44 Headless and web UI**: `--headless` runs the engine without Qt. The browser UI shows channels, activity and decodes, with live audio over WebSocket.
- **#46 Alerts out**: a plugin sending MQTT 3.1.1 (built in, no dependency), webhooks, Telegram and email (SMTP).

## Phase 6: hardware and sources (#10–#12)

- **#10 SoapySDR**: a source that uses the SoapySDR Python bindings when they are installed. Not in the Windows build, which says so.
- **#11 Multiple dongles**: several sources run at once, each with its own reader and DSP thread. Channels are assigned to receivers automatically by frequency.
- **#12 Remote sources**: a SpyServer client (native protocol) and a KiwiSDR client (WebSocket, IQ mode). SoapyRemote works through #10.

## Phase 7: trunking (#18–#22)

- **#18 Follower framework**: plugins can ask the engine for temporary "follow" channels. Grants come in, a channel is created at the voice frequency, and it ends with the call.
- **#19 DMR trunking**: CSBK decoding of Capacity Plus rest-channel and Tier III grants (talkgroup, source, logical-channel number, frequency plan).
- **#20 Talkgroup database**: CSV / RadioReference-export import of names, priorities, alert, record and lockout.
- **#21 Routing**: per-talkgroup output device, recording, and tuner restriction.
- **#22 Unknown talkgroups**: logged and recorded automatically.

## Phase 8: decoders (#23–#34, #51)

Each is a plugin package with its own encoder or test-signal generator, so its
tests run end to end.

| # | Decoder | Scope |
|---|---|---|
| 23 | P25 | Phase 1: NID (NAC, DUID), HDU/LDU link control, TSBK control channel. Phase 2: detection only |
| 24 | NXDN / dPMR | Frame sync, LICH, IDs where the frame structure carries them |
| 25 | TETRA | Downlink synchronisation: MCC/MNC/colour code and cell info |
| 26 | FLEX | 1600/3200 baud 2- and 4-level, BCH, numeric/alphanumeric |
| 27 | AIS | GMSK, HDLC, the common position and static messages |
| 28 | ADS-B | 2 MS/s PPM, CRC-24, identity, position (CPR), velocity |
| 29 | VDL2 / HFDL | VDL2: D8PSK, header FEC, AVLC/ACARS. HFDL: squitter level |
| 30 | APRS | Bell 202 AFSK, AX.25, the common APRS formats |
| 31 | RDS | Wide FM from IQ, 57 kHz BPSK, PI/PS/PTY/RT |
| 32 | DSC | VHF (1200 baud) and HF (100 baud), via the ATIS M.493 layer |
| 33 | SELCAL / 5-tone / DTMF | Goertzel tone decoders |
| 34 | ISM / TPMS / radiosonde | Generic OOK/FSK pulse framework, a few documented sensors, Vaisala RS41 |
| 51 | **Signal average** | Average level (dBFS) over a configurable period, with peak and minimum, a big readout, and a tone that tracks the level |

## Phase 9: interface, platform and packaging (#47–#50)

- **#47 Interface**: dockable panels, spectrum bookmarks, per-channel S-meters, waterfall persistence and snapshot export.
- **#48 Accessibility**: accessible names, a high-contrast theme, text scaling, keyboard operation, and Qt translation scaffolding.
- **#49 Plugin platform**: a plugin hub (index JSON, install from URL with a confirmation and checksum), hot reload, declared permissions shown before enabling, and optional out-of-process isolation.
- **#50 Packaging**: CI jobs for a Linux AppImage and a macOS app.

## Phase 10: verification

1. A security review of everything new: network listeners, authentication, path handling, downloads, plugin install, parsing of untrusted radio data. Fix what turns up.
2. A bug sweep, and the full test suite.
3. A Windows test build from CI (an artifact, not a release).
4. One GitHub issue per feature: "Testing Needed: <feature>", 51+ in all.
