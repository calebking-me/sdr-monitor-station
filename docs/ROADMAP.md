# 50 feature recommendations

Ideas for where SDR Scanner could go after 0.7.0, written as a menu to pick
from rather than a plan. Each entry says what it is, who asks for it (several
are among the most-requested features of other SDR software), where it fits in
this program, and a rough size:

| Size | Meaning |
|---|---|
| **S** | A day or two. Self-contained. |
| **M** | A few days. One subsystem, or a plugin with a real protocol in it. |
| **L** | A week or more. Touches the engine or the GUI broadly. |
| **XL** | A major subsystem. Changes how the program is structured. |

"Plugin" means it can be built with the existing plugin API (possibly with a
small API addition) and could live in its own repository. "Core" means it
belongs in the program itself.

**Already done, for reference:** multi-channel FM/AM/SSB, scanning between
channel sets, CTCSS/DCS, priority and ducking, per-channel audio routing,
spectrum/waterfall, channel lists, CSV/CHIRP import, per-transmission WAV and
SigMF IQ recording, IQ playback, rtl_tcp, direct sampling and upconverter
support, the plugin system, and the POCSAG, Morse, DMR, ACARS, ATIS and
Signal/SNR decoders.

---

## Signal quality and DSP

Noise reduction is the single most-requested feature of comparable software —
SDR++ users have asked for filters "comparable to SDRSharp", and a community
fork's wishlist leads with audio noise reduction, an automatic notch and an
equaliser. None of it exists here yet.

**1. Audio noise reduction, per channel** — *Core, M.*
Spectral-subtraction or log-MMSE denoiser on each channel's audio, strength
adjustable, default off. The biggest single quality win for weak FM and SSB.
Per channel matters here in a way it doesn't in single-receiver software:
different channels want different amounts.

**2. Pre-detector (IF) noise reduction** — *Core, M.*
Denoise the channel's complex baseband before demodulation rather than after.
Helps SSB and weak AM much more than audio-domain NR, and is the thing SDR#
users specifically praise. Build it after #1 so the two can be compared.

**3. Automatic notch** — *Core, M.*
Find steady carriers and heterodynes in the channel passband and null them
without the user doing anything. Especially valuable on SSB and crowded HF.

**4. Manual notch filters** — *Core, S.*
Several notches per channel, draggable on the spectrum, with adjustable width
and depth. Asked for repeatedly elsewhere; cheap once #3's filter machinery
exists.

**5. Impulse noise blanker** — *Core, S.*
Clip or interpolate over short impulses (ignition noise, power-line arcing,
switching supplies) before demodulation. Small, and very noticeable in a car or
near bad mains wiring.

**6. Per-channel equaliser and loudness levelling** — *Core, M.*
A few bands of tone control plus optional loudness normalisation so a quiet
distant repeater and a strong local one sit at the same apparent volume. When
you are listening to a dozen channels at once, levelling matters more than it
does with one receiver.

**7. Voice-activity squelch** — *Core, M.*
Open on *speech* rather than on signal level: a voice-activity detector on top
of the existing squelch. Keeps the channel shut on carriers, data bursts and
noise that happen to be strong, which level-plus-tone squelch cannot do.

## Calibration, hardware and sources

**8. Automatic frequency calibration, IQ and DC correction** — *Core, M.*
Measure the dongle's error against a known reference (broadcast FM pilot tone,
or a GSM/DAB carrier) and set ppm automatically; correct IQ imbalance and the
centre DC spike. Removes the most common first-run complaint — "everything is
2 kHz off" — and would help ACARS, which is sensitive to offset.

**9. Spur, birdie and image suppression** — *Core, S.*
A blacklist of known-bad frequencies (the dongle's own spurs, the DC centre,
half-rate images) so scanning and search don't stop on them and the squelch
doesn't open. Every scanner has a lockout list for this; dongles need it more
than purpose-built scanners do.

**10. SoapySDR backend** — *Core, L.*
One abstraction, and suddenly Airspy, SDRplay RSP, HackRF, LimeSDR and
PlutoSDR all work. The single biggest expansion of who can use the program, and
several of those radios have far better dynamic range and more bandwidth than an
RTL-SDR — which directly multiplies how many channels fit in one tuning.

**11. Several dongles at once** — *Core, L.*
Run two or more receivers in parallel and assign each a set of channels, so
bands that are too far apart are covered simultaneously instead of by scanning.
This is the standard answer in the trunking world (sdrtrunk assigns channels to
tuners in list order) and it removes the scanner's fundamental compromise.

**12. Remote receivers: SpyServer, KiwiSDR, SoapyRemote** — *Core, M.*
Use a radio that isn't attached to this computer — a better antenna in the
attic, a shared KiwiSDR, a Pi in the garden. A community wishlist for SDR++
lists KiwiSDR/WebSDR support explicitly. `rtl_tcp` already proves the plumbing.

## Scanning and discovery

**13. Search (sweep) mode** — *Core, L.*
Sweep a frequency range looking for activity you haven't listed, and log what
turns up with time, frequency and strength. Every hardware scanner has this and
it is how people find out what's active locally. Currently the program can only
monitor channels you already know about.

**14. Turn discoveries into channels** — *Core, M.*
From the search log, one click (or a rule) creates a proper channel with the
measured frequency, a guessed mode and bandwidth, and any detected CTCSS/DCS
tone. The payoff that makes #13 worth having.

**15. Lockout and skip lists** — *Core, S.*
Temporarily or permanently skip a channel or frequency — during this session, or
for good. Standard on every scanner; also the fix for a stuck transmitter or a
data channel you don't want.

**16. Per-channel scan priority, dwell and weighting** — *Core, M.*
Today scan timing is global. Let individual channels be checked more often, be
dwelled on longer, or be checked only every Nth pass. An sdrtrunk user asked for
exactly this shape of control ("restrict the tuner... so it can tune to more
important channels") when they had fewer receivers than systems.

**17. Scheduled operation and time-of-day plans** — *Core, M.*
Start and stop receiving, switch channel lists, or change scan settings on a
schedule — air traffic in the daytime, HF at night, record the morning net
unattended. Pairs with the existing recording.

## Trunking

The clearest structural gap against scanner software. A 2026 comparison lists
trunking as absent from both SDR# and SDR++; people fall back to DSD+ or
sdrtrunk. The program already decodes DMR link control, which is most of the
groundwork.

**18. Trunking follower framework** — *Core, XL.*
Decode a control channel, learn the channel/frequency map, and retune to follow
voice calls as they are granted — with the existing scan engine standing aside
while a call is up. The framework matters more than any one system: P25, DMR
Tier III and NXDN all need the same follow-the-grant machinery.

**19. DMR Tier III, Capacity Plus and Connect Plus** — *Plugin, L.*
The trunked DMR flavours amateur and business users actually encounter, built on
#18 and the existing DMR decoder. The natural first system to support because
the hard part (DMR framing) is already working.

**20. Talkgroup and radio-ID databases** — *Core, M.*
Import talkgroup and radio-ID lists (RadioReference exports, plain CSV) and show
names instead of numbers, with per-talkgroup priority and alert settings.
Without this, trunking output is a wall of numbers.

**21. Per-talkgroup routing, recording and tuner restriction** — *Core, M.*
Send chosen talkgroups to their own audio device and their own recordings, and
let a receiver be restricted to a subset so it never wanders off onto traffic
you don't care about. All three are direct sdrtrunk feature requests ("multiple
soft audio output channels, each directed to a feed", "restrict the tuner from
tuning to calls from specific talkgroups").

**22. Log and record unidentified talkgroups** — *Core, S.*
Record traffic on talkgroups that have no name yet, so you can work out what
they are later. Another verbatim sdrtrunk request. Cheap once #20 exists.

## More decoders

All of these fit the existing plugin API: each could be its own repository, as
the plugin folder work now allows. Sizes assume a synthetic-signal test bench
like the POCSAG and ACARS ones.

**23. P25 Phase 1 and 2 metadata** — *Plugin, L.*
The dominant public-safety digital mode in North America. Talkgroups, radio
IDs, emergency and encryption flags, NAC — the same "who is talking to whom"
output the DMR plugin gives. Voice would need the proprietary codec, exactly as
with DMR; **decryption stays out of scope.**

**24. NXDN and dPMR** — *Plugin, M.*
Common on business and some amateur systems; closely related framing, so one
plugin can reasonably cover both.

**25. TETRA** — *Plugin, L.*
Widely used in Europe for transport, utilities and public safety. Metadata and
unencrypted traffic only.

**26. FLEX paging** — *Plugin, M.*
The other big pager protocol alongside POCSAG, and still carrying a lot of
traffic. The POCSAG plugin's receiver, error-correction and uncertainty-marking
patterns transfer almost directly, which makes this unusually cheap.

**27. AIS** — *Plugin, M.*
Ship positions and identities on 161.975/162.025 MHz. Very popular, well
documented, and a natural fit with the marine presets that already ship.

**28. ADS-B / Mode S** — *Plugin, L.*
Aircraft positions at 1090 MHz. The most popular RTL-SDR application there is.
Needs a 2 MS/s-plus wideband path rather than a 48 kHz audio channel, so it
needs the plugin API to expose IQ (see #49) — but it would bring in a large
audience, and it pairs naturally with the ACARS decoder.

**29. VDL Mode 2 and HFDL** — *Plugin, L.*
The newer digital aircraft data links that are progressively replacing ACARS.
The obvious follow-on from the ACARS work, reusing its block handling and
message presentation.

**30. APRS / AX.25** — *Plugin, M.*
Amateur position and message packets at 144.390 MHz (and 144.800 in Europe).
1200 baud AFSK — the same class of modem as the ATIS decoder, so much of the
receiver can be shared.

**31. RDS** — *Plugin, M.*
Station name, programme type and radiotext on broadcast FM. Needs wide FM, which
the program does not do today — so it either waits for a wide-FM mode or ships
alongside one. Low practical value for a scanner, high "it just works" value.

**32. DSC (marine digital selective calling)** — *Plugin, S.*
Distress and routine calls on VHF channel 70 and HF. **The cheapest decoder on
this list:** DSC *is* ITU-R M.493, and the ATIS plugin already implements that
symbol layer, error check and time diversity. Mostly new message parsing.

**33. Selective calling: SELCAL, 5-tone, DTMF** — *Plugin, S.*
Aviation SELCAL, ZVEI/EEA/CCIR 5-tone paging and plain DTMF. Simple tone
detection, and genuinely useful: 5-tone still pages fire and ambulance crews in
much of Europe, and SELCAL identifies which aircraft HF ATC is calling.

**34. ISM-band sensors, TPMS and radiosondes** — *Plugin, L.*
The `rtl_433` territory: weather stations, tyre-pressure sensors, utility
meters, and weather-balloon telemetry. Hugely popular, though it is dozens of
small protocols rather than one, so treat it as an open-ended plugin that grows.

## Audio, recording and playback

**35. Stream audio out** — *Core, M.*
UDP/RTP, an Icecast mountpoint, a virtual audio cable, or a Mumble/Discord bot,
per channel or mixed. Lets people feed a scanner stream, listen from a phone, or
pipe audio into other software. Frequently asked for, and a prerequisite for
sharing a feed.

**36. Instant replay and timeshift** — *Core, M.*
Keep the last minute or two of every channel in a ring buffer so you can replay
what was just said — the "say again?" button. Obvious once you have heard half a
callsign, and asked for across scanner software.

**37. Recording formats, retention and cleanup** — *Core, S.*
FLAC or Opus as well as WAV (a tenth of the disk), plus a retention policy that
deletes or archives recordings after N days or N gigabytes. Unattended recording
currently fills the disk eventually.

**38. Speech-to-text transcription and keyword alerts** — *Plugin, L.*
Transcribe voice traffic locally (a small Whisper model runs on CPU) and alert
on spoken keywords, the way the POCSAG decoder already alerts on text. Makes
hours of recorded audio searchable, which nothing else on this list does. Needs
a frank note that transcripts of weak radio audio are unreliable.

**39. Recording triggers, pre-roll and post-roll** — *Core, S.*
Keep a second or two from *before* the squelch opened and a moment after it
closed, and let recording be triggered per channel by a tone, a talkgroup or a
decoder result rather than by the squelch alone.

## Data, mapping and analytics

**40. Map view** — *Core, L.*
Plot positions from ACARS, ADS-B, AIS and APRS on a map, with tracks and
history. The natural shared output for four of the decoders above, and the
feature that makes the position-reporting modes worth having.

**41. Statistics dashboard** — *Core, M.*
Activity by hour and day, per channel and talkgroup: airtime, counts, heatmaps,
busiest periods. The log already holds the data; nothing presents it.

**42. SQLite logging with Prometheus/Grafana export** — *Core, M.*
Log activity and decodes to SQLite instead of only CSV, and expose metrics so
people can build their own dashboards and run queries. The usual request from
anyone running a station continuously.

**43. Lookup integrations** — *Plugin, M.*
Resolve aircraft registrations and ICAO addresses, amateur callsigns, ship
MMSIs and FCC licences into names, types and operators, cached locally. Turns
identifiers into something readable. Needs care over which lookups leave the
machine and a clear way to turn them off.

## Remote control, API and alerting

**44. Headless mode with a web interface** — *Core, XL.*
Run the receiver on a Pi near the antenna with no GUI, and control it and listen
from a browser. Repeatedly requested of scanner software — sdrtrunk users reach
for a third-party tool to get it. The largest item here, and it would want the
engine cleanly separated from the Qt GUI first.

**45. REST and WebSocket API** — *Core, M.*
Query state, change channels, subscribe to activity and decodes. Lets people
automate and integrate without writing a plugin, and it is the foundation #44
would be built on, so it is worth doing first and on its own.

**46. Push alerting: MQTT, webhooks, Telegram, email** — *Plugin, S.*
Send alerts off the machine instead of only to the desktop. A plugin can do this
today with nothing new in the API, which makes it the cheapest item on the list
— and home-automation users ask for MQTT constantly.

## Interface and accessibility

**47. Interface polish: dockable panels, spectrum bookmarks, S-meters, waterfall persistence** — *Core, L.*
Undockable panels and multi-monitor layouts; named bookmarks drawn on the
spectrum and waterfall; a proper per-channel S-meter (an analog or LED-style
meter is on the SDR++ community wishlist); and waterfall persistence/afterglow
with snapshot export. Individually small, collectively what makes software feel
finished.

**48. Accessibility and localisation** — *Core, M.*
Screen-reader labelling, a high-contrast theme, scalable text, full keyboard
operation, and the groundwork for translation. Rarely requested loudly and
rarely done, which is exactly why it is worth doing; radio has plenty of blind
and partially sighted operators.

## Plugin platform and packaging

**49. Plugin platform: a browsable hub, IQ access, hot reload, sandboxing** — *Core, L.*
Four related improvements to what the plugin folders started: a browsable list
of available plugins with install-from-URL (a "unified plugin hub" is on the
SDR++ community wishlist); IQ blocks for plugins that need more than a 48 kHz
audio channel (#28 and #34 depend on this); reload-without-restart for plugin
authors; and some limit on what a plugin can do, since today one runs with the
program's full rights.

**50. macOS and Linux packages** — *Core, M.*
A `.dmg`, an AppImage or Flatpak, and a Homebrew formula. The program runs on
Linux and macOS from source today, but only Windows gets a build, so most people
on those platforms never try it.

---

## If you only do ten

Ordered by value per unit of work, not by appeal:

1. **#1 Audio noise reduction** — the most-requested feature of comparable software, and the biggest audible improvement.
2. **#46 Push alerting (MQTT/webhook/Telegram)** — a plugin, needs no new API, done in a day.
3. **#32 DSC** — a decoder that is nearly free, because the ATIS plugin already implements M.493.
4. **#15 Lockout lists** and **#9 spur blacklist** — small, and they fix the most annoying everyday behaviour.
5. **#13 + #14 Search mode and turning discoveries into channels** — the one capability every hardware scanner has that this does not.
6. **#8 Automatic calibration** — removes the commonest first-run problem, and helps ACARS.
7. **#10 SoapySDR** — the largest single increase in who can use the program, and better radios mean more channels at once.
8. **#26 FLEX** — a popular decoder that reuses the POCSAG machinery almost wholesale.
9. **#37 Recording retention** — unattended recording currently fills the disk.
10. **#45 REST/WebSocket API** — modest on its own, and everything remote is built on it.

## Deliberately not recommended

- **Breaking encryption** on DMR, P25, TETRA or anything else. Encrypted
  traffic is scrambled to be private; the program flags it and stops there.
  sdrtrunk's maintainer has taken the same position on P25.
- **Transmitting.** An RTL-SDR cannot, and adding transmit support to a scanner
  invites licensing and interference problems that are not worth it.
- **Shipping a proprietary voice codec.** AMBE+2 and its relatives are
  patent-encumbered. The external-decoder approach the DMR plugin already uses
  is the right answer for P25 and NXDN voice too.

## Also considered

Weather imagery (NOAA APT, Meteor LRPT, WEFAX, SSTV) would be a good plugin and
is popular, but needs the plugin API to show pictures rather than table rows.
Signal classification (automatic modulation recognition) is interesting but
hard to make reliable enough to be useful. TDoA transmitter location needs
several synchronised receivers. Cloud profile sync and a mobile app both depend
on #44 and #45 existing first.
