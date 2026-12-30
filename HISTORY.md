# SARA FM — development history

This is the full development record, newest version first after the
original design notes. For an introduction, see README.md.

## Original design notes: SARA-PP, a minimal OFDM ping/pong link tester

A stripped-down, from-scratch rebuild aimed at one question only:
**does station A's ping reliably produce station B's pong, symmetrically,
over the real link?** No BPQ32, no KISS, no AX.25, no mode negotiation,
no VARA/AGWPE passthrough. Once this is rock solid, features get added
back one at a time — each one re-tested with the same offline suite
before it ever touches a radio.

```
Your Radio ←→ Soundcard ←→ sara_pingpong.py ←(GUI)
```

## Why this exists

The original SARA FM (v1.4) had a real, diagnosed bug: a 5 ms amplitude
ramp in `frame_encode()` landed 37.5% of the way into the *first*
preamble repetition, cutting its average transmit energy roughly in
half — right where the receiver most needs a clean, strong reference.
That bug lived specifically because TX shaping (ramps, squelch tone,
PTT settle silence) and the OFDM payload were built inside the same
function, across a fairly large codebase (AFSK mode, OFDM mode, GUI,
VARA/AGWPE passthrough, IL2P — a lot of surface area for a subtle bug
to hide in).

This rebuild fixes that by construction, not just by shrinking a
number:

- **`ofdm_core.py`** does DSP *only* — encode, detect, decode. It never
  adds silence, keying delay, or a squelch tone. Its only shaping is a
  small (1.5 ms) edge taper that never meaningfully touches a preamble
  repetition — see the module docstring and the regression test that
  guards this (`test_preamble_energy_is_flat` in `test_offline.py`).
- **`audio_io.py`** is the *only* place PTT timing and lead-in/tail
  silence are added, wrapped around the DSP burst.
- Preamble detection was also rewritten to use delayed autocorrelation
  (the actual Schmidl-Cox technique) instead of fixed-template
  cross-correlation, because template correlation turned out to be very
  fragile to sub-symbol timing offset — the kind of offset any real
  capture (unknown leading silence, unknown RX start point) will have.
  This was caught by the offline test suite before ever reaching a
  radio.

## Files

| File | What it is |
|---|---|
| `ofdm_core.py` | Pure DSP — waveform gen, preamble detection, encode/decode. No hardware deps. |
| `protocol.py` | The tiny PING/PONG payload format. |
| `audio_io.py` | Soundcard I/O + the TX chain (silence/PTT timing lives here only). |
| `ptt.py` | PTT control (VOX / CM108 / RTS / DTR) — carried over from the original project; hardware-specific and unrelated to the DSP bug. |
| `kiss.py` | KISS protocol framing (encode/decode). Pure, no network or hardware. |
| `fec.py` | Reed-Solomon forward error correction (pure, no hardware, no extra dependency): repairs damaged frames instead of dropping them. |
| `throughput.py` | Link speed meter (pure): live and session-average bps for bridge mode. |
| `build_exe.bat` | Builds the standalone Windows SARA-PP (no Python needed on gateways). Run once per release on a PC with Python. |
| `QUICKSTART_GATEWAY.txt` | Install/config steps for volunteers receiving the standalone build. |
| `tuning.py` | Level/S-N targets and advice for Auto-Tune, the two-way ping report, and the RX meter (pure). |
| `ping_window.py` | VARA-style graphical ping / Auto-Tune result window (two towers, colour-coded S/N and level). |
| `fm_channel.py` | FM radio channel simulator (test helper): modulation, RF noise, discriminator -- incl. open-squelch hiss and quieting. |
| `bpq_bridge.py` | TCP server BPQ32 connects to; bridges KISS ↔ the OFDM physical layer, coalescing rapid small frames into fewer transmissions. |
| `BPQ32.cfg.example` | BPQ32-side port config — the exact settings BPQ32 needs to talk to SARA-PP. |
| `sara_pingpong.py` | The GUI — run this (BPQ32/KISS bridge; PING and Auto-Tune built in). |
| `test_offline.py` | Offline regression suite — **run this after every change, before touching a radio.** |
| `sara_pingpong_log.csv` | Auto-created test log — every ping/pong/timeout gets a row. |

## Quick start

```
pip install -r requirements.txt
python test_offline.py      # should print "N passed, 0 failed" in under a second
python sara_pingpong.py
```

In the GUI: pick your input/output audio device, your PTT method, enter
your callsign, hit **Start**, then **PING**. Leave Target as `*` to
ping any listening station, or put a specific callsign in it.

For a real pass-rate number instead of eyeballing a handful of manual
pings, use **Auto-ping**: set a count and an interval (seconds between
sends), hit **Start Auto**, and walk away — it sends that many pings
back-to-back, tallies pass/timeout as results come in, and logs a
`BATCH_SUMMARY` row (with pass rate %) to the CSV when done. Stop Auto
cancels any pings not yet sent but still waits for ones already in
flight before finalizing the summary, so a stopped batch's numbers stay
accurate rather than silently dropping in-flight results.

## The waveform (for reference)

| Parameter | Value |
|---|---|
| Sample rate | 48000 Hz |
| Subcarriers | 16 (bins 5–20, ~469–1875 Hz), 4 pilot + 12 data |
| Modulation | BPSK (default, ≈900 bps) or QPSK (≈1800 bps) — picked per-frame in the GUI |
| Symbol | 512 FFT + 128 cyclic prefix = 640 samples (13.33 ms) |
| Preamble | 4× repeated known symbol (always BPSK), detected via delayed autocorrelation |
| Frame CRC | CRC-16/CCITT-FALSE |

**Modulation is self-describing, not a setting the two stations have to
agree on.** Every frame's header carries 1 bit saying whether its data
symbols are BPSK or QPSK — the receiver reads this off each frame, so
you can set one station to QPSK and ping/pong both directions without
touching the other station's dropdown at all. A station replying to a
ping always echoes back in the modulation the ping arrived in.

QPSK roughly doubles throughput (2 bits/carrier instead of 1) at the
cost of less noise margin — the header itself is always BPSK regardless
of the data mode, since the receiver has to read it before it can know
which mode to expect.

## Test log format

`sara_pingpong_log.csv` gets one row per event: `TX_PING`, `TX_PONG`,
`RX_PING`, `RX_PONG_MATCHED` (with round-trip time), `RX_PONG_UNMATCHED`,
`TIMEOUT`. Columns include the firmware `version` string, so after a
session you can filter by version and station pair and actually see
whether a change helped — the same idea we talked about for making
updates easy to track, just automatic instead of a manually kept log.

## Versioning workflow

- `ofdm_core.VERSION` is a single string, shown in the GUI title bar and
  written into every CSV row. Bump it when you change the DSP.
- Use git. This project is initialized as a repo (see below) — commit
  every change with a message that says what changed and why (e.g.
  *"shorten edge taper, move detection to autocorrelation"*), and tag
  what you actually burn onto each station:
  ```
  git tag v0.1.0-test1
  ```
  so that when a test fails, you can say with certainty which commit
  was running on which radio — something the old fade-window bug made
  hard to pin down, since it was fixed once, reportedly unsuccessfully,
  with no way to confirm afterward whether the fix actually shipped.

## BPQ32/KISS bridge

Once the link itself is proven (this is the point the project reached
after sustained 30/30 ping/pong results in both BPSK and QPSK), SARA-PP
can act as the actual modem a BPQ32 node talks to, instead of a
standalone test tool.

In the GUI, switch **Mode** from "Ping/Pong Test" to "BPQ32/KISS
Bridge". This shares every other setting (audio devices, PTT, GPIO pin,
TX delay, modulation) with ping/pong mode — nothing needs
reconfiguring. Set **KISS TCP port** (default 8105) and click **Start
Bridge**.

SARA-PP is the TCP *server* here; BPQ32 connects *to* it. See
`BPQ32.cfg.example` for the exact port config — it carries forward
specific lessons from the original project's BPQ32 setup (`TYPE=ASYNC`
not `TYPE=KISS`, `TCPPORT=` not `IPPORT=`, `PROTOCOL=KISS` on its own
line) that weren't obvious from BPQ32's own documentation the first
time around. Start SARA-PP's bridge before starting/restarting BPQ32.

What crosses the bridge is raw AX.25 bytes, KISS-framed exactly as
BPQ32 expects — SARA-PP doesn't parse or care about AX.25 structure
itself, it just carries whatever BPQ32 hands it over the air and hands
back whatever it decodes. `kiss.py` (pure framing, no network) and
`bpq_bridge.py` (the TCP server) are the two pieces; both are covered
by `test_offline.py`, including a full software-only round trip
(KISS frame → OFDM air link → KISS frame again) with no BPQ32, radio,
or network required to verify the whole chain.

## v0.9.262 — Mailbox with Bulletins and PTS (a Last Mile Gateway); calls to the terminal; right-click copy

DW1IRF (29 Dec 2026): "let's add Bulletins and PTS so in case a Volunteer
needs to setup a user station as a Last Mile Gateway, others can use it to
leave messages as Bulletins, PTS or personal messages ... more with color",
with EasyTerm's Mailbox as the model; an incoming connect to DW1IRF-1 (the
terminal's call) was refused; "right click to copy text, so volunteers will
have an easy way to relay"; and channel tabs that show new data clearly.

- Mailbox message types as on a BBS: P personal (to any station -- held
  until it connects and reads it), B bulletin (everyone can read), T PTS
  traffic (seen only by its sender and the operator, who passes it on;
  to PTSCENTRAL unless given). Visitor commands BPQ style: SP call / SB [to]
  / ST [to] to send, L, LM, LB, LT to list, R n, K n (others' bulletins and
  PTS only by their sender), H, B.
- Mailbox window laid out like EasyTerm's: folders All / Mine / Personal /
  Bulletins / PTS with counts and new, a toolbar (New, Reply, Forward,
  Bulletin, PTS, Delete), Active connections, rows coloured by type (blue,
  green, red), new ones bold, the terminal's dark colours. Messages from
  visitors count as new for the operator, bulletins and PTS too -- he is
  the gateway.
- Calls to the terminal's own callsign go on the first free channel, as in
  EasyTerm (they were refused: "it only makes outgoing connections"). All
  channels busy: DM. (The Mailbox keeps its own callsign.)
- A channel with new text now flashes red / yellow until it is opened;
  "Beep on new text" in the toolbar (off by default).
- Right-click Copy / Copy all / Select all on every screen -- channels,
  Monitor, a message -- and Copy / Paste in the input lines; Ctrl+C too.
- Tests: test_terminal.py 64 checks.

## v0.9.261 — SARA Terminal with EasyTerm's personality: Monitor, MHeard, Mailbox

DW1IRF (28 Dec 2026): "Let's add our SARA FM Terminal some personality
similar to the UZ7HO EasyTerm. The Channel buttons a bit wider and put some
color to it. Also a monitor channel where we can see raw SARA FM activity
data. Mheard and it's own Mailbox."

- Look: a coloured toolbar (Connect, Disconnect, MHeard, Mailbox) with the
  terminal and Mailbox callsigns; 8 channels as in EasyTerm, as wide
  coloured buttons -- grey idle, amber connecting, green connected, red with
  new text, a blue frame round the one on screen -- and a Monitor button.
- Monitor: every AX.25 frame SARA FM decodes off the air and every one it
  sends, other stations' sessions too, EasyTerm style ("RX Fm DW1IRF To
  DX1PRD-10 Via DW3IRF* <I S2 R1 P>  S/N +24 dB QPSK" and the text under it),
  RX green, TX orange. On/off and Clear. (term_monitor.py; fed from the
  bridge's receive and send paths.)
- MHeard: who was heard -- last heard, frames, last and best S/N, mode, via,
  last addressed to; digipeaters that repeated a frame too. Double-click
  puts a station in Connect to.
- Mailbox, like EasyTerm's MBX: other stations connect to its own callsign
  (e.g. DW1IRF-1) and leave messages (S, subject, text, /EX), list and read
  the ones left for them (L, R n), delete (K n), bye (B). It answers whenever
  SARA FM runs, window open or not; two visitors at a time; idle visitors
  are let go after 10 minutes. The operator switches it on, reads, replies,
  leaves messages for a station and deletes in the Mailbox window; the
  toolbar button turns orange with the count of new messages. Kept in
  sara_pp_mailbox.json. (term_mailbox.py; ax25_term.Session.accept.)
- term_core.save_settings now merges, so the phone's terminal saving its
  callsign keeps the Mailbox settings.
- Tests: test_terminal.py 50 checks (Monitor lines, MHeard, a visitor's
  whole Mailbox visit over AX.25, the window).

## v0.9.260 — SARA Terminal: Chat Server colours, and channels

DW1IRF (28 Dec 2026), connected to DX1PRD-12: "we are getting odd looking
characters before our Callsigns. Also can we add multiple channels ...
similar to the EasyTerm app of UZ7HO?"

- The odd characters were BPQ32 Chat Server colour codes: BPQChat puts ESC +
  a colour byte (colour number + 10) in front of each message for a user
  with colour on. The terminal now takes them out and shows the line in that
  colour -- BPQChat's own table, dark colours lifted for the dark terminal.
  Colour 0's byte is a line feed, so the codes are read before line endings
  are touched (that was the box at the end of "Topic General"). The phone
  page's terminal gets the clean text too.
- Channels: four tabs, each its own AX.25 connection under the terminal's
  one callsign -- the Chat Server on one, another station directly on
  another, as in EasyTerm. Received frames go to the channel whose station
  sent them (ax25_term.TermMux); a stranger calling in gets one DM, not one
  per channel. One link per station: a second channel to the same station
  is refused. A tab with new text shows "*"; typing goes to the tab on
  screen; the terminal callsign is locked while any channel is connected.
- Tests: test_terminal.py (26 checks).

## v0.9.259 — Two radios' copies no longer share one Direwolf

DX1PRD (28 Dec 2026): packet on the VHF copy heard "0 frames". The UHF
copy (C:\SARA-FM-2) had its own Direwolf on the same ports, 8725 / 8726:
one Direwolf got them, the other quit ("Couldn't bind socket"), and both
copies sent their radio's audio to the one left -- VHF and UHF chopped
together, nothing decoded. 0.9.258's radio-2 ports only applied to a copy
whose settings say radio 2, and this one's did not.

- Before Direwolf starts, SARA FM checks its two ports and takes the next
  free pair (+10) if another copy has them, and says so in the log.
- A Direwolf that quits within 20 s of starting (both copies starting with
  Windows at the same moment) is started again on the next pair, up to 3
  times.
- Packet won't open on this copy's own SARA KISS port (BPQ32's SARA FM
  port) -- it would take it from the SARA bridge; the log says why.
- The station report shows Direwolf (running, ports, radio, APRS) and the
  packet ports (open, programs, heard, sent).

## v0.9.258 — Packet on the gateways, in place of UZ7HO

DW1IRF (28 Dec 2026): "Let's work on our Gateway version with Packet so I
don't have to run the UZ7HO apps on the gateways."

- A gateway's packet ports are the ones its BPQ32 already has for UZ7HO:
  8100 (1200) and 8200 (2400) on radio 1, 8500 and 8600 on radio 2 -- so the
  only change in bpq32.cfg is taking PATH ...soundmodem.exe off each packet
  port's ADDR line. They stay the role's ports until the operator saves
  others (packet.json keeps them out until then). Volunteers keep 8101/8102.
- BPQ32's CHANNEL=B (UZ7HO's channel B) talks KISS port 1: SARA FM now hands
  each program its frames on the KISS port it uses (learnt from its first
  frame or its TXDELAY etc.), and answers ACKMODE on that port too.
- Packet and APRS hold off while a VARA FM session is on the radio: BPQ32's
  VerityRF (the gateway watch) or SARA FM's own always-on one, linked or
  keyed. The radio lock only keeps two transmitters from keying together; a
  packet sent in a gap between two VARA turns would land on the far
  station's answer. The log says "a VARA FM session is on this radio".
- Radio 2's copy runs its own Direwolf on 8735/8736, beside radio 1's
  8725/8726 (they would have fought over the same ports).
- Tests: test_packet.py 53 checks (CHANNEL=B, gateway ports, VARA hold-off);
  its free ports stay under 49151 -- above that Direwolf quietly takes 8001,
  which made the over-the-air check fail now and then.

## v0.9.257 — Packet: says why a frame wasn't sent; the port is SARA FM's alone

From DW1IRF's first Winlink Express packet test (27 Dec): "1 frame(s) not
sent -- the channel or the radio was busy" did not say which.

- The log now names the reason: the modem not started (press Start),
  VerityRF holding the radio, a SARA session on the air in the last 20 s,
  or the channel busy for 10 s.
- The packet ports are held exclusively on Windows (SO_EXCLUSIVEADDRUSE, as
  the SARA KISS port since 0.9.143). With SO_REUSEADDR a second SARA FM or
  UZ7HO could bind the same port without an error and a Winlink Express
  connecting could land on either.

## v0.9.256 — Packet: the phone page's Switch on works

- 0.9.255's Packet tab buttons (Switch on / off, Save) were refused by the
  phone page: packet_on, packet_off and packet_save were missing from the
  list of allowed actions, so nothing happened (DW3IRF, 27 Dec). Added.
- test_packet.py now checks every act('...') on the page against that list.

## v0.9.255 — Packet 1200 and 2400 on KISS TCP ports

Requested by DW1IRF (27 Dec 2026): since Direwolf already runs for APRS,
SARA FM is also a packet modem, so radios with a built-in TNC (reached over
Bluetooth or serial KISS) can work packet with a SARA FM station, and
volunteers no longer need UZ7HO next to SARA FM.

- New Packet window (Windows menu) and Packet tab (phone page): switch on,
  two KISS TCP ports -- 1200 on 8101, 2400 on 8102 -- for Winlink Express
  (Packet), BPQ32 / LinBPQ or any KISS program. This computer only unless
  "allow other computers" is ticked (KISS has no password).
- 1200 is Bell 202. 2400 is UZ7HO SoundModem's "AFSK AX.25 2400bd", taken
  from its source: two tones 1805 Hz apart around UZ7HO's centre box
  (PAREDN uses 1700 Hz: 797.5 / 2602.5 Hz). The centre is a setting.
- Receive: APRS's Direwolf decodes both speeds from the same audio. With 2400
  on it runs two channels (SARA FM sends the samples as stereo); channel 0
  frames go to the 1200 port (and to APRS if it is on), channel 1 to the 2400
  port. Direwolf now runs while APRS *or* packet needs it; packet alone needs
  no APRS callsign, and APRS beacons only go out while APRS is on.
- Transmit: SARA FM itself, with its own PTT, TX level (packet TX level,
  default +6 dB) and the radio lock: never in a VARA or SARA session, never
  over a busy channel (2400 tones count as busy too), with a short holdoff
  (0.05-0.4 s) as AX.25 expects quick replies. Frames that arrive together
  (an AX.25 window) go out in one key-up behind one lead of flags.
- BPQ's KISS ACKMODE is answered once the frame is on the air; the program's
  TXDELAY etc. are noted. Our own frames decoded back are not handed back.
- Monitor of frames heard and sent (SABM, UA, I-frames with their text...).
- Pi: LinBPQ gets ports 3 (Packet 1200) and 4 (Packet 2400) in the
  generated bpq32.cfg; PACKET_ENABLE=0 in station.conf leaves them out.
- Tests: test_packet.py (37 checks, the over-the-air loop through Direwolf
  with a 1200 and a 2400 frame together); pi/tests/test-paredn.sh +5.

## v0.9.254 — APRS: "Send position now" sends the position in the boxes

Field (DW1IRF, 25 Dec 2026): "Send position now" did nothing while Send
(messages) always worked. The latitude and longitude boxes showed grey
example numbers (placeholders), which look filled in but aren't a
position, so the beacon kept refusing with a line in the log only.

- The button saves the latitude and longitude in the boxes first, then
  sends; with none, it says to tap the map. With APRS off it says so
  instead of queueing silently. The log shows the position sent.
- Windows map: a plain click sets the position (as a tap does on the phone
  page); right-click still does; a drag moves the map, a double-click zooms
  without setting it.
- The boxes' placeholder now reads "not set -- tap the map", and the APRS
  status line says "position not set" until there is one. Windows likewise.

- aprs_engine.py (beacon_now), web_ui.py, aprs_window.py; test_aprs.py +4

## v0.9.253 — APRS map: a real map on Windows, APRS symbols, tap to set position, path choices

Asked by DW1IRF (25 Dec 2026), after APRS worked from the Pi on 144.390:

- **Windows: a real map.** aprs_map.py, an OpenStreetMap map in the APRS
  window with no extra packages: tiles by urllib (an identifying
  User-Agent, kept on disk 30 days, only what is on screen -- OpenStreetMap's
  rules), drawn as Tk images. Drag, wheel or +/- to zoom, double-click,
  "Fit all". Range rings stay as the other view, for no internet; their
  labels no longer print over each other.
- **APRS symbols or dots**, on both maps and the range rings: the aprs.fi
  symbol set (github.com/hessu/aprs-symbols, free for APRS software, its
  source and copyright notes shipped beside it in aprs_symbols\), overlays
  included. A setting picks symbols (default) or dots.
- **Set the position from the map.** "Use this phone's location" can't work
  on the Pi's page: phones give their location only to https pages, and
  this one is plain http on the station's own network. It now says so where
  you can see it, and a tap on the map fills latitude and longitude. On
  Windows, right-click the map.
- **Path: a list** -- WIDE1-1; WIDE1-1,WIDE2-1; WIDE1-1,WIDE2-2; none
  (direct only); or Other to type one.
- **Phone page: Stations heard scrolls in its own box** instead of running
  down the page.

- aprs_map.py, aprs_symbols\ (new); aprs_engine.py (symbol_cell,
  symbols_dir, "map_icons", the heard list's symbols); web_ui.py (map,
  /aprs-sym/, path list, tap to set); aprs_window.py; build_exe.bat
- test_aprs.py: +13 checks

## v0.9.252 — APRS sounds (heard back, acked, message in) and a character counter

Asked by DW1IRF (25 Dec 2026, first good APRS test from the Pi on 144.390):
a sound to know a packet was heard back, without watching the screen.

- One short high beep when a digipeater repeats our packet (once per packet,
  however many digipeaters repeat it; the log says which one); two rising
  beeps when a message is acked; three when a message comes in.
- A counter beside the APRS message box: how many of the 67 characters an
  APRS message can carry are left (orange at 10, red past the end).
- Phone page: Web Audio (the browser lets a page sound only after a tap on
  it -- any tap does). Windows: winsound, from SARA FM itself, whether or
  not the APRS window is open. On by default; APRS settings switch it off.

- aprs_engine.py (events, last_digi, "sounds"), web_ui.py, aprs_window.py,
  sara_pingpong.py (_aprs_sound_tick)
- test_aprs.py: +10 checks

## v0.9.251 — APRS: the packet ends with the TX tail

Field (DW1IRF over RemoteRig, DX1FLR's UZ7HO monitor, 25 Dec 2026): the
messages DX1FLR-7 heard were acked in 2 s, but it heard none of DW1IRF's
acks to the bot (so the bot kept sending its replies) and missed first tries
of messages. v0.9.250 ended an APRS packet about 50 ms after its last bit
(3 flags and 30 ms of silence); SARA FM's own frames have the TX tail
setting (150 ms by default) after them for this reason -- the transmitter
can let go before the end of the audio has gone out. APRS packets now close
with the TX tail (at least 150 ms) of flags, which no decoder minds.

- audio_io.py (transmit_audio asks for the tail), aprs_engine.py
- test_aprs.py: +2 checks

## v0.9.250 — APRS: louder, waits instead of dropping, listens for other packets

Field (DW1IRF and DX1FLR's UZ7HO monitor, 25 Dec 2026): two of four tries of
a message were never heard at DX1FLR-7, while PinPoint on the same radio was
answered at once; and two acks to the DX1PRD-1 bot were dropped ("channel
stayed busy"), so the bot sent the same message three times.

- **APRS TX level**, a dB offset from the TX level, +6 dB by default. v0.9.248
  matched the APRS tone's level to SARA FM's data signal, but that signal is
  mostly peaks over a low average, and a steady tone at the same level is
  several dB quieter -- about -15 dBFS at DW1IRF's 38 %: low deviation, heard
  only some of the time. Set it louder until the digipeater repeats every
  packet. Phone page and Windows APRS settings.
- **Waits, never drops.** transmit_audio waits for a clear channel (up to 60 s)
  instead of giving up when it turned busy at the last moment; an ack or a
  beacon that still couldn't go out is tried again 10 s later (3 times).
- **Hears other APRS packets.** SARA FM's own carrier sense counts only SARA
  signals ("SARA-PP signals only"); APRS now also holds off while the
  channel's power sits in the AFSK tones (works with the squelch open too) or
  is well above the quiet between transmissions, or a packet was decoded in
  the last half second -- then waits a random 1-2.5 s more, as APRS stations
  do: the bot's ack and reply come back to back.
- **Only a real session holds it back**: connected-mode frames, sent or
  heard, in the last 20 s -- not another station's SARA beacon.
- **First retry after 15 s** (was 30): DX1FLR's igate acks within 2-3 s once
  it hears a packet.

- aprs_engine.py, audio_io.py (transmit_audio), sara_pingpong.py
  (_aprs_transmit), web_ui.py and aprs_window.py (APRS TX level)
- test_aprs.py: +17 checks

## v0.9.249 — APRS: replies through an igate, Direwolf's level, the map

First field test of v0.9.248 (DW1IRF, 25 Dec 2026): the message to the
DX1PRD-1 bot went out and was digipeated by DX1FLR-7, and Direwolf decoded
the bot's ack and reply -- but SARA FM showed neither, while PinPoint on the
same radio did.

- **Third-party packets.** The bot is on the internet; its acks and replies
  reach the radio through DX1FLR-7's igate as
  `DX1FLR-7>APBPQ1:}DX1PRD-1>APZ100,TCPIP,DX1FLR-7*::DW1IRF-8 :ack325`. SARA
  FM read that as a packet from DX1FLR-7 that was not a message. It now
  unwraps the `}` header (nested ones too): acks mark the message acked,
  replies show from DX1PRD-1 and are acked back (the igate gates the ack to
  the internet), and the heard list says "internet, via DX1FLR-7".
- **Every packet heard is in the log** as "APRS RX", so a report shows what
  APRS heard.
- **Direwolf's level.** "Audio input level is too low" at SARA FM's working
  level (-30 dBFS). The audio handed to Direwolf now has a slow gain of 1x
  to 10x towards -16 dBFS RMS.
- **A map.** Phone page: OpenStreetMap through Leaflet when the phone has
  the internet (own station blue, heard direct green, through a digipeater
  or igate orange, a popup per station); without it, a range-and-bearing
  plot around this station. Windows: a Map tab with the range-and-bearing
  plot.

- aprs_engine.py (third_party, APRS RX log, feed gain), web_ui.py (map),
  aprs_window.py (Map tab)
- test_aprs.py: +8 checks, including DW1IRF's own packets

## v0.9.248 — APRS in SARA FM (volunteers first): Direwolf decodes, SARA FM sends

PAREDN runs its own APRS network on the same frequency and radio as its
Winlink gateways. Volunteers ran UZ7HO's soundmodem and PinPoint beside SARA
FM for it; now SARA FM does APRS itself, on the audio it already listens to.

- **Receive: Direwolf, fed by SARA FM.** SARA FM starts Direwolf and hands
  it the radio audio over UDP on this machine (960-sample datagrams:
  Direwolf reads at most 2000 bytes at a time). Direwolf never opens the
  sound card -- on the Pi only one program can open the RA-Board -- and its
  output device is "null". Decoded frames come back on its KISS port.
  Direwolf is GPL-2.0-or-later and runs as its own program beside SARA FM,
  as VerityRF does; on Windows it is bundled (direwolf\), on the Pi it comes
  from Raspberry Pi OS (install_pi.sh installs it and keeps its own service
  off, so it never takes the sound card).
- **Transmit: SARA FM.** aprs_afsk.py builds the AX.25 UI frame (FCS,
  HDLC bit stuffing, NRZI) and the 1200-baud Bell 202 signal, verified by
  Direwolf's own decoder. AudioEngine.transmit_audio sends it like SARA FM's
  own frames: clear channel, the TX lock, PTT (and so the radio lock shared
  with VerityRF), the TX level, with the TX delay carried as flags. Never
  during a VARA session or within 20 s of a SARA frame (a Winlink session).
- **Messages** to any station, the DX1PRD-1 bot included: numbered, acked,
  retried at 30 / 60 / 120 / 240 s, given up after 5 tries; incoming
  messages acked (every copy, as APRS asks) and shown once; our message
  heard back through a digipeater reads "digipeated".
- **Position beacon**: a fixed position, every 10 minutes or more (a shared
  Winlink channel), "=" (this station takes messages).
- **Stations heard**: position (uncompressed, compressed and Mic-E, each
  checked against Direwolf), distance and bearing, path, comment.
- **Where**: an APRS tab on the phone page, an APRS window on Windows
  (menu bar). Off until switched on; settings in aprs.json.
- Gateways next: the same 1200 modem offered to BPQ32 in place of UZ7HO.

- aprs_afsk.py, aprs_engine.py, aprs_window.py (new); audio_io.py
  (on_rx_audio tap, transmit_audio); sara_pingpong.py (_aprs_attach,
  _aprs_enable, _aprs_transmit, APRS menu); web_ui.py (APRS tab, aprs_*
  actions); pi/install_pi.sh (direwolf); build_exe.bat (direwolf folder)
- test_aprs.py (new: 55 checks, 60 with Direwolf on the machine)

## v0.9.247 — The Pi's RA-Board: levels back after a quick replug and every start; "no sound from the radio"

Field (DW3IRF, 20 and 23 Dec 2026), three things the Pi got wrong about its
own sound card:

- **A quick replug was only reported.** Unplugged and back inside one 30 s
  look, the card never read as gone, so its factory levels (Mic 35, PCM 14)
  were shown as "changed" and the next VARA ping went out at them, unheard.
  A replug is now recognised by the kernel's new USB device number for the
  card (/proc/asound/cardN/usbbus) or by Mic at its maximum -- where an
  RA-Board comes back and no working station keeps it -- and put back at
  once. The look is every 5 s, not 30. Any other change is still only
  reported (it may be an operator over SSH).
- **A Stop/Start from the page kept the wrong levels.** Only the program's
  own start put the kept levels back; every start of the modem does now,
  including the restart after each VARA call (a read, and a write only if
  they differ).
- **"No pong" when the radio's audio never arrived.** A whole evening of
  pings to K6IRF-10 timed out while its replies were plain on an HT: the
  only frames decoded were the Pi's own transmissions (crosstalk inside the
  RA-Board) and the decoder saw nothing else at all. The engine now keeps
  the raw input peak (before RX gain) for the last 30 s; when two pings in a
  row time out with that input below -55 dBFS (a received signal there
  reads about -42) between our transmission and the timeout, the log says
  NO SOUND FROM THE RADIO and points at the volume knob, the RX cable at both
  ends and the RX pot, and the Pi page shows it as a warning for 10 minutes.
  A reply heard but not decoded, or any pong, clears it.

- pi_mixer.py (usb_id_of, replug test, CHECK_S 5), audio_io.py
  (_note_raw_peak, raw_peak_between), sara_pingpong.py (_check_silent_radio,
  levels on every start), web_ui.py (pi_warnings)
- test_pi_mixer.py: +6 checks; test_silent_radio.py (new, 12 checks)

## v0.9.246 — SARA FM keeps the RA-Board's levels on the Pi

DW3IRF, 19 Dec 2026: the RA-Board was moved to a Windows PC for a test and
plugged back into the Pi. It came back at the card's own defaults: Mic
capture at its maximum (35, +23 dB) and PCM playback at 14 (-23 dB). The
station went deaf -- pings went out, no pong was decoded, the level meter
sat still -- and nothing on the page said why. It took half an hour and
amixer over SSH. DW1IRF: "I am sure out there in the field volunteers will
be at a lost on how to fix it."

pi_mixer.py, Linux only:
- SARA FM keeps the station's levels in a file of its own,
  `ra-board-levels.state` in its folder (alsactl's format: the whole card,
  no sudo). It is made by itself the first time the levels look sane (Mic
  not at its maximum, Auto Gain Control off), or with **Keep these levels**.
- **At start**, and when the RA-Board is unplugged and plugged back in while
  SARA FM runs, a card whose levels differ is put back to them, and the log
  says what it found and what it set.
- **Otherwise** a change is only reported -- it may be an operator turning a
  level down over SSH on purpose. The page shows a warning with **Put the
  levels back** and **Keep these levels**. Checked every 30 s.
- With nothing kept and the card plainly wrong (Mic at maximum, AGC on), the
  page says so and offers **Keep these levels** once it is fixed.

The menu's "Sound card" step no longer forces PCM to 100% when SARA FM keeps
levels for the station: it puts those back instead. The self-test no longer
warns about a lowered PCM then (-10 dB is DW3IRF's chosen level) -- the one
promised in 0.9.244's notes.

Also from that night, for the record: VARA S/N from the Pi to K6IRF-10 sat
at +9.5 dB whatever the power, PCM or PTT tail. A VARA Tune found it: drive
-5 dB overdrove the radio's mic input; -15 to -20 gives +25.5, the same as
SARA FM with VerityRF on Windows on the same radio (+26). The far end's VU
in a ping reply turned out not to track the drive reliably, so a flat VU is
no evidence of a limiter -- run a VARA Tune.

- Tests: test_pi_mixer.py (33).

### VARA Tune: lower when the quietest wins, and a warning when the level is flat

Windows and the Pi alike (vara_ping.py).

**What the logs showed afterwards.** The VARA Tune was not the whole story. All
day the far stations heard the Pi at the same level whatever the drive --
K6IRF-10 at VU -16 from -25 to -5, N3LO-10 at VU -42 -- and S/N stayed near +10;
every Tune picked -5 or -10. The RA-Board was then unplugged for a Windows test
and plugged back in, with no setting changed (its three controls read the same
before and after). From then on the far VU followed the drive (-18 at 0 dB,
-32 at -20 dB), K6IRF-10 heard +25.5 at -15 and -20, N3LO-10 went from ~+10 at
VU -42 to +14.5 at VU -26 at 17 dB less drive, and a VARA session ran at 1798
bps against 300-675 earlier. Both receivers changing at once puts it on this
station's transmit side: most likely a half-seated plug or cable, reseated by
the move. DW1IRF adds that N3LO-10 has always heard him less well than he hears
it, on VARA FM too.

- **Lower when the quietest step wins.** The Tune tries -20..0; when -20 is
  best it goes on to -25, then -30, while each is better. Tonight's Tune won
  at -20 with +25.5 at -15 too, and nothing said whether quieter was better.
- **"Your transmit audio isn't following the drive level."** When the far
  station's VU moves less than 4 dB over 15 dB or more of drive, the Tune says
  so and says where to look: reseat the interface's USB plug and the cable to
  the radio, then the radio's mic gain or mic processing. No setting in SARA
  FM fixes a squashed signal; a day went on looking for one.
- **Earlier runs count for an hour.** A Tune adds to the same station's
  earlier results (0.9.213), but runs from hours before -- with the plug half
  seated -- kept pulling the average back to the old answer after the fix.
  Results over an hour old, and ones kept by older versions, are left out.

- Tests: test_vara_tune_lower.py (13).

## v0.9.245 — Restart and Reboot buttons on the Pi, and guards for its VARA settings

DW1IRF: "Can we add a reboot or restart button on the sara fm pi so we don't
have to go to the pi cmd prompt to do it".

Setup tab, Linux only, below the settings buttons:

- **Restart SARA FM.** Under systemd (sara-fm.service) SARA FM closes
  cleanly -- settings, chat and speed memory saved, VerityRF and the KISS
  port shut -- and exits with code 75. The unit has Restart=on-failure, so
  systemd starts it again 5 s later; the page fills in again by itself in
  about 15 s. No sudo is needed. Started by hand (no systemd to bring it
  back) the button restarts the sound card, PTT and KISS port in place.
- **Reboot the Pi.** Runs `sudo -n /usr/local/sbin/paredn-powerdown reboot`,
  the same narrow sudo rule the webmail's Restart button uses: LinBPQ stops
  first and closes its message database, then SARA FM and the webmail, a
  sync, and systemd reboots. The button only shows when `sudo -n -l` says
  the rule is there (re-asked every 60 s, so installing it later works).
- Both ask first.

**Found on the way, and fixed: paredn-powerdown could not finish when
started from a page.** The webmail (and now SARA FM) start it from inside
their own systemd service. The script then runs `systemctl stop` on that
same service, and systemd stops a service by killing every process in it --
the script included. Run from the webmail it would stop LinBPQ and SARA FM
and die at "stopping paredn-webmail", before the sync and before the power
off or reboot. From SARA FM's page it would die one step earlier. The
script now re-runs itself first as a transient unit of its own
(`systemd-run --unit=paredn-powerdown-<pid>`), which stopping the caller
cannot reach. Run from the SSH menu it behaves as before. The installer
puts the new script in place, so the webmail's existing buttons are fixed
by the same update.

- Tests: test_power_buttons.py (21); pi/tests/test-powerdown.sh gains the
  detach checks (16).

### Three settings that silently took VARA away from the Pi

All three happened at DW3IRF in two days, each looking like "VARA Ping does
not transmit" with nothing on the page to say why:

1. **VARA drive level saved as 10** (the minus lost on a phone keyboard).
   VerityRF takes -30..0, so it was never started -- and the error then
   advised unticking "Use SARA FM's sound card and PTT".
2. **That box unticked.** On Linux VerityRF has no sound card of its own:
   it started "DEGRADED" (no audio), and the ping reported "VerityRF is
   busy", which sent the search the wrong way.
3. **"Start VerityRF only when LinBPQ makes a VARA call" (On call) off**,
   so VerityRF held the RA-Board and SARA FM's PTT failed.

Now:
- The page refuses a drive outside -30..0 before sending it, and SARA FM
  refuses it again if it arrives anyway, keeping the old value.
- On Linux the drive error no longer suggests unticking the box.
- A Linux station in Auto or VARA mode shows a standing warning at the top
  of the page for each of the three, for as long as it stays wrong.
- VerityRF saying it has no sound card is noticed, and a failed VARA Ping
  then says so (and what to tick) instead of only "busy".

### The report link waits for the report

The phone page showed "download the report" 1.2 s after Save report,
whether or not it was written; on a busy Pi that gave "report.htm - File
wasn't available". The page now waits until SARA FM says the report is
finished (up to 30 s), or shows why it could not be saved.

- Tests: test_pi_guards.py (27).

## v0.9.244 — The Pi on call: VerityRF let go after a VARA Ping

DW3IRF (Pi, 0.9.243): "Could not start SARA FM: PTT (CM108): open failed" on
the phone page. The log: a VARA Ping to K6IRF at 23:26 started VerityRF; it
was still running after the ping, and a SARA ping at 23:28 failed to open the
RA-Board.
- **VerityRF stops after a VARA Ping or Tune on call.** The ping ended with "a
  VARA program is on the door -- it keeps VerityRF", but on call LinBPQ sits on
  the door the whole time; only a call under way needs VerityRF. New
  App._door_holds_vara: on call, only while calling. Also used to choose the
  ping "through the open Winlink VARA session", which on call reported "the VARA
  session's connection is not ready".
- **A SARA ping beside idle VerityRF lets go of VerityRF's PTT first.** On the
  Pi, SARA FM keys the radio for VerityRF (its PTT server on 8330) and that
  holds the RA-Board -- Linux lets one opener have it. The PTT server is
  stopped while SARA's modem runs for the ping and started again after.
  (On Windows each program opens the RA-Board itself, which is why 0.9.219
  never met this.)
- Tests: test_always_on.py (51).

## v0.9.243 — Volunteer station, always on: SARA and VARA FM both listening

DW1IRF, 2026-12-17: "a SARA FM version for users where it will work similar to
a Gateway this way we don't have to close and open the application each time we
change winlink express session" -- "we will just keep the SARA FM running and
always listening and when we open a session it just connect to either packet
kiss port or Vara tcp port."
- **A third station role, "Volunteer, always on"** (gateway_role.ROLE_ALWAYS_ON;
  Settings > Devices > Modem > This station is, and the installer's first page).
  SARA FM does what BPQ32 does on a gateway: it starts its own VerityRF on the
  VARA port (8300, this PC only, status port 8320, rig control off) and keeps it
  running beside SARA's modem (Modem: SARA). Winlink Express's Packet session
  goes to the KISS port and its VARA FM session to VerityRF's port, opened and
  closed as often as wanted; nothing switches and nothing needs restarting.
  Incoming VARA FM P2P calls are heard too.
- The two take turns keying the radio through the radio lock (PAREDN-RADIO;
  radio 2: PAREDN-RADIO-2), as on the gateways. VerityRF gets it through
  VERITYRF_PTT_RADIO_LOCK, so PAREDN's VerityRF 0.1.28-paredn.2 or later is
  needed (it is in SARA FM's verityrf folder).
- **gateway_role.Keeper** starts VerityRF once SARA's modem is up and the radio
  is idle (opening the RA-Board releases PTT, which would cut a transmission),
  starts it again if it quits (3 times in 10 minutes, then it is left stopped
  and the log says so), stops it with the modem (Stop) and with SARA FM.
- **PTT:** an RA-Board (CM108, also a Digirig Lite), VOX or Hamlib. A COM port
  (RTS/DTR, CI-V: a Digirig Mobile) opens in one program only, so always on is
  refused for those, with why; they keep Auto. Windows only for now (the Pi has
  Auto's "On call").
- VARA Ping and VARA Tune work as on a gateway: a second VerityRF for the ping,
  taking turns through the lock, refused while VerityRF is in a session or
  transmitting. VARA Tune's best drive becomes the station's VARA drive level,
  and VerityRF restarts with it when the radio is idle. Winlink Express talks to
  VerityRF directly, so its sessions use that one level for every station (the
  per-station drive levels apply to VARA Ping).
- Station report: "Modem: Always on -- SARA on the KISS port and VerityRF on
  VARA port 8300 ...".
- **VCRUNTIME140.dll next to verityrf.exe** (4F1PUZ-10, a fresh Windows 10:
  "VCRUNTIME140.dll was not found"). build_exe.bat copies SARA FM's own copy
  into the verityrf folder, so the installer puts it in SARA FM's verityrf
  folder and in C:\VerityRF on a gateway.
- Tests: test_always_on.py (44).
- **Pi menu, updating from a bundle** (DW3IRF, 0.9.232 -> 0.9.243): the 0.9.243
  zip had no webmail, so the menu found an old bundle's 1.21.0 still in
  ~/paredn-station and offered to put it over the station's 1.32.0 (it only
  checked that the two differed). Now only a newer webmail is offered. And the
  "NEWER than the one about to be installed" question, asked inside $( ), drew
  its screen into the captured folder name ("cd: ...: File name too long");
  it is drawn on the terminal now. The Pi bundle carries webmail 1.32.0 again.

## v0.9.242 — Automatic TX level remembers where a level vanished

DW1IRF -> DX1FLR-10 (both 0.9.241):
- **The rescue worked.** "only our louder frames are reaching DX1FLR-10 ...
  up 3 dB" fired, and all three sessions completed: 9.9 kB, 3.8 kB back,
  and 14.7 kB at 659 bps.
- **But it happened three times in eight minutes.** After each rescue,
  DX1FLR kept measuring DW1IRF's quieter frames 1.8-4.2 dB better. The
  loop walked back down to -6.8 dB, the quieter frames (about -8.3 dB)
  vanished again, and the result was a REJ/poll stall each time.
- **Why.** Better S/N right up to a cliff is real on that path, so the loop
  has to remember the cliff.
- **The fix.** When a level vanishes at offset o, the offset never again
  goes below o + 1.5 + 0.5 dB. The quieter frames stay 0.5 dB above where
  they disappeared.
  - The floor is kept per station with the offset (settings
    "level_floors") and shown in the station report: "DX1FLR-10 -4.8 dB
    (not below -4.8)".
  - Auto-Tune or Save for that station clears it.
- Tests: test_level_loop.py (42).

## v0.9.241 — Automatic TX level: when one of the two levels never arrives

DW1IRF -> DX1FLR-10 (both 0.9.240):
- **The first sessions went well.** 11 kB went from DW1IRF at 1142 bps.
- **The next three failed** with REJ / poll loops. DW1IRF's Automatic TX
  level had settled 6.8 dB under its TX level setting. At that point EVERY
  quieter frame was lost: DX1FLR's log shows exactly every other
  transmission missing (SABM, RR, the 305-, 492- and 509-byte frames),
  while the louder ones arrived at S/N +29 dB.
- **Why the loop never moved.** A frame that doesn't decode can't be
  measured. DX1FLR never had both levels to compare, so it never reported
  a difference, and DW1IRF's speed control saw "0 lost".
- **The fix.** The link report already says how many frames of each level
  were measured. 3 or more of one level and none of the other now means
  the missing level isn't getting through. The level moves toward the one
  that is, by the whole dither span (3 dB), and the log says so. Each new
  batch of that evidence moves it again; once both levels arrive, normal
  measuring takes over.
  - In the channel simulation with frames below a level simply lost: from
    -9 dB it climbs out and keeps both levels above the cliff.
- Tests: test_level_loop.py (37).

## v0.9.240 — DCD ignores a quiet 1 kHz whine; Automatic TX level seen working

DX1FLR (0.9.239, DCD "SARA-PP signals only"), one night's report:
- **The DCD lamp was mostly yellow.** "DCD busy 15s ... SARA-PP signal ...
  level -50 dBFS ... fill tone +19 dB" was logged 30+ times. Something at
  the input whines near 1 kHz, close to SARA FM's fill tone. Hovering
  around -50 dBFS, the "never busy below this" floor, it kept dropping out
  for a moment, so it was never heard 12 s unbroken and never marked
  foreign. It cost a session: DX1FLR waited 27 s for "clear" ("held by
  another SARA FM station's carrier ... -50 dBFS") while DW1IRF polled
  three times and gave up (DM).
  - A fill tone more than 20 dB below the weakest station heard in the last
    10 minutes doesn't count as a station. On FM a station's audio arrives
    at much the same level however strong its signal; DX1FLR's callers were
    at -8..-22 dBFS. With no station heard yet, it behaves as before.
  - Dropouts shorter than 1.5 s don't restart the 12 s count that marks a
    steady tone as foreign.
  - In "SARA-PP signals only" the stuck-DCD log line no longer suggests
    switching to it. It points at the whine instead (cabling, the
    interface's ground, USB noise).
- **Automatic TX level (0.9.239) worked on the air.**
  - "Auto level to DW1IRF: -2.0 dB ... DW1IRF decodes our quieter frames
    6.8 dB better", then -3.0 dB: DX1FLR had been overdriving DW1IRF.
  - DW1IRF's frames arrived alternating -10 / -13 dBFS, which is its own
    dither working.
- Tests: test_dcd_quiet_whine_below_stations. Without the fix it fails the
  same way the field did: busy 47%, and the wavering whine never marked
  foreign.

## v0.9.239 — Automatic TX level: the far station sets our level

DW1IRF: "this is what I have always been chasing since we had the problem
with tuning and adjusting audio settings. I always wanted to have a standard
setting for each Gateway." Following Aether FM (KK4ODA). Its VARA FM
side-by-side doubled VARA's rate from the drive level alone, and its ADR-0117,
"The far station calibrates the level" (MIT/Apache), is the method used here.
On FM only the OTHER station's receiver sees what our level did. Too low and
the radio's noise wins. Too high and the mic or deviation limiter clips the
OFDM peaks. DX1FLR on VARA FM showed it: S/N +1.7 dB hot, +26 dB at -18 dB.

- **Every session tunes itself.** Frames to a station alternate between
  1.5 dB below and 1.5 dB above our level. The far station measures each
  frame's data-carrier S/N, an error-vector figure that shows clipping as
  well as noise. Its next link report says how much better the louder
  frames decoded than the quieter ones. We step toward the better side:
  - half the difference, with a 0.5 dB deadband;
  - at most 1 dB down or 0.5 dB up per report;
  - 2 dB down when quieter is better by 6 dB or more (heavy clipping), and
    1 dB up when louder is better by 2 dB or more;
  - kept within -12..+6 dB of the TX level setting;
  - a report on a new mode is skipped, so Auto's speed steps aren't taken
    as level verdicts.
- **Each station on its own.** A gateway serving many callers settles on
  each caller's best level in the session, on top of its one TX level. The
  learned offset is saved per station, so the next session starts there.
  Auto-Tune or Save for a station starts its offset at 0 again.
- **Only the modem's own digital level moves.** The Windows volume, the
  radio and the TX level setting stay as set. The level never goes past
  the sound card's full scale.
- **On the air:** a 3-byte tag at the very end of each batch, after the link
  report. The link report gains 3 bytes (difference in 0.25 dB, frames
  measured). Capability CAP_LEVEL (0x20): a station tags only frames to a
  station that has said it measures. Older stations read their report
  exactly as before, never see the tag, and are never dithered to. BPQ32 and
  AX.25 see nothing new.
- **Settings > SARA Setup > Link > "Automatic TX level"**, on by default.
  The log says "Auto level to K6IRF-10: -2.0 dB from the TX level setting
  (K6IRF-10 decodes our quieter frames 1.8 dB better)" each time it has
  moved 1 dB. The station report has an "Auto level:" line with each
  station's offset.
- **Simulated FM channel with a mic limiter (QPSK Wide):** from 6 dB too
  hot and from 10 dB too quiet, both settle near the same best level
  within 5 to 11 reports.
- **Not changed:** VARA FM. VerityRF has to stay VARA-compatible, so its
  level is still fm_drive and VARA Tune.
- Tests: test_level_loop.py (31). test_scatter / test_ldpc now allow the
  new caps bit.

## v0.9.238 — Why a VARA ping goes unanswered; gateway log wording

DV1UK-10's report: two VARA Pings to DW1IRF-10 got no answer, and the log
was misleading.
- An unanswered VARA Ping now says the three usual reasons:
  - the far station answers only while its VARA program is open and
    listening. A volunteer's SARA FM on its own doesn't answer VARA FM.
  - it answers only the callsign that program registered (DW1IRF-10 is not
    DW1IRF).
  - wide and narrow don't hear each other.
- A gateway's VARA Ping logged "(narrow)" while its VerityRF ran wide. It
  now names the bandwidth it actually uses, which is BPQ32's VerityRF's.
- On a gateway, "VARA port 8300 is taken -- by an old VerityRF ...?" is
  replaced by "VARA port 8300 is BPQ32's VerityRF's, as it should be".
- Tests: test_two_radios.py (33).

## v0.9.237 — A gateway warns when BPQ32's VerityRF has no drive level

DX1FLR-10: with no fm_drive in verityrf.toml, BPQ32's VerityRF transmitted at
its own -5 dB. DW1IRF heard it at S/N +1.7 dB. After adding
`fm_drive = -18`, it was +26 dB both ways. Installing 0.9.236 doesn't change
a file that's already written, so other gateways could still be running at
-5 dB.
- On a gateway, SARA FM reads BPQ32's verityrf.toml (this radio's file) once
  per run.
  - With no fm_drive, the log warns that it transmits at -5 dB, too hot,
    and says how to fix it: Set up VARA FM's drive level, or the line to
    add, then restart BPQ32.
  - A level above -10 dB gets a gentler note.
  - At -18, nothing is logged.
- Tests: test_two_radios.py (31).

## v0.9.236 — Set up VARA FM writes the VARA drive level

DX1FLR: "The VARA FM audio is too hot while the SARA FM is just right ... I
adjust the Volume control of the PC down and VARA FM now got a good Ping. But
now the SARA FM is too weak." BPQ32's VerityRF takes its TX level only from
verityrf.toml. Set up VARA FM never wrote one, so it used VerityRF's own
default of -5 dB, about 13 dB hotter than PAREDN's -18. The Windows volume
is shared by SARA FM and VerityRF, so lowering it for one starved the other.
- Set up VARA FM has a "VARA drive level (dB)" box (-30 to 0) and writes it
  as `fm_drive` under [modem]. It opens with the file's value, else the
  station's VARA drive, else -18. The read-back check includes it.
- The Windows volume stays where SARA FM is right. VARA FM's level is set
  here.
- On a gateway, VARA Tune's advice names this box.
- Tests: test_verityrf_setup.py (57).

## v0.9.235 — Two radios at one station (VHF and UHF)

DW1IRF: "How can we use SARA FM if we have 2 radios like in our DU3FS Gateway.
VHF and UHF" -- DU3FS, DV1UK, DV1OTT and 4I1JKA run two. The same callsign
and SSIDs are used on both radios (-10 gateway, -4 BBS, -8 digipeater).

Each radio gets its own copy of SARA FM. Settings, levels, logs and the
single-copy check already belong to a copy's folder. What the two copies
must not share is now kept apart:

|                       | radio 1           | radio 2               |
|-----------------------|-------------------|-----------------------|
| folder                | C:\SARA-FM        | C:\SARA-FM-2          |
| VARA port (VerityRF)  | 8300              | 8400                  |
| VerityRF status port  | 8320              | 8420                  |
| radio lock (gateway)  | PAREDN-RADIO      | PAREDN-RADIO-2        |
| BPQ32's VerityRF file | verityrf.toml     | verityrf-radio2.toml  |
| KISS port             | the station's own | its own (8106 to start) |

- **Settings > Devices > Modem > Add a second radio on this PC:** copies the
  installed program to C:\SARA-FM-2 with station-radio.txt "2". The first
  radio's settings, levels and logs are not copied. On a gateway, the copy
  starts with Windows and restarts after a crash, as the first copy does.
  SARA-FM-Setup updates C:\SARA-FM-2 too from then on.
- **Radio on this PC: 1 / 2** in the same place, for a copy made by hand.
- **Set up VARA FM** in radio 2's copy writes verityrf-radio2.toml (VARA port
  8400, status port 8420, lock PAREDN-RADIO-2), checks it with
  `verityrf --config <file> --print-config`, and gives the BPQ32 line
  `ADDR 127.0.0.1 8400 PATH C:\VerityRF\verityrf.exe --config <file>`. If a
  BPQ32 doesn't take options in PATH, start that VerityRF from a shortcut.
- A gateway watches its own radio's VerityRF (8320 or 8420). The VerityRF
  that SARA FM starts itself (Auto, VARA Ping) is told the matching status
  port, and a gateway's ping VerityRF still has none.
- verityrf.toml now writes `status_port = 8320` out. That is VerityRF's
  default, so radio 1's file means the same as before.
- Tests: test_two_radios.py (26), test_verityrf_setup.py (52).

## v0.9.234 — New-version notice from dx1prd.org, with a download link

DW1IRF: "just upload the latest version on our dx1prd.org website and then SARA
FM when it detects a new version be able to provide a download link in the app".
- SARA FM first asks https://dx1prd.org/downloads/sara-fm/latest.json, and
  GitHub after that. The file is three lines: version, url and notes (see
  docs/latest.json.example).
- Its "url" is the link the status-bar notice opens. It can be the installer
  itself, so the browser downloads it, or a page. Help > Check for a new
  version shows the note and asks "Download it now?".
- Only an https link on dx1prd.org or github.com is followed. Anything else
  opens the downloads page instead, so a typo or a changed file can't send a
  volunteer to someone else's download.
- Nothing is sent but the request itself, with SARA FM's version in the
  User-Agent. No callsign is sent, as before.

## v0.9.233 — Pi: a VARA gateway is called with ATT 2, then C CALL

DW3IRF's first webmail test over VARA: LinBPQ's script `C 2 K6IRF-10` never
reached SARA FM's VARA port. LinBPQ refuses that form for a VARA port, and
the script's ELSE then called K6IRF-10 on SARA FM. A VARA port is attached
first and then called (DW1IRF: "ATT port number ... and then directly C
CALLSIGN-10").
- paredn-setup writes a `VARA:` gateway as `ATT 2` then `C CALL` in the RMS
  connect script. docs/RASPBERRY_PI.md is updated to match.
- Tests: pi/tests/test-paredn.sh.

## v0.9.232 — VARA Tune's result in the ping picture; live RX level during a VARA ping

DW3IRF on 0.9.231: VARA Ping now showed its result, but VARA Tune showed
nothing, even at the end, and the RX level never moved during a Ping or Tune.
- VARA Tune: 0.9.231 put only text in the picture and left the S/N boxes
  empty, because a Tune has no single ping to show. The boxes now show the
  best drive level's average S/N in both directions. Underneath is each drive
  level tried, with the best one marked.
- RX level: VerityRF's status port opens about 1 s after it starts. SARA FM's
  first try came too early ("Connection refused") and the next try was 3 s
  later, so a 5 s ping was nearly over before any reading arrived. It now
  retries every 0.4 s until the first connection, and the refusal while
  VerityRF is starting is no longer logged as a problem.
- Tests: test_ptt_server.py (23).

## v0.9.231 — A VARA Ping's answer in the phone's ping picture

DW3IRF: after 0.9.230 the Pi's VARA Pings to K6IRF were answered (log:
"K6IRF answered the VARA FM ping: they hear you S/N +25.0 dB, you hear them
S/N +21.1 dB"), and VARA Tune got 5 of 5 and chose -15 dB. The phone still
looked like "no result": its ping picture, the S/N boxes, was drawn only by
SARA FM pings. A VARA answer went only to the log and a short line under the
status.
- VARA Ping fills the same boxes now: "You hear K6IRF" with our S/N, and
  "K6IRF hears you" with theirs. The VU at both ends goes underneath, and no
  answer shows as a timeout saying why. VARA Tune puts its per-level summary
  there too.
- Tests: test_ptt_server.py (20).

## v0.9.230 — VerityRF on the Pi gets SARA FM's RX gain

DW3IRF: the Pi's VARA Ping keyed and K6IRF's pong was heard on the radio,
but no S/N came back: VerityRF didn't decode it. The interface's capture
level is set low on the Pi (Mic 29%), and SARA FM makes up the rest in
software (RX gain +24 dB). VerityRF took the raw samples, some 20 dB down.
- On Linux VerityRF is now started with SARA FM's RX gain as its own input
  gain (VERITYRF_AUDIO_INPUT_GAIN_DB, held to VerityRF's -20..+20 dB).
  Windows is unchanged: there the recording level is kept where VARA FM
  wants it.
- Tests: test_ptt_server.py (18), test_vara_mode.py (the Check knows the
  new variable).

## v0.9.229 — Volunteers install to C:\SARA-FM

K6IRF: SARA-FM-Setup put volunteers' SARA FM in
%LOCALAPPDATA%\Programs\SARA FM, inside the hidden AppData folder, so
users couldn't find it, for example to point Winlink Express at it. Now
every new install goes to **C:\SARA-FM**, as gateways already did.
- Not Program Files: SARA FM keeps its settings and logs next to itself, and
  Program Files can't be written without administrator rights. C:\SARA-FM
  needs none.
- An installed copy is now recognised by the installer's station-role.txt
  wherever it is (for the one-time switch to Auto and the early VARA port),
  and the old AppData folder too.
- An upgrade still installs where the copy already is. To move a copy that
  sits in AppData, uninstall and install again: its settings are brought
  over (the search now includes %LOCALAPPDATA%\Programs).
- Tests: test_install.py (67).

## v0.9.228 — SARA FM's PTT for VerityRF is opened before it keys

DW3IRF: VerityRF ran (ALSA, PTT through SARA FM) and sent its ping, but the
radio never keyed. SARA FM's PTT for VerityRF (0.9.226) was made and never
opened, so VerityRF's "T 1" was answered and keyed nothing. It is opened now,
on the RA-Board and GPIO pin SARA FM's own modem uses.
- Tests: test_ptt_server.py (16: opened before keying, released and closed
  on stop).

## v0.9.227 — VerityRF on Linux told to use ALSA

DW3IRF (Pi 4, 32-bit Raspberry Pi OS: VerityRF armv7): with the PTT
working, VerityRF still ran degraded with "Audio backend failed: not
available in this build". Its default on Linux is PulseAudio, which PAREDN's
Pi build leaves out. On Linux SARA FM now starts it with --backend cpal
(ALSA). That is what the device names SARA FM hands it
("plughw:CARD=Device,DEV=0") belong to.
- Tests: test_ptt_server.py (13), test_vara_mode.py (DU3FS's Windows
  command line checked as Windows).

## v0.9.226 — On the Pi, SARA FM keys the radio for VerityRF

DW3IRF, the first VARA Ping on the Pi: VerityRF said "PTT device '0d8c:0012'
not found" and ran degraded. On the Pi SARA FM opens the RA-Board through
hidapi's libusb back end, which takes the board from the kernel. That leaves
no /dev/hidraw, and on Linux VerityRF keys a CM108 only through hidraw.
- **ptt_server.py.** While VerityRF runs for SARA FM on Linux, SARA FM
  answers on 127.0.0.1:(VARA port + 30), 8330, with the rigctld commands
  VerityRF's PTT uses: "T 1" / "T 0" -> RPRT 0, "t" -> 0/1, anything else
  -> RPRT -11. VerityRF runs with --ptt rigctld --rigctld 127.0.0.1:8330 and
  keeps its own lead and tail. SARA FM's own PTT does the keying, so the
  CM108 through libusb, Pi GPIO, RTS/DTR, CI-V and Hamlib all work for
  VerityRF now. Pi GPIO and CI-V had no VerityRF keying before.
- The radio is never left keyed: it is released when VerityRF's connection
  goes, when the server stops (with VerityRF), and after 35 s keyed
  (VerityRF's own limit is 30 s).
- Checked against the real VerityRF 0.1.28-paredn.2 built for Linux: a ping
  keyed through the server with the 0.6 s lead.
- pi/build_verityrf_pi.sh: on a Pi with less than 3 GB of memory, one job,
  no debug info, no LTO, and a 3 GB swap file. The DW3IRF build did finish,
  but its last step is the heaviest.
- Windows is unchanged (VerityRF keys the RA-Board itself).
- Tests: test_ptt_server.py (12).

## v0.9.225 — Auto "on call": LinBPQ on the Pi reaches VARA FM gateways

K6IRF chose this way (A): VerityRF only for the call, SARA FM's modem the
rest of the time. The Pi is tested as a user station first.
- **On call** (vara_door._OnCall, setting vara_on_call: on by default on
  Linux, off on Windows; Devices > Modem and the phone's Settings):
  - LinBPQ connects to the VARA port when it starts and stays there. Before,
    that switched Auto to VerityRF for good.
  - Now SARA FM answers the program's setup commands itself and remembers
    them: MYCALL (with REGISTERED, as VerityRF answers), LISTEN, BW, CHAT,
    and the rest.
  - A CONNECT asks for VerityRF. The remembered setup is replayed to it, its
    answers kept from the program. The station's own VARA drive goes first,
    then the CONNECT, then bytes pass through on both ports.
  - 8 s after DISCONNECTED, VerityRF stops and SARA FM's modem comes back,
    with LinBPQ still connected.
  - LinBPQ's own KISS link is dropped for the call when it is idle, and
    reconnects. A Packet session moving data turns the call away
    (DISCONNECTED to the program).
  - A station on call can't be called on VARA FM: it is a client.
- **LinBPQ's bpq32.cfg** (pi/lib/paredn-gen.sh) gets a VARA FM port, port 2,
  ADDR 127.0.0.1 8300, once VerityRF is built (or with VARA_ENABLE=1;
  VARA_ENABLE=0 leaves it out).
- **RMS gateways**: "VARA:4I1JKA-10" is called on port 2 (C 2 ...); a plain
  callsign stays on SARA FM (C 1 ...). The setup wizard says so.
- docs/RASPBERRY_PI.md: the mail-through-VARA part.
- Tests: test_vara_door.py (72: the door on call, and the window switching
  for LinBPQ's call and back), pi/tests/test-paredn.sh (the VARA port and
  VARA: gateways).

## v0.9.224 — VerityRF on the Raspberry Pi (first steps)

K6IRF wants the Pi station (DW3IRF: SARA FM, LinBPQ and PAREDN Webmail on a
Pi 4, run from the phone) to reach VARA FM gateways too.
- **pi/build_verityrf_pi.sh** builds PAREDN's VerityRF on the Pi (Rust and
  the ALSA/udev headers, cpal + serial + cm108, no Hamlib, no PulseAudio).
  It adds a swap file when there is under 3 GB of memory, checks for
  "paredn" and the radio lock, and installs into ~/sara-fm/verityrf. This
  feature set was checked to build on Linux here. Cross-building for the Pi
  isn't possible in this workspace, because Rust's download site is blocked.
- **The sound card on Linux.** SARA FM's PortAudio name ("USB Audio Device:
  - (hw:2,0)") is matched to VerityRF's ALSA name for the same card
  ("plughw:CARD=Device,DEV=0") through /proc/asound/cardN/id
  (vara_mode.alsa_device).
- **The phone page** has VARA Ping and VARA Tune buttons, the result under
  the status line, and the VARA drive level in Settings.
- **VARA Ping with LinBPQ on the KISS port.** LinBPQ stays connected all the
  time, so the old "close the Packet session first" refusal blocked every
  ping. Now only a session moving data refuses; an idle KISS program is
  dropped for the ping and reconnects.
- docs/RASPBERRY_PI.md: a VARA FM through VerityRF section.
- Not yet: a VARA port in LinBPQ's bpq32.cfg. LinBPQ would stay connected to
  it, and in Auto that keeps VerityRF on and SARA FM's modem off for good.
  It needs a decision first.
- Tests: test_vara_mode.py (Pi ALSA names), test_offline.py (the page's VARA
  controls).

## v0.9.223 — Set up VARA FM: a VARA FM digipeater callsign

K6IRF: SARA FM's digipeater only repeats SARA FM frames. A VARA FM caller
going via DV1UK-8 needs BPQ32's VerityRF to digipeat, which is its
modem.fm_digipeater setting (off unless set). Set up VARA FM wrote the
settings file without it, so a hand-added line was lost on every rewrite.
- **"VARA FM digipeater"** callsign box in Set up VARA FM. It writes
  fm_digipeater and checks that VerityRF reads it back. It is filled from
  verityrf.toml, or for a first setup from SARA FM's digipeater alias when
  that digipeater is on. Empty means no digipeater; a callsign that isn't
  valid is refused.
- Tests: test_verityrf_setup.py (52).

## v0.9.222 — The digipeater keeps the alias in the path

K6IRF: Winlink Express at DW1IRF connected to 4I1JKA-4 via DV1UK-8, the
digipeater alias of the DV1UK-10 gateway. The connection never came up,
and after Winlink Express hung up, 4I1JKA-4 kept polling for a minute.
- **Cause.** The digipeater replaced the alias with its own callsign
  (DV1UK-8 -> DV1UK-10*). 4I1JKA-4 answered via DV1UK-10. Winlink Express
  expects the path it called on (DV1UK-8), so it took the UA and I-frames
  for another connection and sent DM. Those DMs went out already marked as
  repeated, so no digipeater carried them. The caller kept repeating its
  SABM, and 4I1JKA-4 kept polling until its retries ran out. The same
  substitution set off the false "a frame from DW1IRF... this station
  didn't send it" note.
- **Fix.** A frame sent via an alias is repeated with the alias kept and
  only its H bit set (DV1UK-8*), as AX.25 digipeaters do, so both ends see
  the path they set up.
- Tests: test_offline.py digipeater checks (the alias kept; the reply
  repeated the same way).

## v0.9.221 — Simple settings, with "Show advanced settings"

K6IRF: volunteers are used to VARA FM, which has little to set. SARA Setup
and Devices now show only his list until "Show advanced settings" (at the
bottom of either window) is ticked:
- **SARA Setup:** Station (My callsign, Gauge title, Also answer pings to)
  and the KISS TCP port.
- **Devices:** Sound card and PTT (input, output, PTT, RA-Board and Detect,
  GPIO, Test PTT, Test tone, serial port, Pi GPIO, CI-V, Hamlib).

Everything else stays set and working, just out of sight: the KISS
frame's other rows, SARA Chat, Link, Digipeater, Modem, Levels and timing,
and RX level. The box is remembered (show_advanced); a new install and an
upgrade start simple.
- Tests: test_simple_view.py (9).

## v0.9.220 — SARA FM ping during a VARA FM session; Set up VARA FM remembers the radio

K6IRF:
- **SARA FM ping with Winlink's VARA FM session open.** In Auto,
  VerityRF had the radio and Ping said "switch the Modem to SARA". Now, if
  VerityRF is idle (the session window open, no link), SARA FM's modem
  starts beside it for that one ping and stops again on the pong or
  timeout. The VARA FM session stays open throughout. While VerityRF is
  linked or transmitting, the ping waits: opening the RA-Board releases PTT,
  which would cut a VARA transmission. In plain VARA modes the message
  now says "SARA or Auto".
- **Set up VARA FM remembers the radio.** The microphone, speakers, PTT,
  bandwidth and port were blank every time the window opened. It now opens
  with what verityrf.toml has. With no settings yet, it starts from SARA
  FM's own sound card and RA-Board, which on a gateway is the same radio.
  SARA FM's cut-off device names are matched to VerityRF's full ones.
- Tests: test_gateway_role.py (53), test_verityrf_setup.py (47).

## v0.9.219 — A VARA drive level per station

- **A VARA drive level per station** (K6IRF). SARA FM levels were already
  saved per station; VARA FM had one drive level for all.
  - VARA Tune saves the best level for the station it tuned
    (settings: vara_drives).
  - VARA Ping sends it ahead of the PING.
  - In Auto, a Winlink VARA FM session's CONNECT to that station gets a
    DRIVELEVEL first through the VARA port. VerityRF's OK to it is kept from
    the program. A station without its own level goes back to the general
    one, so the last station's level never carries over.
  - A base callsign finds a station's level when only one is saved for it.
  - The general "VARA drive level" is for stations without their own.
  - Not in the VARA modes outside Auto, where the program talks to VerityRF
    directly.
- Tests: test_vara_door.py (+11), test_install.py (+1).

## v0.9.218 — A gateway answers SARA FM pings to its gateway callsign

K6IRF, pinging the DV1UK gateway from DW1IRF: SARA FM answered only DV1UK,
and BPQ32's VerityRF only DV1UK-10. So a caller had to change the target
between a SARA FM ping and a VARA FM ping.
- **SARA Setup > Station > "Also answer pings to"**: callsigns this station
  also answers SARA FM pings to. On a gateway, that is its callsign with
  SSID, as VARA FM callers use it (DV1UK-10); several are separated with
  commas. The pong comes from the callsign that was pinged, so the caller
  sees the station it called. An SSID not listed is another station and is
  not answered. Callers now ping DV1UK-10 on both modems.
- **Back to a volunteer station** ("This station is") sets Modem: Auto again.
  On DW1IRF it had stayed on SARA after the gateway install, and Winlink
  Express's VARA FM session found nothing on port 8300.
- Tests: test_gateway_role.py (49).

## v0.9.217 — Set up VARA FM; twin CM108 boards; VARA Ping on a gateway

K6IRF, first gateway install on his own station:
- **"Set up VARA FM..."** is the new name of "Set up VerityRF for a gateway...",
  so it reads as the VARA FM side of the gateway.
- **Writing the settings with BPQ32 running.** The setup's copy of
  verityrf.exe into C:\VerityRF failed (BPQ32's VerityRF was running from
  there), and that also stopped the settings being written. Now a blocked
  copy uses the VerityRF already in C:\VerityRF and writes the settings
  anyway. The setup also starts with C:\VerityRF\verityrf.exe when
  SARA-FM-Setup put it there.
- **Two CM108s with the same USB id.** K6IRF has the radio's RA-Board and a
  CM108 for the PC's speakers, both 0d8c:0012. VerityRF given "0d8c:0012"
  keys the first one Windows lists, which could be the speakers' adapter.
  - Twin boards are now told apart by their Windows device path, which
    VerityRF opens with hidapi's open_path (cm108.rs), as on a Pi by
    /dev/hidraw. This covers Set up VARA FM and SARA FM's own VARA modes.
  - The setup's PTT list names the boards as SARA FM does ("RA-Board-1
    (0d8c:0012)"), with SARA FM's own RA-Board selected first.
- **VARA Ping and VARA Tune on a gateway.** They refused with "a program is
  on SARA FM's KISS port", but on a gateway BPQ32 is always there.
  - On a gateway SARA FM now starts a VerityRF of its own for the ping,
    beside its modem: same radio and sound card, the radio lock, its own
    port, no status port (8320 is BPQ32's), and the bandwidth from BPQ32's
    verityrf.toml.
  - It starts only while SARA FM and BPQ32's VerityRF are both idle, because
    opening the RA-Board releases PTT. Otherwise the log says "the radio is
    busy (...) -- try again in a moment".
  - A verityrf.exe without the radio lock is not started there.
  - VARA Tune on a gateway says what to put in verityrf.toml
    (fm_drive = N) for BPQ32's VerityRF.
- build_exe.bat's last lines point both volunteers and gateways at
  SARA-FM-Setup. The zip is for running by hand.
- Tests: test_gateway_role.py (41), test_verityrf_setup.py (twin boards,
  blocked copy, SARA FM's board first), test_vara_mode.py (Windows paths).

## v0.9.216 — The gateway side: one installer, a shared radio, BPQ32's VerityRF watched

PAREDN gateways run BPQ32 with two modems on one radio: VerityRF (started by
BPQ32) for VARA FM callers, SARA FM for SARA FM callers.
- **One installer, a choice.** SARA-FM-Setup's first page asks "What is this
  PC?": a volunteer station (as before: %LOCALAPPDATA%\Programs\SARA FM,
  Modem: Auto) or a PAREDN gateway. A gateway gets:
  - C:\SARA-FM;
  - PAREDN's VerityRF in C:\VerityRF, where BPQ32.cfg's PATH points. A
    VerityRF that BPQ32 is running is moved aside (verityrf-old.exe), so
    BPQ32 keeps going; the new one is used from BPQ32's next start. It is
    never removed by an uninstall;
  - Start with Windows through SARA-FM-keep-running.bat (in the user's
    Startup), which starts SARA FM again after a crash but not after a
    normal close;
  - on first start, "Set up VerityRF for a gateway" opens by itself
    (--setup-gateway). BPQ32.cfg stays the sysop's.
  The answer is in station-role.txt and remembered by the installer, so an
  upgrade asks nothing and keeps every setting.
- **The station's role** (gateway_role.py), also in Settings > Devices >
  Modem > "This station is". A gateway runs Modem SARA (never switched to
  Auto, and no early VARA door: port 8300 is BPQ32's VerityRF's).
- **Shared radio lock** (radio_lock.py). On a gateway SARA FM's PTT takes an
  OS file lock, %ProgramData%\PAREDN\PAREDN-RADIO.lock, from before keying to
  after releasing. PAREDN's VerityRF 0.1.28-paredn.2 takes the same lock
  (ptt.radio_lock in verityrf.toml, which the gateway setup now writes), so
  the two never transmit together. The OS frees it if a modem crashes. After
  15 s of waiting a modem transmits anyway and logs it. The gateway setup
  leaves the key out for an older verityrf.exe, which would refuse it, and
  says so. build_exe.bat warns about such a build.
- **BPQ32's VerityRF watched** (127.0.0.1:8320). Each VARA FM session is
  logged with the peer, its length, bytes each way and S/N. While VerityRF is
  linked or transmitting, the lamps and gauges show it; otherwise they show
  SARA FM.
- Tests: test_gateway_role.py (29, including a lock held by another process
  and by one that crashed). test_verityrf_setup.py has the radio lock (38),
  and test_install.py the role (63).

## v0.9.215 — PAREDN's VerityRF ships in SARA FM's source

K6IRF: "the VerityRF folder that we add before we run build_exe.bat -- can we
not add it on the source?" The source now carries verityrf\verityrf.exe:
PAREDN's build, 0.1.28-paredn.1, built by K6IRF with build_verityrf.bat. It
comes with VerityRF's LICENSE, SOURCE.txt (where its source is, as the GPL
requires) and PAREDN-CHANGES.md. build_exe.bat puts all four into every build
and installer, so VARA FM's ping and VARA Tune work out of the box, on any PC.
- **"VARA lvl" in the SPEED caption** stayed at 1 at full speed (K6IRF).
  VerityRF reports a level for each direction, and SARA FM showed the
  receive one. When sending, the station's answers are short acknowledgements
  that stay at level 1 while our own level climbs. It now shows the level of
  the direction carrying the data, the faster one.

## v0.9.214 — VerityRF keys the radio as early as SARA FM does

K6IRF, side by side on 4I1JKA-10:
- "You hear": VARA FM +18.3, VerityRF +18. The receive side agrees.
- "They hear you": VARA FM +25.0 (VU -28), VerityRF +18 (VU -32). That is
  7 dB worse S/N for only 4 dB less level.

SARA FM's TX delay at DW1IRF is 600 ms (the radio is keyed over RemoteRig).
VerityRF keys only 50 ms before its audio by default ("lead 0.050 s"), so the
start of each transmission went out before the radio was fully on the air.
VARA FM has its own TX Delay.

- SARA FM's TX delay is now handed to VerityRF as its PTT lead
  (VERITYRF_PTT_LEAD, 0-2 s), for pings, VARA Tune and Winlink sessions alike.
  VerityRF's start-up line shows it, e.g. "(lead 0.600 s, ...)".

## v0.9.213 — VARA Tune: 5 pings, up to VerityRF's loudest, adding up per station

K6IRF compared VARA FM's ping with SARA FM's VARA Ping on four gateways
(4I1JKA-10, DV1UK-10, DX1FLR-10, DV1XQX-10):
- How we hear them: much the same with both.
- How they hear us: 4-8 dB worse S/N with VerityRF at the -12 dB that VARA
  Tune had chosen. The gateways' VU showed VerityRF 8-14 dB quieter than VARA
  FM at its -18, so the two drive scales differ.
- 0.9.212's VARA Tune never tried anything louder than -8 dB.

Changes:
- **VARA Tune: 5 pings**, one at each of -20, -15, -10, -5 and 0 dB (K6IRF:
  "about 5 pings and 5 pongs"), about 25 seconds.
- One ping per level is noisy, so each station's results add up across runs
  until SARA FM is closed, and the choice uses all of them. Run it a few
  times.
- The results box in the Ping window scrolls, so every drive level shows.

## v0.9.212 — VARA Tune: the drive level the far station hears best

K6IRF: "put a similar Auto Tune like in SARA FM, where the station sends
about 10 pings and the other station sends a report". VARA FM's pong is that
report: the far station's S/N of each ping.

- **VARA Tune** (a button in the Ping window, needs PAREDN's VerityRF):
  - Pings at drive levels -30, -26, -22, -18, -14 and -10 dB, 2 each, then
    takes a closer look 2 dB either side of the best.
  - That is about 18 pings, a minute and a half.
  - VerityRF's DRIVELEVEL changes the drive level while it runs, so it is all
    one connection, with no restarts.
  - The best level (highest average far-end S/N, ties to the quieter) is set
    in Settings > Devices > Modem and saved. Each level's average is listed in
    the log and the window.
  - Works with the Winlink VARA FM session open too, through its connection.
- **build_exe.bat** warns when the VerityRF going into the build is not
  PAREDN's.
- **VARA Ping** says so in the log when it had to fall back to the short link
  test because VerityRF has no ping.

## v0.9.211 — VARA Ping averages per drive level; Check VerityRF shows its result

K6IRF tuned VerityRF's drive level with VARA Ping (-8 to -30 dB). One ping's
S/N swung by up to 5 dB with the path alone, more than the effect being
measured, and the log did not show which ping was at which drive level.
- Each VARA Ping result names the drive level VerityRF actually used, read
  back from its status port, e.g. "[VerityRF drive level -24 dB]".
- The pings are averaged per drive level, and the best so far (highest
  average S/N at the far end) is marked, e.g. "drive -18 dB: they hear you
  S/N +11.0 dB, VU -31 dB (average of 2 pings) <- best so far". Ping several
  times at each setting and compare the averages.
- **Check VerityRF** shows its result in a box in front of the Devices
  window, as well as in the log behind it.

## v0.9.210 — VARA Ping: VARA FM's real ping, with VerityRF's PAREDN build

VerityRF 0.1.28 has no VARA FM ping. K6IRF's recording of VARA FM pinging
4I1JKA showed the ping and pong frames. The pong carries the pinged
station's S/N (tenths of a dB) and VU (+60). PAREDN's build of VerityRF
(0.1.28-paredn.1, see its PAREDN-CHANGES.md) adds:
- A `PING MYCALL TARGET` host command. Its ping is byte for byte VARA FM's
  own, and it answers `PINGACK TARGET <their S/N> <their VU> <our S/N>
  <our VU>` or `PINGFAIL TARGET TIMEOUT|BUSY`.
- Answers to VARA FM pings while it listens.

VARA Ping now sends PING first:
- **PAREDN VerityRF:** one ping, one pong, and no link, so nothing shows in
  the gateway's BPQ32. Both sides of the Ping window fill in, as in VARA FM's
  own: S/N and VU each way.
- **Unchanged VerityRF:** it answers WRONG, and VARA Ping falls back to the
  short link test as before.

## v0.9.209 — VARA Ping's S/N on VARA FM's scale

K6IRF recorded a VARA FM ping to 4I1JKA. Decoded with VerityRF's own
receiver, the gateway's pong measured 10.7 dB where VARA FM showed +10.8.
In a link, VerityRF reports S/N 3.5 dB below what it measures
(arq/adapt.rs SNR_OFFSET_DB = -3.5), which is why VARA Ping showed +7. VARA
Ping now adds the 3.5 dB back, so its figure compares with VARA FM's own
Ping window.

The recording also showed VARA FM's ping and pong frames. The pong carries
the gateway's S/N of us (tenths of a dB) and its VU (+60): 15.9 dB and
-33 dB, exactly VARA FM's "hears you" figures. Using that needs a VerityRF
that sends VARA FM pings, which comes separately.

## v0.9.208 — VerityRF's drive level; the right station in the session line

K6IRF compared pings to 4I1JKA:
- SARA's ping: +22 dB / +26 dB.
- VARA FM's own ping: +10.8 dB / +15.9 dB.
- VARA Ping through VerityRF: +7 dB, level 1 (566 bps).
VARA FM on that interface transmits at drive level -18 dB. SARA FM gave
VerityRF no drive level, so it used its own default of -5 dB, 13 dB hotter,
which is enough to over-deviate and be heard badly at the gateway.

- **VARA drive level** in Settings > Devices > Modem: -30 to 0 dB, on VARA
  FM's scale, starting at -18 dB. It is handed to VerityRF
  (VERITYRF_MODEM_FM_DRIVE) when SARA FM's sound card and PTT are used.
  Changing it restarts VerityRF.
- The session line named our own call ("session with DW1IRF") when we
  called. VerityRF's activity log writes the caller's call. It now names
  the station, from VerityRF's status port.
- The other station's S/N of us is not available through VerityRF.
  VARA FM's ping frame carries it, but VerityRF neither sends nor answers
  ping frames, and a connection passes no far-end S/N to the program.

## v0.9.207 — VARA Ping: the S/N is back

K6IRF: 0.9.206's shorter VARA Ping showed no S/N. On the calling side
VerityRF gives no S/N with the station's answer: it reports one for the
first frame the station sends after our GO (session.rs on_connect_reply,
then rx_stats). 0.9.206 read the answering side's code by mistake. VARA
Ping now waits for that one S/N (up to 6 s), then disconnects at once.
That is still no longer than needed, and the S/N box fills in.

## v0.9.206 — VARA Ping: shorter on the air, the S/N in the Ping window

- **Shorter.** VARA Ping now disconnects as soon as the link is up. 0.9.203–205
  held the link 3 s first. VerityRF's source (0.1.28, fm_engine.rs) reports
  the S/N of the station's answer just before "CONNECTED", so nothing is lost.
  If the S/N hasn't come yet, VARA Ping waits up to 1 s for it.
- **The result is in the Ping window**, not only the log. "You hear …" shows
  the S/N, and the status line reads e.g. "VARA FM wide: 4I1JKA-10 answered
  in 3.1 s, level 1 (566 bps)", with a hint when the S/N is low.
  - The "… hears you" side reads "(VARA does not report this)": VARA gives the
    program only the S/N it measured itself.
- From VerityRF's source: VARA FM's frame format has a ping kind, but
  VerityRF neither sends one nor answers one (session.rs ignores any request
  that isn't a connect), and it has no PING host command. So a short
  connection is as close to a ping as VerityRF can do. VerityRF's own
  "Connection test" works the same way (linktest.rs).

## v0.9.205 — VARA Ping with the Winlink VARA FM session open

K6IRF: VARA Ping was refused ("a Winlink VARA session is using VerityRF")
because Winlink Express's VARA FM session window keeps its connection to the
modem open. In Auto that connection passes through SARA FM, so VARA Ping
now borrows it while the session is idle.
- The ping's CONNECT, VerityRF's answers (S/N, level, CONNECTED,
  DISCONNECTED) and the DISCONNECT go between SARA FM and VerityRF only.
- Winlink Express sees none of it. What it sends during the ping waits and
  goes on afterwards.
- Not while the session is connected over the air.

## v0.9.204 — Auto: the VARA port opens before anything else loads

K6IRF, installed 0.9.203: the first Winlink Express VARA FM session failed
because SARA FM opened late, and the second try worked. A cold start (the
first run after installing or after a reboot, with antivirus checking every
file) took longer than Winlink Express waits for the VARA port.

- In Auto, SARA FM now opens the VARA port at the very start of the program,
  before the modem, numpy and the window load. The session's connection
  waits there with its first commands, for up to 60 s.
- When the window is up it takes the port over. A session already waiting
  goes straight to VerityRF, without starting SARA's modem first.
- A station not on Auto closes that early port again at once.

## v0.9.203 — the installed SARA FM's first start no longer stalls

K6IRF, first install of 0.9.202: the console window came up blank and
minimized, but SARA FM's window never appeared. At its first start, an
installed SARA FM looks for the settings of the SARA FM used before. That
search began with all of C:\ and used up its whole budget there, so the
window waited and Downloads was never reached. Now Downloads, Desktop and
Documents are searched first, each with a budget of its own. C:\ is only
searched two levels deep (C:\SARA-FM, C:\BPQ32\SARA-FM), and the whole
search stops after 8 seconds. The console says what it is doing meanwhile.
- **Modem: Auto narrow in the installed copy.** K6IRF's settings came over
  saying SARA, the only choice before 0.9.199, so Auto never came up. An
  installed SARA FM (the volunteers' copy) now switches a saved SARA to Auto
  narrow once, and says so in the log. A station that picks SARA again keeps
  it. Gateways run from the zip and keep their setting, so VARA FM's port
  8300 stays theirs.
- **VARA Ping** (a button in the Ping window). VerityRF has no ping command
  that SARA FM knows of, so this is a link test, done the way Winlink
  Express would do it: MYCALL, CONNECT to the station, read the S/N and
  speed level VerityRF reports, then DISCONNECT.
  - Result, e.g.: "4I1JKA-10 answered on VARA FM in 6.2 s, narrow, S/N +16 dB,
    level 3 (2400 bps)".
  - It uses the same radio and sound card. SARA FM's own modem steps aside
    for the ping and comes back after, as for a Winlink VARA session.
  - Not while a Packet session holds the KISS port, or a program is using
    VerityRF.
- New vara_ping.py.

## v0.9.202 — Flex-style gauges, Auto narrow by default, a one-file installer

K6IRF's list, 2026-12-12:

- **Auto, VARA FM narrow is a fresh install's modem.** It is first in the
  list. A saved setting is kept.
- **The console window that opens with SARA-FM.exe is minimized at once**
  (to the taskbar, without taking the focus). One started from a Command
  Prompt belongs to that window and is left alone.
- **SPEED for VARA:** the needle at the end stop was 0.9.199's
  level-rate needle on a 3k scale. Since 0.9.200 the scale grows (3k, 6k,
  12.5k, 25k), and since 0.9.201 the needle is delivered speed.
- **New gauges in the style of FlexRadio's SmartSDR meters.** Dark panels,
  a light scale, a segmented bar in Flex blue (or the colour of its zone:
  S/N red/amber/green, RX level red past the clip point), a yellow peak
  marker for the last frame, and the readout underneath. They are half the
  height of the needle meters. The classic needles are under View > Gauges:
  classic needles, and the choice is saved. The TX/RX/DCD/TCP lamps sit
  two by two.
- **The gauge title (SARA Setup) is in the title bar**, next to the version
  ("SARA FM (sara-fm-0.9.202) — K6IRF Claremont"), instead of a line above
  the gauges.
- **"TX anyway" is no longer shown under the lamps.** The web page still
  has it.
- **One-file installer for volunteers: SARA-FM-Setup-<version>.exe.**
  - build_exe.bat makes it when Inno Setup 6 (free) is on the build PC.
  - It installs for the user only, so no administrator rights are needed.
    It goes to %LOCALAPPDATA%\Programs\SARA FM and adds Start menu and
    desktop shortcuts, plus "Start with Windows" if asked.
  - A new version installs over the old one: a running SARA FM is closed,
    and settings and logs are kept.
  - The installed SARA FM brings the settings over at its first start, from
    the newest unzipped SARA FM in Downloads, Desktop or Documents.
  - VerityRF's engine goes in too (from a "verityrf" folder next to
    build_exe.bat, or the VerityRF install), with its GPL source address,
    so VARA FM works out of the box.
- New test_install.py; installer\SARA-FM.iss.

## v0.9.201 — SPEED in VARA mode is delivered speed, like SARA's

The live SPEED needle in VARA mode showed VerityRF's speed-level rate, e.g.
"(1) 566 bps": the rate while sending, not counting acknowledgements and
turnarounds. SARA's SPEED is delivered throughput, so the two modems couldn't
be compared on the same gauge. The needle now shows what got through,
measured the same way as SARA's (each direction over 30 s, the faster
shown). It is worked out from VerityRF's byte counts: sent = tx_bytes minus
what still waits in its buffer, and received = rx_bytes. Both start again
with each link. VARA's level and rate stay in the caption, e.g.
"1,240 bps delivered · VARA lvl 3 (2400)". Checked against K6IRF's capture.

## v0.9.200 — Auto: the VARA port is open the moment SARA FM starts

K6IRF, 2026-12-12: a Winlink Express VARA FM session launches SARA FM and
tries the VARA port at once. In 0.9.199 that port opened only after SARA's
own modem had started, so Winlink Express reported "cannot open connection
to VARA FM TNC command port". Now, in Auto, the VARA port opens first, and
SARA's modem starts 1.5 s later, but only if no VARA program has come in.
A VARA session that launched SARA FM goes straight to VerityRF, and a
Packet session gets SARA as before.
- **SPEED for VARA.** VARA FM runs to ~25 kbps, so the needle sat at SPEED's
  3k end stop (K6IRF). The scale now grows to fit (3k, 6k, 12.5k, 25k) and
  doesn't shrink while VerityRF runs. It goes back to SARA's 3k when VerityRF
  stops.

## v0.9.199 — Auto: the modem follows the Winlink session; no orphaned VerityRF

K6IRF, 2026-12-12: Winlink Express's Packet and VARA FM sessions both
auto-launch the same SARA FM. The Modem was set to SARA, yet the VARA
session worked. It was talking to a VerityRF left running by an earlier SARA
FM that had been ended from Task Manager. That VerityRF was on the sound card
and PTT with nothing watching it, while the SARA FM on screen showed nothing.

- **Auto modes** ("Auto: SARA, or VARA FM wide/narrow for a VARA session").
  - SARA runs as usual on the KISS port, and SARA FM also listens on the
    VARA port.
  - When a VARA program connects (Winlink Express VARA FM session, Pat,
    BPQ32), SARA FM's modem stops and VerityRF starts on an inner port
    (VARA port + 10). The connections are passed through unchanged, and
    the program's first commands wait in the connection, so nothing is
    lost.
  - When the program leaves, SARA comes back after 3 s, or VerityRF stays
    if the program reconnects within that time.
  - A VARA program arriving while something is on the KISS port is turned
    away and logged: one modem per radio.
  - If VerityRF stops by itself during a session, SARA FM goes back to
    SARA.
  - If the VARA port is taken, SARA FM says so once, keeps running SARA,
    and takes the port as soon as it is free.
- **VerityRF ends with SARA FM** on Windows (a job object), however SARA FM
  ends.
- **At start, SARA FM stops any VerityRF an earlier SARA FM left behind.** It
  recognises those by the options SARA FM gives VerityRF, with the SARA FM
  that started it gone. It then releases the PTT line in case that VerityRF
  left it latched.
  - Left alone: BPQ32's VerityRF, the VerityRF app's, and a second running
    SARA FM's.
- New vara_door.py; test_vara_door.py (K6IRF's orphan, VARA sessions through
  the door).

## v0.9.198 — VerityRF's live readings on SARA FM's gauges and lamps

K6IRF's capture from VerityRF's status port showed what it sends: GET /events
on 127.0.0.1:8320 is a stream of "status" events about four times a
second. Each status event carries S/N, speed level and bps, the linked
station, PTT, whether it hears VARA, and input level. (/api answers "not
found".)

- In VARA mode SARA FM follows that stream. It decodes only the status
  events and skips the spectrum, which is ~100 kB/s.
  - **TX/RX lamps:** TX lights while VerityRF keys the radio. RX lights
    while it hears VARA.
  - **RX LEVEL:** shows VerityRF's input level.
  - **SPEED and S/N:** follow the link while one is up, e.g. "566 bps
    VARA lvl 1 4I1JKA-10" and "S/N +18 dB". Between links, the last
    session's figures stay held.
  - **Web page:** its lamps follow too.
- If the status port can't be reached, or asks for a token (its own
  settings with status_bind beyond this PC), that is logged once. The
  gauges then fall back to each session's summary when it ends.
- VerityRF restarting: the stream reconnects.
- test_vara_mode.py uses K6IRF's real stream (testdata/verityrf_events_k6irf.txt).

## v0.9.197 — VerityRF in SARA FM's log and gauges; gateway setup

DU3FS, 2026-12-11: VARA mode worked, but SARA FM's log and gauges stayed
empty during VerityRF connections, and setting up VerityRF for BPQ32 on
the gateway took an afternoon of hand-editing its settings file.

- **VerityRF's activity is followed.** VerityRF 0.1.28 prints only its
  start-up lines to its window; connects and sessions go to its activity
  log file, which it names at start ("activity log <path>"). SARA FM now
  reads that file as it grows (new lines only, through rotation, and the
  last lines after VerityRF stops, before reporting the stop), so
  connects, S/N and session summaries reach SARA FM's log, status line
  and station report. A line seen in both the window and the file counts
  once.
- **Gauges.** While a VARA link is up, SPEED names the station; after
  each session, SPEED holds that session's speed and S/N its average S/N.
  Live readings wait on VerityRF's status port.
- **Logs next to SARA FM's.** With "Use SARA FM's sound card and PTT",
  VerityRF writes its logs to logs\verityrf, where a station report
  finds them.
- **Settings > Devices > Modem > "Set up VerityRF for a gateway...".**
  - Copies verityrf.exe to C:\VerityRF.
  - Finds the radio's sound card and RA-Board from what disappears and
    comes back when its USB plug is pulled and put back. That avoids
    guessing between "USB PnP" and "2- USB PnP", or 013a and 013c, and it
    refuses when it can't tell.
  - Writes %APPDATA%\verityrf\verityrf.toml in ASCII with DU3FS's working
    settings: ports on this PC only, KISS port off, rig control server
    off, PTT limited to 30 s. Any old file is kept as a .bak, and settings
    it drops are named.
  - Reads the file back through VerityRF (--print-config) and shows
    BPQ32's ADDR ... PATH line.
  - COM-port PTT is left to VerityRF's own settings, since its key for
    the port is not known.
- New verityrf_setup.py (logic) and verityrf_setup_window.py (window), with
  test_verityrf_setup.py using DU3FS's real devices and file.

## v0.9.196 — VerityRF's own rigctld server turned off

Field (DU3FS, `verityrf.exe --no-config --print-config`, VerityRF 0.1.28):

    [rig]
    serve = true
    serve_bind = "0.0.0.0:4532"

By default VerityRF serves Hamlib's rigctld protocol -- which can key the
transmitter -- on rigctld's own port 4532, on every network interface,
with no password. `--bind 127.0.0.1` covers only the VARA and KISS ports,
and there is no command-line option for this. A station keying by HAMLIB
(an IC-7100 through rigctld) would also find VerityRF on rigctld's port.

- SARA FM now starts VerityRF with VERITYRF_RIG_SERVE=false (VerityRF has
  an environment variable for every configuration key). SARA FM never uses
  that server.
- DTR is `dtr`: the same output shows `serial_line = "rts"`, lowercase;
  0.9.195 sent `DTR`.
- Check VerityRF also runs `--print-env-vars` and says so if this VerityRF
  doesn't know a setting SARA FM sets through its environment.
- It flags VerityRF's own settings serving rigctld, and VerityRF's PTT
  left at "host" (VerityRF keying nothing itself) against SARA FM's
  RA-Board. An empty sound card setting there is "not set", no longer
  reported as a different sound card.

Also in that output, for anyone tuning a VARA link: TX level is
`amp = 0.19` with `fm_drive = -5`; PTT lead `lead = 0.05` (50 ms -- a radio
slow to key loses the start of each burst); `fm_retries = 2`.

- vara_mode.py; test_vara_mode.py: 111 checks, the new ones from DU3FS's
  --print-config verbatim

## v0.9.195 — VARA mode uses SARA FM's sound card, PTT and a VARA port

Field (DW1IRF, first try of 0.9.194): "I don't see the TCP Port, I still see
KISS TCP Port -- is that where we change it, like 8300?" No: that is SARA
FM's own KISS port for BPQ32, and 8300 there would put SARA FM on VerityRF's
port. In 0.9.194 VerityRF's port lived in VerityRF's own settings.

Then DU3FS ran VerityRF 0.1.28's --help, --list-devices and --list-hid. Its
command line takes the port, the sound card and the PTT, so SARA FM can now
hand them over from its own settings -- every option from that --help, none
guessed at. Settings > Devices > Modem (and the phone page):

- **VARA port** (default 8300): where Winlink Express, Pat or BPQ32 connect;
  the data port is the next one. Not the KISS port.
- **Use SARA FM's sound card and PTT for VerityRF** (on by default): VerityRF
  is started with `--no-config` and SARA FM's settings. Untick it and
  VerityRF uses its own, as in 0.9.194.
- **Allow Winlink programs on other computers** (off by default): VerityRF's
  ports have no password, and by default listen on every interface -- anyone
  who could reach the PC could key the radio. SARA FM binds them to
  127.0.0.1 unless this is ticked.

What is passed: `--port`, `--bind`, `--kiss 0` (VerityRF's KISS off -- SARA
FM's own is stopped in VARA mode, and BPQ32 must not find VARA broadcasts on
its old port), `--status-bind 127.0.0.1`, `--new-client replace` (BPQ32
restarted is not refused), `--ptt-max 30`, and:

- **Sound card**: SARA FM's names matched against VerityRF's
  `--list-devices`. PortAudio cuts Windows names at 31 characters
  ("Microphone (USB PnP Sound Devic"); VerityRF has them whole. An exact
  match, else one name a prefix of the other -- which still tells
  "Microphone (USB PnP Sound Device)" from "Microphone (2- USB PnP Sound
  Device)", DU3FS's two.
- **RA-Board** by USB id (`--cm108 0d8c:013c`), which stays right when
  Windows renumbers the sound cards. DU3FS's two boards are 0d8c:013a and
  0d8c:013c, so each can be named. Two boards with the SAME id are refused
  on Windows with a reason (a guess keys the other radio); on a Pi the
  /dev/hidraw path tells them apart.
- **RTS / DTR** as `--ptt serial --serial PORT`; DTR through
  VERITYRF_PTT_SERIAL_LINE (VerityRF has an environment variable for every
  configuration key, and no command-line option for the line).
- **VOX**; **HAMLIB** as `--ptt rigctld --rigctld HOST:PORT`.
- **CI-V** and **Pi GPIO** are refused, saying what to use instead:
  VerityRF has neither.

Anything that can't be handed over stops Start with one message listing
what to change -- nothing half-configured goes on the air. Check VerityRF
now also shows the exact command line VARA mode would use, or what stops it.

- vara_mode.py, ptt.py (cm108_usb_ids), sara_pingpong.py, web_ui.py
- test_vara_mode.py: 104 checks (26 new), the new ones written from DU3FS's
  own --list-devices and --list-hid output

## v0.9.194 — VARA mode: VARA FM through the VerityRF engine

Field (DW1IRF -> 4I1JKA-10, 2026-12-11): VerityRF, an open-source modem
compatible with VARA FM, sent the same five test messages that take SARA FM
5:50 in 4:47. SARA FM's fixed cost per session is SMALLER (about 29 s
against 41 s); after that VARA moves data about three times faster (about
5,000 bps against 1,570 bps), because it sends large blocks between
turnarounds where AX.25 turns round every 7 frames. And with it a station
reaches every one of PAREDN's 28 VARA FM gateways at that speed without any
gateway changing.

Settings > Devices > Modem (and Modem on the phone page's Setup):

- **SARA** -- as before.
- **VARA FM wide (VerityRF)** / **VARA FM narrow (VerityRF)** -- Start runs
  VerityRF's engine (`verityrf --fm wide|narrow`) instead of SARA FM's own
  modem. Winlink Express, Pat or BPQ32 connect to VerityRF's VARA ports, as
  set in VerityRF.

One radio, one sound card, one modem: switching stops one completely before
starting the other, and waits for a Winlink session to end first. In VARA
mode SARA FM's own modem, Chat, Terminal and Ping are off (Chat holds
messages and sends them when the station is next heard, as it always has);
Test PTT refuses, since VerityRF has the radio.

What SARA FM does for VerityRF:
- **Finds it**: the location in Settings, else next to SARA FM, in a
  `verityrf` folder there, on the PATH, or where VerityRF installs.
- **Logs it**: everything it prints goes into SARA FM's log and so the
  station report, each session summarised ("session with DW1IRF: sent
  5572 B, received 88 B in 0:48 (943 bps, S/N 16.6 dB)"); a chatty engine
  is limited to 30 ordinary lines per 10 s, interpreted lines always shown.
- **Watches it**: if it quits by itself, the radio is released and it is
  started again after 5 s -- 3 times in 10 minutes, then left stopped and
  said so, never a loop.
- **Releases the radio after it** (ptt.release_line). On Windows VerityRF
  is terminated, never sent Ctrl-Break: it runs without a console, and a
  Ctrl-Break aimed at a process group not on the caller's console can reach
  every process on that console -- SARA FM itself when run from a Command
  Prompt, or the build's test run. Terminated, VerityRF cannot release its
  PTT; a CM108 latches the line.
  SARA FM sends the release, before anything can key the radio again --
  RTS/DTR with both lines low before the port opens, as in 0.9.193. With two
  RA-Boards and none chosen it does not guess (the other could be VARA FM's
  radio on a gateway).
- **Check VerityRF** (Settings > Devices, and the phone page): runs
  VerityRF's own `--help`, `--print-config`, `--list-devices` and
  `--list-hid` into the log, and flags clashes: VerityRF's KISS port on SARA
  FM's (BPQ32 would attach to the wrong modem), a different sound card, a
  different way of keying the radio.

What it deliberately does NOT do yet: write VerityRF's configuration.
VerityRF keeps its own (sound card, PTT, ports), set once in its own app.
Its configuration keys are not all published, and a guessed PTT or port key
is how a radio stays keyed or BPQ32 ends up on the wrong modem. A station
report with Check VerityRF in it shows every key; generating VerityRF's
configuration from SARA FM's settings follows from that.

VerityRF is not part of SARA FM: download "the modem without the app" from
verityrf.com (Windows, Linux x86_64 / arm64 / armv7) and put it in a folder
called `verityrf` next to SARA FM.

- vara_mode.py (new), ptt.py (release_line), sara_pingpong.py, web_ui.py,
  build_exe.bat (--hidden-import vara_mode, tomllib)
- test_vara_mode.py (new): 78 checks, the engine run as a REAL process -- a
  fake that prints DW1IRF's activity log and then stops politely, refuses
  to (terminated), or crashes. It runs through Python itself, the same on
  Windows and Linux (the first build of this release used a /bin/sh wrapper,
  which Windows cannot run, and the test run stopped the build).

## v0.9.193 — a PTT release that failed is never abandoned

Field, three stations in one week:

- DW1IRF (Windows, 0.9.188): the RA-Board dropped off USB and came back
  under a new name -- the sound card went from "7- USB Audio Device" to
  "3- USB Audio Device". For seven minutes every PTT release failed with
  "RA-Board/CM108 not present on USB" while the radio stayed keyed on
  144.400, a frequency shared with voice nets.
- DW3IRF (Pi, handheld) and DW1IRF again: "Whenever we change interface,
  the first time we ping or send test ptt, the PTT would stick, the TX is
  red and would stay red even if I Stopped the app."
- The Pis' libusb-backed CM108s, which take a 5-byte PTT report, not 8.

A CM108 LATCHES its PTT line inside the chip. Once a release report fails
to arrive, nothing clears it -- not stopping SARA FM, not closing it --
except another report that does arrive, or pulling the plug. So every path
that can lose a release has to keep trying until one gets through, and
there were five that gave up:

1. **The board renumbered.** The reopen insisted on the old USB path, which
   no longer existed, so the release could not succeed until a restart.
   New: ptt.follow_renumbered. A board is followed to its new path only
   when nothing else can explain the change -- exactly one known path
   vanished (ours) and exactly one new one appeared. A two-board gateway
   with both boards renumbered at once is NOT guessed at: the other board is
   VARA FM's radio, and releasing it could cut VARA off mid-transmission,
   keying it would be worse. Logged when it happens.
2. **CM108PTT.close()** wrote a fixed 8-byte release, which the libusb
   interfaces refuse, and the refusal skipped closing the handle too. It
   now sends the length the interface accepted, and always closes.
3. **Stop.** PTTController.close() threw the device away even when its
   release had just failed, and the app's PTT watchdog -- the only retry --
   only ever looked at the RUNNING modem's PTT, which no longer existed. A
   controller whose release failed is now kept (App._adopt_stuck_ptt) and
   the watchdog runs whether SARA FM is started or stopped. A serial port is
   still closed -- a Windows COM port is exclusive, and holding it would stop
   the restarted modem from opening it -- and a retry reopens it just long
   enough to release, with RTS and DTR set low BEFORE the port opens so the
   retry itself never keys the radio.
4. **Test PTT** with SARA FM stopped opened its own controller and dropped
   it even when its release failed: radio keyed, nothing retrying, nothing
   in the log. It is now handed over the same way. It also used the board
   list from the last Detect; after a swap it follows the board, or -- if
   the boards can't be told apart -- re-detects and asks rather than testing
   whichever board happens to be first.
5. **The TX lamp** went DARK when a release failed (the key-down clears it
   either way) and froze when SARA FM stopped. It is now lit whenever a
   release is owed, stopped or not. Red means the radio may be on the air.

When a stuck line belongs to the radio the restarted modem now holds, the
release goes through the modem (PTTController.force_release, under its own
lock, never while it is transmitting) instead of through a second handle to
the same board, which could cut off its next key-up.

What this does not explain is why the release fails in the first place on
the first ping after an interface swap -- the Pi case has no log yet. What
it does guarantee is that SARA FM keeps trying, says so every 15 s, and
lights the lamp until it gets through.

- ptt.py, sara_pingpong.py
- test_offline.py: +35 checks, each written from a field log above and each
  confirmed to fail on 0.9.192

## v0.9.192 — the Terminal, on the phone

Field (DW1IRF): "I had the chance to test our Terminal that is built-in on
our SARA FM. We need to add this also in the PI version."

A Pi gateway has no screen; it is worked from a phone. The SARA Terminal was
a Tk window, and term_window.py subclasses tk.Toplevel -- so importing it at
all needs tkinter, which a headless Raspberry Pi OS Lite install does not
have. The phone page could not have reached the terminal even to ask.

Everything that is not a widget moved to the new term_core.py: which station
to connect to, the terminal's own callsign, the settings file, and a
HeadlessTerminal that owns the ax25_term.Session and keeps its text in a
list. term_window.py now IMPORTS those rather than keeping its own copies --
two copies of a rule drift apart, as the webmail's photo-shrink ladder did
while both files carried a comment saying they were identical on purpose.

The phone page gains a Terminal tab beside Chat: the terminal's callsign,
the station to connect to with the previous ones offered, Connect,
Disconnect, the output, and a line to send. The refusals come back as text
for the phone to show -- a sysop on a hilltop with only a handset needs to
be told that the terminal wants its own SSID, not left guessing why nothing
happened.

Details that took the thought:

- Lines arrive in whatever chunks the frames bring, so a line split across
  two frames is held until its newline rather than shown as two.
- Polling does not consume. A gateway can have two phones and a laptop
  watching it, and "give me what is new" per connection would mean whichever
  polled last had stolen the lines from the others. The whole buffer goes
  every poll, capped at 400 lines; the buffer itself caps at 2000, so a
  terminal left connected overnight does not grow until the Pi notices.
- The session is ticked from the app's existing 100 ms poll. Without that it
  would connect and then sit there: T1 never fires, an unacknowledged frame
  is never resent, and a dead peer is never given up on. A failing tick is
  caught, because an exception there would stop the modem's own polling and
  not just the terminal's.
- The settings key is "my_call", which is what term_window.py has always
  written. The first draft here used "mycall" and would have silently
  ignored the terminal callsign every existing station has saved.

One correction while looking: Chat was reported missing from the phone too,
but it has a tab there and always has. The likely confusion is the webmail
on port 3000 against SARA FM's own page on 8090 -- two different programs,
and only the second has Chat and now the Terminal.

- term_core.py (new), term_window.py, web_ui.py, sara_pingpong.py
- test_offline.py: +32 checks, including that term_core imports with tkinter
  made unavailable -- the whole point of the split

## v0.9.191 — a failure that says what to do about it

Field (DU2UXH): "HAMLIB ba dapat kong i select as PTT?" -- should he pick
HAMLIB? He had, and the station refused to start:

    Could not start SARA FM
    PTT (HAMLIB): timed out

True, and useless. HAMLIB does not key a radio itself; it talks to rigctld,
a separate program from the Hamlib package that has to be installed and
running first. He had not installed it, so SARA FM waited two seconds for a
connection that was never going to come. Nothing in "timed out" says any of
that, and nothing says he had a better option already in the list.

The failure now reads:

    No rigctld at 127.0.0.1:4532 (connection refused). HAMLIB keys the radio
    through rigctld, a separate program from the Hamlib package, which has to
    be installed and running first. For an Icom you do not need it: choose
    PTT = CI-V instead, set the radio's CAT port as the serial port, pick the
    radio, and SARA FM keys it itself.

Refusing to start stays as it was. A station whose PTT cannot work should
say so loudly rather than come up and silently never key -- that is the
failure that cost this project a night, and the whole reason CI-V exists.

- ptt.py
- test_offline.py: +3 checks

## v0.9.190 — CI-V keying, with nothing else to install

v0.9.189 gave the CAT-only radios a way to key, through rigctld. It works,
but it asks every such operator to install Hamlib and keep a second program
running beside the modem. On a volunteer network that is a poor trade for
what is, on the wire, four bytes of payload.

So SARA FM now speaks CI-V itself. Pick CI-V as the PTT method, choose the
radio, and key:

    FE FE 88 E0 1C 00 01 FD    transmit
    FE FE 88 E0 1C 00 00 FD    receive

The radio is chosen from a list of Icom's default addresses -- IC-7100,
IC-7300, IC-9700, IC-705, IC-7610, IC-7851 -- so nobody has to look up hex.
A radio not listed, or one whose address has been changed in its menu, takes
a bare hex address instead. Anything unreadable is REFUSED rather than
guessed at: a wrong address on a CI-V bus keys somebody else's radio.

It reuses the serial port field already there, because the CI-V port is the
same CAT port the operator's other software uses -- a second port field
would be one more thing to get wrong. The speed must match the radio's own
CI-V menu setting; 19200 is the default here, which is what DU2UXH's UZ7HO
uses on his IC-7100.

One deliberate restraint: with CI-V selected, RTS and DTR are NOT driven.
The RTS/DTR methods set both low on open; CI-V leaves them where they are,
because on some interfaces one of those lines is wired to something and
moving it would be a side effect nobody asked for.

HAMLIB stays. It covers the radios that are not Icom, and anyone already
running rigctld for other software.

Tested against a fake serial port, checking the exact bytes written on key
and release, that the baud reaches the port, and that neither handshake line
is touched. NOT yet tested against a real radio -- DU2UXH will be the first.
If it does not key, the thing to check is the CI-V address and that the
speed matches the radio's menu.

Two checks written for v0.9.189 failed on this change and were right to:
both matched exact source text -- "PTT_PIGPIO, PTT_HAMLIB)" and the engine
signature's last line -- and inserting CI-V into the middle of those lists
broke the match while the code was entirely correct. They now parse the
tuples out of the source and test membership, so the next method added will
not break them. The same was done to the two CI-V checks written beside
them, before they could go stale the same way.

- ptt.py, sara_pingpong.py, web_ui.py
- test_offline.py: +25 checks, 4 made robust (1119 total)

## v0.9.189 — Test PTT was fighting the modem for the port

Field (DU2UXH, Windows, 0.9.185): "sinubukan ko lahat ung option under PTT"
-- every PTT option tried, none keyed, while the same radio keyed fine under
UZ7HO, VARA HF and VARA FM. His log settled it:

    Testing PTT via RTS on COM8 for 2s...
    PTT test failed: RuntimeError: Cannot open COM8: could not open port
    'COM8': PermissionError(13, 'Access is denied.', None, 5)

Nothing was wrong with his radio, his cable or his settings. The engine
opens the PTT controller when it starts -- `start()` does it FIRST and
refuses to start if it fails -- and holds it until it stops. A COM port on
Windows is exclusive. Test PTT opened its own second controller, described
in its docstring as "independent of Start/engine", so it asked Windows for a
port SARA FM itself already held, and was refused.

His log shows the trap closing twice. He set COM8, the engine took it, the
test was refused. He changed to COM9; the log shows "Restart from Settings >
Devices", the engine took COM9, and the test was refused again. Each time he
corrected the port, the modem grabbed it first. From the operator's side
that is indistinguishable from PTT being broken outright, which is why he
worked through every method in the list.

On Linux a second open of the same tty usually succeeds, nothing setting
TIOCEXCL, which is why a year of Raspberry Pi work never showed it. It needed
Windows and a serial method together.

Test PTT now uses the running modem's own controller when the engine is up
and the selected method matches, and only opens one of its own when nothing
is running. A live Winlink session is left alone rather than keyed over. A
mismatched method still opens a fresh controller -- keying the engine's
CM108 because the operator had selected RTS would test nothing and could
leave the radio keyed.

Worth noting for anyone on 0.9.185 or earlier: the modem's own keying was
never affected. An ordinary Ping transmits correctly. Only the test button
failed.

### also in v0.9.189 — CAT keying, for the radios with no line to key

HAMLIB is now offered as a PTT method. ptt.py has spoken rigctld since it was
written -- open a TCP connection, send "T 1" to key and "T 0" to release --
but it was never in the method list, so the capability sat in the file
unreachable. This release is only about making it reachable; the keying code
itself is untouched.

It appears in the PTT list on the desktop window and the phone page, with a
host and port beside the serial port and GPIO fields (127.0.0.1 and 4532 by
default). Test PTT names what it is keying, so a wrong port shows up before
going on the air.

Why it is worth having: some radios key only by CAT command. The IC-9700 and
IC-705 are commonly set up that way, and operators who have the radio but not
a CM108 interface have had nothing to select. Where the hardware is available
a CM108 interface keying the PTT line remains the better answer and is what
the rest of the PAREDN fleet uses -- it needs no rigctld running, which on
Windows means installing Hamlib, one more moving part on a station.

NOT a diagnosis of any particular radio. This began with DU2UXH reporting the
serial port not keying an IC-7100, and an early reading of Icom's "Tips for
the USB Port Settings" -- which scopes its RTS/DTR section to the IC-7300 and
IC-7851 -- suggested the 7100 could not key that way at all. Max then
reported that the same setup keys fine under UZ7HO, VARA HF and VARA FM, so
that conclusion was wrong or at least incomplete, and his problem is still
open. A likelier cause is that only one program may hold a COM port at a
time. Nothing here should be read as a statement about what an IC-7100 can
do.

Six places had to change, and missing any one would have left a setting that
looks present and does nothing:

- the import and the two method lists, desktop and phone
- the host and port fields, and the kwargs built from them
- saving and loading them
- the accepted-on-load list -- without the method there, a station would come
  back from a restart silently switched to VOX, not keying, with nothing to
  say why
- `_engine_sig`, so a changed host reopens PTT instead of sitting in the
  settings until someone restarts by hand

Tested against a fake rigctld on a loopback socket, checking the bytes on the
wire: "T 1" on key, "T 0" on release. And rigctld not running raises rather
than failing quietly -- a station whose PTT silently does nothing is worse
than one that will not start.

- ptt.py unchanged, sara_pingpong.py, web_ui.py
- test_offline.py: +15 checks

## v0.9.188 — which version is that station running?

"Can we add a way to know the version when we Ping on another stations
Gateway or User?"

Yes, and one constraint shaped the whole design. `is_pingpong()` refuses a
ping whose flag byte carries a bit it does not recognise -- it does not
ignore the bit, it stops seeing the frame as a ping at all. Every gateway
runs in bridge mode, where that check applies. So a new "tell me your
version" flag on an ORDINARY ping would make every gateway older than this
release stop answering: 28 working stations that look dead.

Making the PONG longer instead is worse. The parser validates by exact
length, so an older station rejects a longer reply outright and the ping
appears unanswered.

So the version is asked for by its own button, never by an ordinary ping.
Against a station on 0.9.188 or newer you get the version. Against an older
gateway you get silence -- and because an ordinary Ping to the same station
still works, silence is a reliable answer rather than a mystery. The log
says so before the probe goes out.

Ordinary pings and ordinary PONGs are byte-for-byte what they were. The
tests check that explicitly, by re-creating the OLD parser's rules and
confirming it still accepts both.

On the wire: `PING_FLAG_VERSION = 0x04`, and a PONG that was asked carries
four more bytes -- major, minor, and the patch as two bytes. Two bytes for
the patch because this number moves several times a day and one byte would
have overflowed within weeks. The version goes last, so the lengths stay
unambiguous: base+6 with no carrier figure, base+7 with one.

A station that answers the probe WITHOUT a version is reported as older than
0.9.188 too -- that happens outside bridge mode, where an unknown flag bit
is tolerated and the ping is answered normally.

The answer is remembered in memory only, never written to the settings file:
a version is a fact about what is running right now, and a stored number
would go stale the moment that station updates.

Two existing checks had to change, and the reason is worth recording. Both
asserted that "an unknown flag bit is not a ping", and both used 0x04 to
mean "unknown" -- which is PING_FLAG_VERSION from this release on. They were
suddenly asserting the opposite of what they meant, and they failed, which
is the good outcome. They now DERIVE the lowest unknown bit from
_PING_FLAGS, so the next flag added cannot quietly invert them the way this
one did, and a companion check confirms every flag we do know is accepted.

- protocol.py, sara_pingpong.py, web_ui.py (a Version button on the phone page)
- test_offline.py: +33 checks, 2 fixtures derived rather than written
  (1068 total)

## v0.9.187 — a station writes down what it settled on

A gateway's audio is only ever as good as the last time somebody AT that
gateway ran Auto-Tune. A user tuning TO it tunes their own station and
leaves the gateway untouched, which is the right way round: the gateway is
the fixed reference. But nothing recorded what the reference was set to.

So when a gateway's own levels drift -- a connector going high-resistance, a
nudged trimmer, a radio swapped out -- every station that tunes against it
dutifully matches a reference that is wrong, the whole network stays
self-consistent while being off, and no log anywhere says so. The 28-gateway
fleet has no way to notice.

The numbers needed to notice already pass through the end of every tune.
They were simply thrown away. Now they are written to `paredn_baseline.txt`
next to the settings: when, callsign, version, whether this station is a
gateway, the peer, the status, the RX level settled at and the gain it took,
whether that is inside the target window, the TX level, the data-carrier
figure measured at the peer, what the peer reported hearing, and whether our
own input was clipping.

No new transmissions. Nothing is changed. `baseline.py` holds no setter at
all -- a station that quietly re-tuned itself and did not say so would be far
harder to trust than one that did not change, and on a mountaintop site an
automatic change that goes wrong is a station off the air.

A second tune against the same station is compared with the first, and a
notable change is said out loud in the log rather than left in a file for
somebody to find:

- RX gain up or down 6 dB or more -- "the same path needs more gain than it
  did: check the audio lead and both plugs". This is the loose speaker jack
  from DW3IRF, caught by a number instead of by noticing that nobody has
  connected in a while.
- TX level moved 10 points or more.
- Data carriers 4 dB worse -- "this path will run slower", with the reminder
  that the figure is measured at the far end, so their receive side counts
  as much as our transmit side.
- The peer hearing us 6 dB worse -- and pointedly NOT a suggestion to touch
  a level, because no knob changes S/N; that is antenna, feeder, or
  interference.

Smaller changes say nothing at all. A file that comments on every 1 dB
wobble teaches people to stop reading it.

The comparison is against the same peer only, and only against a tune that
succeeded. The gain a path needs IS the path: +12 dB to one station and +34
to another is two different distances, not drift.

Details worth keeping:

- The file is capped at 60 records, oldest dropped, so a station that tunes
  daily does not grow a file for ever.
- An unknown key in the file is preserved rather than dropped, so an older
  version rewriting a newer file cannot destroy history.
- Recording is wrapped: a read-only file logs a note and the tune finishes.
  A station that would not finish tuning because bookkeeping failed would be
  a bad bargain.
- `--hidden-import baseline` added to build_exe.bat. The module is imported
  lazily inside the method, so PyInstaller cannot find it by following
  imports, and the Windows build would otherwise ship without it and fail
  only at run time on a gateway. `fec_cc` is in that list for the same
  reason; a test now checks the line is there.

Three mistakes of my own, caught before this shipped and worth recording
because each would have failed only when a tune finished: `datetime` used
but never imported in sara_pingpong.py, `_settings_path()` called with an
argument when it takes none, and `callsign_var` for what the file calls
`call_var`.

Nothing collects these files yet. That is the next piece, and the plain
`key=value` shape is deliberately the same as the Windows watchdog's health
file so that one collector can read both.

- baseline.py (new), sara_pingpong.py, build_exe.bat
- test_offline.py: +33 checks (1035 total)

## v0.9.186 — the Mail button landed on a login screen

Field (DW3IRF, from a phone): "when I use the MAIL link from the SARA FM it
goes to the login and not directly to the webmail that is already logged in."

Two causes, both in the one line that builds the link.

It pointed at `/`, which is the webmail's chooser page -- Welfare form or
Operator console -- not the console. So even when nothing was wrong, the
operator had to pick "Operator" before reaching any mail.

And the link had no window name. The webmail keeps who you are in
`sessionStorage`, which the standard scopes to ONE tab, so a tap that landed
in a fresh browsing context was a stranger to the webmail signed in in
another tab, however recently. A NAMED target is reused by the browser
instead: after the first sign-in, Mail returns to that same live tab, still
signed in, and the radio page stays open behind it -- which an operator
mid-session wants anyway.

`rel="noopener"` must not be added to that link. It forces a new browsing
context every time, which is exactly the behaviour being fixed here. The test
asserts its absence for that reason.

What was deliberately NOT done: reuse BPQ32's own session so no sign-in is
needed at all. Five builds of the webmail tried that -- its cookie, then its
session key, then watching BPQ honour that key -- and the last two passed in
testing and then failed on the real node, because BPQ rotates its key every
few seconds. The webmail side of this is handled in its own 1.31.3, which
moves the operator's credentials to `localStorage` so every tab on the device
shares one sign-in.

- web_ui.py: the Mail link's href gains `/operator`; the anchor gains
  `target="paredn-webmail"`.
- test_offline.py: +2 checks (1002 total).

## v0.9.185 — the Pi manual catches up with the Pi

Documentation only. No code changed, so a station running 0.9.184 has nothing
to gain by updating; the version is bumped only so the two source packages
can be told apart.

`docs/RASPBERRY_PI.md` had fallen a long way behind the scripts it describes.

It opened with **"Status (0.9.101): runs on a Pi 4; not yet used on the
air"** — written when that was true, and still there after DW3IRF had spent
days passing real Winlink traffic. A volunteer reading it would reasonably
conclude the Pi route was a laboratory experiment.

Worse, `pi/paredn-setup.sh` was not mentioned anywhere — not in this file, not
in `README.md`, not in `QUICKSTART_GATEWAY.txt`. The manual instead walked a
new station through installing LinBPQ by hand and then said:

> Edit `~/linbpq/bpq32.cfg` and fill in every `CHANGEME`: passwords, alias,
> locator.

That is precisely the hand-editing the wizard exists to abolish. The answers
belong in `/etc/paredn/station.conf` and every config is generated from them;
`install_linbpq.sh` has been printing "Do NOT edit it by hand" for some
versions now, while the manual next to it said the opposite. Hand-editing a
generated file loses the edit at the next regeneration, and hand-typing
passwords into a config is where passwords go wrong.

So the guide now leads with `paredn` → **Install everything**, documents what
the wizard asks and every file it writes, and keeps `install_pi.sh` as the
modem-only route for someone who already has a node or is using Pat.

Also added, all of it from the field rather than invented:

- the one-uplink rule from 0.9.184 itself, which is an install-time decision
  and so belongs in the install guide: a client station has **one** forwarding
  partner, its home BBS, and the mail page's dropdown does not come from that
  answer
- **transmit fine, receive dead** as its own troubleshooting row, with "check
  the cable and the jacks before the mixer". DW3IRF lost receive entirely to a
  loose plug on the radio's speaker output while every mixer reading looked
  healthy — the software path had been fine throughout
- the card number is whatever `arecord -l` says and is often not 1; a wrong
  `amixer -c N` answers `invalid card` and nothing else, which reads like a
  dead interface. The examples use card 3, as on DW3IRF
- a note that a large digital RX gain means the interface's own `Mic` is too
  low, and raising it and re-tuning is the better place to make up the level
- "is the modem even running?" before any audio diagnosis, since a service
  sitting `inactive (dead)` makes every symptom look like hardware
- what the self-test actually checks, which is the quickest route out of most
  new-install trouble
- BBS versus Gateway on the mail page: a packet address sent through a gateway
  goes out and comes back as an error
- the transfer bar measures the compressed size, which is what goes on the air

One correction to a claim this project has repeated to the operator: the two
Pi shell tests reported as failing (`test-versionline.sh`,
`test-handover-installs.sh`) were never broken. They were being run as root,
and `paredn-menu.sh` rightly refuses to run as root, so the menu printed its
refusal instead of a version line and every assertion compared against an
empty string. Run as an ordinary user the Pi suite is **171 passed, 0
failed**. There was nothing to check on real hardware.

## v0.9.184 — a client station is not a BBS

Field (DW1IRF-5, 2026-12-02): "I also noticed in the Outbox 4 duplicate mails
for other stations... Like the PI station is running like a BBS and not a
standalone client station."

He was right, and the webmail's `/outbox` proved it in one line:

    DV1UK  msg 74 bbs 2      DX1FLR  msg 74 bbs 3
    DX1CW  msg 74 bbs 5      DX1PAR  msg 74 bbs 4

One message — a bulletin — queued to four partners at once. His
`linmail.cfg` showed why: every partner carried

    ATCalls = "PHL"
    HRoutes = "PHL.ASIA"

Four entries each saying *I will carry anything bound for the Philippines*.
The bulletin was addressed to `ALL@PHL`, so all four claimed it, and it would
have gone on the air four times.

That is correct behaviour for a BBS, which is choosing between neighbours it
can relay through. It is wrong for a client, which has exactly one uplink —
its home BBS — and relies on that station to route onward. That is what the
hierarchical address is for.

`gen_linmail_partners` now writes the area routing on the **home BBS alone**.
Every other partner keeps `TOCalls`, so mail addressed to that station still
forwards straight there, and claims nothing else.

Both fields had to move, because they catch different mail: `ATCalls` is the
`@BBS` a bulletin is addressed to, `HRoutes`/`HRoutesP` the hierarchical
route of a personal address (`k9abc@dx1prd.ncr.luz.phl.asia`). Blanking one
and leaving the other moves the duplication rather than stopping it — the
first pass at this advice did exactly that.

A guard, because the opposite failure is worse and silent: if `HOME_BBS` is
blank, or names a station that is not in the partner list, the first partner
takes the routing. A station where nothing claims its area has nowhere to
queue packet mail for other stations, and nothing reports it — the message is
written, accepted, and simply never leaves.

Setup now offers the home BBS as the default answer to "Forwarding partners",
rather than inviting a list. Pressing Enter gives a correct client station.
This costs nothing in reach: since webmail v1.25.1 the mail page's dropdowns
come from `paredn-stations.json`, so every PAREDN station is listed and
callable whether or not it has a forwarding entry.

Existing stations are untouched — `apply_configs` never overwrites an
existing `linmail.cfg`, because LinBPQ owns that file and rewrites it as it
runs. A station already showing this needs the three fields cleared by hand
in Mail Mgmt > Forwarding, or those partners removed.

Also in this release, from the DU3FS-10 session of 2026-11-30:

* The self-test read the wrong entry's connect script when checking RMS
  forwarding, and its bad-callsign guard did not split on the `|` separators
  BPQ saves scripts with. Two false FAILs on a correctly configured station.
* `_buffer_hint` judged the receive buffer by what the device **granted**
  rather than what was **asked** for, so the CM108 on a Pi — which refuses
  the large buffer and grants 2048 frames — was advised to fix a problem it
  did not have.
* The "Windows or the sound driver" advice no longer appears on a Pi.

## v0.9.183 — promote and demote on the same standard

Field (DV1UK -> DW1IRF, 2026-12-01), the first run on v0.9.182: "This version
made a big difference in the Receive test runs."

    receive  1954  1878  1702  1307  1333   mean 1635 bps
    send     1487  1984  1905  2006  1912   mean 1859 bps

Receive was 958 bps on 2026-11-28 and 983 the night before this. 1635 is
+71%, the first message at 1954 is the fastest receive the project has
recorded, and the send/receive gap is down from over 40% to 12%. The clean
probe fires exactly as intended: "trying faster: QPSK spotless (FEC 0%,
0 lost) at S/N 18 dB".

But the ladder then flapped, four round trips in one run:

    QPSK Wide -> 16QAM Wide C  (trying faster: QPSK Wide spotless at S/N 19 dB)
    16QAM Wide C -> QPSK Wide  (they report S/N 19 dB)
    QPSK Wide -> 16QAM Wide C  (trying faster: QPSK Wide spotless at S/N 19 dB)
    16QAM Wide C -> QPSK Wide  (they report S/N 20 dB -- on hold 90 s)

Promoted on a report that counts as spotless, then demoted on a report of the
same quality. v0.9.174's rule, which stops a predictive step down when the
mode is plainly delivering, demanded fec_max_pct <= 0 -- a stricter bar than
the one v0.9.182 promotes on. A system that promotes on one definition of
healthy and demotes on a tighter one oscillates by construction, and each
round trip costs a transmission.

The predictive step down now honours the same bar: FEC at or under
CLEAN_PROBE_FEC_PCT. Real trouble is untouched -- anything lost, or FEC at
DOWN_FEC_PCT or above, still steps down at once, and this run's legitimate
"they report FEC 62% used" demotion still fires. Two older tests that used a
small FEC figure to mean "not flawless" are updated to state the new bar
rather than assume the old one.

Also measured, on the operator's suspicion of interference during the last
two receive messages: both stations' channel-sharing readouts said no third
station held the channel, and DV1UK logged 1-3 rejections a minute
throughout the test. There is a real burst -- 337 rejections in three
minutes -- but it begins at 16:24, two minutes AFTER the last session ended,
so it is worth watching and was not what slowed those messages. The flapping
was.

Packaging only, no change to anything that goes on the air: build_exe.bat and
QUICKSTART_GATEWAY.txt are restored to CRLF, and .gitattributes now marks the
Windows helpers -text so they are stored byte for byte. Under the old
"text eol=crlf" rule a clone of the published repository showed build_exe.bat
and SARA-FM Selftest.bat as modified the moment it was made, with no way to
clear it, because uploads through the GitHub web interface write raw bytes and
bypass the filter the rule depends on. Shell scripts stay eol=lf; bash on the
Pi fails outright on CRLF.

## v0.9.182 — the clean probe was unreachable, and that is why receive was slow

Field (DV1UK -> DW1IRF, 2026-12-01): "The Receive test run is still elusive
for last few months... it is still doing slow QPSK on RX when in send it is
fast." That is one bug, and this is it.

Two numbers:

    UP_SNR_TO[QPSK Wide] = 21        DW1IRF reports "S/N 20 dB"

One decibel short of the normal step up. The send direction climbs easily
because DV1UK reports 23-30 dB; the receive direction sits at 20 and cannot
take the first step out of narrow QPSK.

v0.9.17 wrote the clean probe for exactly this case -- "a spotless run at
17 dB+ now tries Wide". It has never been able to fire. CLEAN_PROBE_FEC_PCT
was 4, and a Reed-Solomon block corrects up to 12 bytes, so ONE repaired byte
is 8.3% -- more than double the threshold. "Spotless" meant "the FEC did
literally nothing", three reports running, each the MAXIMUM over its window.

Measured over 346 frames at DW1IRF:

    0 bytes repaired   144 frames  (42%)    0.0% of capacity
    1 byte             131 frames  (38%)    8.3%
    2 bytes             50 frames  (14%)   16.7%
    3 or more           21 frames  ( 6%)   25%+

    threshold 4 (zero bytes):   frame 42%, 5-frame window 1.2%, 3 in a row 0.00%
    threshold 17 (<=2 bytes):   frame 94%, 5-frame window  73%, 3 in a row   39%

So the probe now fires about 39% of the time on this link and essentially
never before. 17% leaves 83% of the FEC's margin unused, which is a healthy
link by any reading and precisely what the probe exists to detect, and it
stays stricter than UP_FEC_MAX_PCT (25%, three bytes) -- correct, since the
probe fires at a LOWER S/N than the normal step up and should want cleaner
FEC, not dirtier. A probe that fails steps straight back and doubles its
wait, unchanged.

Two older tests asserted the previous behaviour and are updated with the
reasoning rather than deleted: FEC 8% is now a successful probe at 25 dB, and
a case at 30% keeps the "still too dirty to try" check honest.

Worth noting what this does NOT change. DW1IRF's receive really is about
11 dB noisier than DV1UK's -- raw input noise floor -67 dBFS against -78 --
and that is the RemoteRig path and the speaker-output tap. The probe cannot
make the link quieter. It can stop a link that is one decibel under an
arbitrary threshold from being pinned at the bottom rung for an entire
session, which is what has been happening.

## v0.9.181 — teardown must not poison the next connection

Field (DV1UK -> DW1IRF, 2026-12-01). Of five receive messages, the third ran
at 1764 bps and the fourth and fifth at 995 and 994. The operator asked
whether there was interference at those times. There was none -- v0.9.180's
new readout said so on its first outing, and a corrected cross-check agreed:
every one of the 52 carrier-sense holds was for DV1UK itself.

The messages ran at half speed because they ran in NARROW QPSK, start to
finish: 61 and 81 frames, no faster mode at all, where the message before
them had 29 frames of 16QAM Wide C. The chain is four lines of DV1UK's log:

    12:45:47  QPSK Wide -> 16QAM Wide C  (they report S/N 20 dB, FEC 0%, 0 lost)
    12:46:50  TX  [16QAM Wide C]  {DISCp}
    12:46:51  16QAM Wide C -> QPSK Wide  (they report S/N 20 dB)
    12:51:16  QPSK Wide -> QPSK  (new connection: starting fresh)

A straggling report arrived ONE SECOND after the disconnect had gone out and
stepped the rung down. Its reason reads "S/N 20 dB" rather than a loss or an
FEC figure, so it was the predictive carrier test, with enough FEC used to
slip past v0.9.174's flawless-report rule but not enough to count as heavy.

That down-step cleared `last_report_clean`, and `new_connection` resumes only
from a session that ended clean -- so the next connection could see nothing
worth resuming and started fresh at narrow QPSK, two rungs below a link that
had been running perfectly a second earlier. v0.9.17's note already states
the intent: "a session that ENDED spotless in a mode starts the next
connection in that mode, not one below." Teardown was quietly undoing it.

`SpeedController.session_closing(peer)` now freezes adaptation for a station
from the DISC until its next SABM, and sara_pingpong calls it on a DISC
either way. Reports are still recorded for the link statistics; they simply
no longer move the rung or disturb what the next connection inherits.
Adapting during teardown cannot help -- there is no data left to send -- so
nothing is lost by stopping, and the test that proves it includes a control
showing the unfixed path really does fall to narrow QPSK.

Also corrected here, in the author's analysis rather than the code: the two
stations log in UTC-8 and UTC+8, which is sixteen hours apart and therefore
EIGHT hours apart on the clock face. Several days of cross-referencing the
two logs had treated the displayed times as identical, and the resulting
"zero of N events coincide" readings were an artifact of comparing events
eight hours apart. Re-done with the offset applied, 331 of 339 decoded frames
line up with a logged transmission from the far station, and every channel
hold attributed to a phantom third station turns out to be the peer. The
interference narrative built on those readings was wrong. v0.9.180's readout,
which uses each station's own monotonic clock and never compares across
stations, had it right from the first run.

## v0.9.180 — who the channel waits were actually for

Field (DW1IRF + DV1UK, 2026-11-30), with MAXFRAME back at 7. Send recovered
to 1822 bps, right on the 1833 baseline. Receive ran at 953 against a
baseline of 1618, and the operator asked: "probably interference?"

Yes -- and proving it took cross-referencing two stations' logs by timestamp
by hand, for the fourth time in a week. The answer was stark:

    DW1IRF channel waits: 52, totalling 228 s
      within +-8 s of ANY DV1UK transmission: 0 of 52

Zero. Every hold-off was caused by a station that was not the one being
worked, arriving at -11 to -13 dBFS against a busy threshold of -24 -- as
strong as DV1UK's own -9. Nearly four minutes of a twelve-minute test, lost
before a bit could be sent. It also explains the rung distribution: 99 narrow
QPSK frames against 49 QPSK Wide and 44 16QAM Wide C, because blocked acks
become "2 lost" and step the ladder down.

Carrier sense was doing its job throughout. The report simply never said WHO
it was waiting for, and those two cases could not be more different: waiting
for the station being worked is ordinary half-duplex with nothing to fix,
while waiting for a third station is somebody else occupying the frequency
and costing the session time no modem setting recovers.

A station already knows both halves. It knows when carrier sense held it off,
and it knows when it last decoded a frame from its peer. channel_share.py
puts them together, and the report now carries:

    Channel sharing -- who the waits before transmitting were for:
      waiting for DV1UK: 0 times, 0 s -- ordinary half-duplex, nothing to fix
      waiting for SOMEBODY ELSE: 52 times, 229 s, arriving at -12 dBFS
        longest single hold 4 s. These did not coincide with DV1UK's
        transmissions, so another station was using the frequency.
        that is 32% of the time this station was running, lost before a
        single bit could be sent.
        it peaked at -12 dBFS, which is a strong local signal.

The classification is deliberately generous to the peer: any hold within 8
seconds of a decoded peer frame is put down to the peer, so the
"somebody else" figure is a floor rather than a guess, and holds under 0.3 s
are ordinary turnaround timing and not counted at all. Measurement only;
nothing here changes what goes on the air.

Also recorded from this run: MAXFRAME 4 was tried and reverted. It cut mean
burst length from 3.2 frames to 2.2, cost 18% of send throughput (1750 ->
1436 bps), and fired the "they missed a frame (BPQ32 resent it)" trigger six
times against one to three in comparable runs -- each one dropping the link
to BPSK. Smaller windows need acknowledging twice as often, every ack has to
win a turnaround against a busy channel, and a late ack is read as a frame
the far station could not decode. Dropping to BPSK then lengthens the
windows, which delays the next ack further. That trigger conflating "could
not decode" with "ack arrived late" is a real fault, now evidenced across
four runs, and is the next thing to fix.

## v0.9.179 — record a whole connection, not a fragment

Field (DW1IRF, 2026-11-30). A side-by-side run against VARA FM 4.40 over the
same radio and interface produced the most useful measurement of the project
so far, and raised a question only an audio recording can answer.

Door to door, over five messages each way, VARA needs about 45 seconds per
session climbing its ladder 5-7 seconds a rung, where SARA resumes from saved
per-station levels:

                  data rate        whole session
    send    SARA  1701 bps          266 s        VARA  1082 bps   405 s
    receive SARA  1566 bps          359 s        VARA  4326 bps   358 s

SARA is 34% faster on send and level on receive, despite VARA moving data
2.8x faster while it moves it. But that 4326 bps is the thing: it is VARA
receiving through DW1IRF's RemoteRig path, the leg this project had treated
as the limited one. It is not limited. Something gets 4.3 kbps through it
while SARA gets 1.6.

v0.9.47's "Record received audio" captures raw sound-card audio before RX
gain, which is exactly the right signal to compare against -- but it stops at
60 seconds, and a VARA session carrying 15 kB runs 92-100 seconds. A fragment
cannot show what is worth seeing: the ladder climb, how many bytes go out per
transmission before handing back, and how long each turnaround takes. The
last of those bears directly on MAX_BATCH_BYTES.

So there is now a second entry beside it, "Record received audio (4 min -- a
whole connection)". Same raw capture, 240 seconds, about 23 MB of WAV. The
60-second item stays for the quick case it was written for.

## v0.9.178 — scatter becomes opt-in, and defaults to off

Field (DW1IRF + DV1UK, 2026-11-29), on v0.9.177. The new line answered the
question it was added for:

    Bit ordering: sent 98 scattered / 0 block, received 49 scattered / 0 block  -- in use both ways

So scatter was engaging in every coded frame, both directions, at both
stations -- and the receive leg was SLOWER than v0.9.174, not faster.

That is two runs with the feature fully active and no gain to show, against
a bench prediction of 0/40 to 40/40. The bench was wrong about this link:
the field reports show 16QAM Wide C decoding hundreds of frames with 1031 Hz
at 7.3% under the OLD ordering, which could not happen if the block
interleaver really failed every frame at that damage. The synthetic channel
damaged both carriers hard and simultaneously at a payload size where the
interleaver geometry lines up worst-case, and that is harsher than reality.

The mechanism is real and reproducible, and the code stays. But it is not
earning a regression on a live emergency network, so it is now a setting --
"Scatter bit order" beside Slow PC mode and No C modes -- and it is OFF.

Switched off the station does not advertise CAP_SCATTER, so nobody scatters
towards it either and the on-air format is identical to v0.9.174 in both
directions. That is what makes a clean A/B possible: turn it on at both ends,
run the same five messages, turn it off, run them again. The receiver always
accepts both orderings whatever the switch says, so changing it mid-session
can never make an arriving frame undecodable; a test asserts that.

Not the cause of this run, but found while looking and worth recording. The
receive leg collapsed through an interaction that has nothing to do with bit
ordering:

    16QAM Wide C -> QPSK Wide  (they report 1 lost -- 16QAM Wide C on hold 90 s)
    QPSK Wide -> QPSK          (new connection: starting fresh)
    QPSK -> QPSK Wide          (trying faster again: S/N 21 dB is strong enough)
    QPSK Wide -> QPSK          (new connection: starting fresh)

ONE lost frame put the best rung on hold for 90 seconds. The sessions are
60-90 seconds long, so it never came back; each new connection then started
fresh at narrow QPSK and had two rungs to climb before the message finished.
DW1IRF decoded 176 frames of narrow QPSK this run against 231 frames of
16QAM Wide C the run before. A single lost frame should not cost a whole
session, and a new connection should not drop to the bottom when the last
one was running cleanly a rung or two up. That is the next thing to fix.

## v0.9.177 — say whether scatter is actually being used

Field (DW1IRF + DV1UK, 2026-11-29), on v0.9.176: "the results are good and
very similar to our results on version 9.174."

Very similar is the problem. v0.9.176 confirmed the fix -- the band report
reads sanely again, 231 frames of 16QAM Wide C with 1031 Hz at 7.3% and
2062 Hz at 3.9% instead of a coin flip on every carrier -- and throughput
returned to the v0.9.174 numbers with the ladder reaching 16QAM Wide and
64QAM Wide C. But v0.9.175 existed to make those damaged carriers survivable,
and nothing in either report says whether the scatter ordering was engaging
at all. The feature shipped with no observability whatsoever, which made its
effect impossible to judge from the field.

So the report now carries one line:

    Bit ordering: sent 412 scattered / 0 block, received 231 scattered / 0 block  -- in use both ways

Counted per coded frame, on both paths, since a station can be scattering
one way and not the other: it only scatters towards a peer that has
advertised CAP_SCATTER, while its own receiver always tries both orderings
and keeps whichever verifies. Uncoded modes have no interleaver to reorder
and are not counted.

No behaviour changes. This is purely so the next run can answer the question
the last one could not.

## v0.9.176 — the band report was measuring the wrong frame

Field (DW1IRF + DV1UK, 2026-11-29), on v0.9.175. Reported immediately: "it
is not moving up in speed level."

Both stations' reports showed the same impossible thing. Frames decoded,
payloads were intact, every session said `retries: none` -- and the band
report showed EVERY carrier at about 50% bit errors:

    16QAM Wide C -- 5 frames
      750:50.0%  843:51.5%  937:48.6%  1031:52.7%  ...  2156:55.4%

Fifty percent is a coin flip. No channel does that to all eighteen carriers
at once while the data arrives perfectly. The data was fine; the measurement
was wrong.

`_carrier_stats` re-encodes the corrected payload to recover the bits that
were actually transmitted, which is what makes its figures unbiased. It was
always re-encoding with the BLOCK ordering. Against a v0.9.175 scattered
frame that compares every carrier with the wrong bits, so each one measures
about half wrong -- exactly a coin flip, which is the signature.

The consequence was the whole failure. Carrier S/N is derived from those
same figures, so it collapsed, and `link_snr_db` reports
`min(preamble, carriers + 14)`:

    Speed to DV1UK-10: QPSK Wide -> 16QAM Wide C  (they report S/N 27 dB, FEC 0%, 0 lost)
    Speed to DV1UK-10: 16QAM Wide C -> QPSK Wide  (they report S/N 11 dB -- 16QAM Wide C on hold 90 s)

Climb, measure the mode against the wrong bits, read 11 dB, step down, hold
it for 90 seconds, then 180, then 360. The link could never stay on the rung
that v0.9.175 existed to make usable.

`_carrier_stats` now takes the ordering the frame was decoded with and
re-encodes to match.

Worth recording why 985 tests passed over this. The scatter tests checked
that frames DECODE under both orderings, which they did perfectly -- the
payload path was never broken. Nothing checked what the receiver then
REPORTED about those frames, so a diagnostic feeding link adaptation went
unverified. The new test decodes a clean frame in both orderings and asserts
the measured per-carrier error rate is near zero rather than near a half;
with the fix reverted it fails at 57.1%, which is the field symptom exactly.

## v0.9.175 — the interleaver was making it worse

Field (DW1IRF, four runs, 2026-11-29). 16QAM Wide C measured 1031 Hz at
6.5-8.8% bit errors and 2062 Hz at 3.7-5.1%, every other carrier under 2.5%,
while QPSK Wide over the SAME eighteen carriers measured 0.0% throughout.
Two damaged carriers out of eighteen, and the coded mode could not carry
them -- which is what kept knocking the link off the higher rungs.

It should have been able to. Two carriers is 11% of the coded bits and a
rate-2/3 code carries 33% redundancy. Three things were tried before the
cause was found, and the first two are worth recording because they both
looked right and both did nothing:

1. **Correcting the noise estimate.** `_soft_decode` measures each carrier
   against its own hard decisions, so a carrier decided WRONGLY has its
   error measured to the wrong constellation point -- a short distance. On a
   synthetic copy of the field damage it under-reported carrier 3 by 4x
   (0.293 against a true 1.163) while clean carriers read exact. Real bias,
   found and measured. Feeding the unbiased figure back as a floor changed
   the frame recovery rate by nothing at all, because the biased estimate
   was already discounting that carrier 10x relative to the band.
2. **Erasing the carriers outright** (LLR forced to zero). Also nothing.
   Identical recovery at every damage level.

That second result is the clue. If removing 11% of the coded bits entirely
is fatal, the problem is not how much was lost but WHERE the losses land.

`fec_cc.interleave_perm` is a block interleaver whose row length is the
coded bits per OFDM symbol. One carrier therefore occupies the same few
columns of every row, and reading the block back column-major turns those
columns into long contiguous runs. Steady per-carrier damage was being
converted into exactly the burst pattern a convolutional decoder cannot
survive. For this class of impairment the interleaver was doing the precise
opposite of its job -- and the measured longest run for one carrier is 8+
bits where scatter leaves none at all.

`fec_cc.scatter` replaces the row ordering with a stride permutation coprime
with the block length, derived from that length alone so both ends compute
it without signalling. The carrier's arithmetic progression maps to another
with a large common difference, and its bits land far apart in the codeword.

Measured end to end, through the whole modem in the audio domain, with
narrowband interference on 1031 and 2062 Hz:

    interference        block interleave    scatter
    25% of signal RMS        2/25            25/25
    35% of signal RMS        1/25            22/25

and on coded bits directly, carriers 3 and 12 damaged, 40 trials each:

    sigma 0.45    19/40 -> 40/40
    sigma 0.55     3/40 -> 40/40
    sigma 0.70     0/40 -> 40/40
    sigma 0.95     0/40 -> 40/40      <- the field's measured level
    sigma 1.30     0/40 -> 40/40
    sigma 1.80     0/40 -> 40/40

It costs nothing. Same bits, same symbols, same frame length, same time on
the air -- a test asserts the two bursts are the same number of samples.
Only the order changes.

Interoperation needs no flag day. Because the frame is bit-for-bit the same
size either way, the receiver decodes with the ordering that worked last,
and on failure tries the other, keeping whichever passes RS and CRC. In
steady traffic that is one Viterbi pass, exactly as before. A sender still
only scatters towards a station advertising CAP_SCATTER, so a v0.9.174
station is never sent an ordering it cannot read, and the unscattered wire
format is unchanged. Uncoded modes have no interleaver to reorder and are
untouched.

## v0.9.174 — a measurement beats a prediction

Field (DV1UK -> DW1IRF-10, 2026-11-29), with DW1IRF running as the gateway
for the first time, so its receive path carried the bulk data. Three times in
one run the ladder climbed to 16QAM Wide C on a clean report and stepped
straight back down:

    Speed to DW1IRF-10: QPSK Wide -> 16QAM Wide C  (they report S/N 21 dB, FEC 0%, 0 lost)
    Speed to DW1IRF-10: 16QAM Wide C -> QPSK Wide  (they report S/N 21 dB)

The down-step cites no losses and no FEC figure because there were none. Each
round trip costs a transmission, and two of the five test messages ran at
840-875 bps where the other three managed 1335-1466.

What tripped it: `link_snr_db` reports `min(preamble, carriers + 14)`, so
"S/N 21 dB" was the carrier figure -- a per-carrier EVM median near 7 dB,
under DOWN_CARRIER_DB's 12 for that rung. And the carriers read low because
DW1IRF's receive mangles AMPLITUDE but not phase: its 16QAM Wide C carriers
run 1031 Hz at 6.9% and 2062 Hz at 3.7%, while QPSK Wide over those same
carriers is 0.0-0.4%. The coded mode's FEC absorbed all of it and delivered
every frame.

DOWN_SNR_DB and DOWN_CARRIER_DB predict whether a mode OUGHT to work.
`n_bad` and `fec_max_pct` record whether it DID. When a report says the mode
delivered flawlessly -- nothing lost, not one byte of the FEC budget spent --
the prediction is wrong about this path, and acting on it costs throughput.
So a flawless report no longer triggers the predictive step down.

The rule is deliberately narrow, because a broad version broke two older
tests that were right:

- **Coded modes only.** A coded rung exists precisely to deliver where the
  carriers are too poor for the uncoded one, so a low carrier reading there
  is not news. In an uncoded mode it really does predict the next frame
  failing, and "16QAM Wide steps down to QPSK Wide below 20 dB" stands.
- **The carrier trigger only.** A preamble S/N under DOWN_SNR_DB means the
  signal itself is going away -- a fade, which carries into the next frame.
  Carrier EVM low while delivery is perfect is distortion the FEC is
  absorbing: a standing property of the path, not a trend.

It cannot let the ladder climb on luck. UP_SNR_TO and UP_CARRIER_TO are
untouched, so this only lets a mode that is already working stay where it is;
the moment anything is lost or the FEC starts working for its living, the
existing triggers step it down exactly as before.

Also recorded by this run: DW1IRF decoded 16QAM Wide C for the first time
(73 frames), which retires the theory that its path cannot carry amplitude
modes at all. It carries them -- poorly, and only with coding.

## v0.9.173 — the gain advice learns about the noise floor

Field (4I1JKA, 2026-11-29). The v0.9.171 caller-levels section told that
gateway to raise its RX gain from +27 to +31 dB. Taking that advice would
have put its idle noise floor at 0 dBFS -- hard clipping on hiss alone, with
no headroom left for a signal.

The blind spot is structural. Callers are measured from decoded frames, so
the sample only ever contains moments when a signal was present. The silence
BETWEEN frames is never in it, and a receiver can therefore be drowning in
its own noise while every caller figure looks healthy.

4I1JKA's raw input floor measured -31 dBFS in two runs a day apart, while its
callers arrived at -39 (DV1UK) and -41 dBFS (DW1IRF) -- both of them BELOW
the station's own idle noise. That is also why it turned away 2578 candidates
for low preamble S/N, more than every other station in the network combined.

Gain cannot fix that, because gain lifts the noise with the signal. So:

- the floor, undone back to raw the same way caller levels are, now caps the
  recommendation (`NOISE_FLOOR_CEILING_DBFS`);
- when the floor is ABOVE the quietest caller, no gain is recommended at all.
  Every setting is then a choice between clipping the noise and burying the
  signal in it, and the report says so and names what to change instead --
  the radio's volume, the squelch, the interface input.

A station with a healthy floor sees no change whatsoever: DV1UK's +22 dB
recommendation is identical with and without the floor known, and a missing,
non-numeric or NaN floor is ignored rather than fatal.

Also fixed: the second instance of the numpy truthiness trap, in the report's
"unreportable store" fallback -- `v.get('freqs') or []`, single-quoted, which
the v0.9.172 guard scan missed because it only looked for the double-quoted
form. It sat inside a try/except that would have swallowed the raise and
printed a misleading diagnostic. The guard now matches either quoting.

## v0.9.172 — the band report stops blaming the radio for a bad evening

Field (DW1IRF, 2026-11-28), three station reports from one test run. Two of
them disagreed about the same hardware, and the one that was wrong was wrong
for a reason worth fixing.

DW1IRF's report accused the audio path again: a high-frequency tilt across
the QPSK Wide carriers, 53 frames of it, the same verdict that was retracted
twice before. 4I1JKA's report, from the same evening and the same band,
settled it -- because that receiver carried BOTH Wide modes in one session:

      16QAM Wide    151 frames    2062 Hz 0.1%    2531 Hz 0.1%
      QPSK Wide      60 frames    2062 Hz 2.1%    2531 Hz 1.8%

The same carriers, through the same radio and the same interface, an hour
apart. A de-emphasis curve in the receive path cannot be clean for 151
frames and tilted for 60. What differs is not the hardware but WHEN each
mode runs.

This is a selection effect, and it is built into how link adaptation works.
QPSK Wide is the rung a struggling link falls back TO, so its frames are, by
construction, the bad moments -- the deep fade, the mobile flutter, the
distant station. And in any marginal frame the highest carriers fail first,
because they always do: they are the ones with the least margin. So the
fallback rung will show a tilt on a perfectly good radio, every time, and
the report was reading that tilt as a hardware fault.

Three conditions now have to hold before the band report may accuse the
audio path:

- the mode is not the lowest Wide rung (`_is_fallback_rung`), because that
  rung's frames are selected for being bad;
- at least 150 frames, so a handful of fades cannot carry the verdict;
- no faster Wide mode in the same report ran cleaner over the same carriers
  (`_faster_wide_seen`) -- if one did, the receive path is fine and the
  tilt belongs to the conditions.

On this run the new rule reports DW1IRF's tilt as what it is -- marginal
frames on the fallback rung -- and leaves both gateways' 16QAM Wide bands
described as clean across the full range, which is what they measured.

Also fixed: `_faster_wide_seen` reintroduced the numpy truthiness trap that
v0.9.167 removed two days earlier. `t.get("freqs") or []` asks an array for
its truth value and raises, silencing the whole band section. The guard test
in `test_band_report.py` now scans code rather than the whole file, so the
comment that documents the trap no longer trips it.

## v0.9.171 — a gateway's RX gain, judged against everyone who calls it

Field (DW1IRF, 2026-11-27), on how a gateway should be tuned: "do we again
auto tune to just one other Gateway and then it auto tunes per the stations
that connects as it remembers?"

It does not, and it cannot: a gateway has ONE set of levels for every caller,
because the gain must be set before anyone calls. Per-station levels are for
when the gateway calls OUT, and for user stations tuning to gateways. That
part of the design is right and is unchanged.

But TX level and RX gain are not the same kind of setting, and the station
treated them the same. TX level is where this station's audio clips its own
modulator -- a property of its own hardware, not of who is listening, so one
value for all callers is correct. RX gain depends on how loud the CALLERS
arrive, and they arrive at wildly different strengths. One ping against one
partner on one day is poor evidence for a figure that governs everyone, and
until now it was the only evidence there was.

The asymmetry in consequences runs the wrong way for an emergency network.
Too much gain clips the strongest callers; too little loses the weakest --
and the weak ones are the portable, low-power, wire-in-a-tree stations that
need a gateway most.

So `caller_levels.py` keeps what every station sounds like at this receiver
BEFORE its own gain, which is the part that belongs to the caller and the
path and stays true when the gain changes. The report then says what gain
would suit them all:

    Callers heard, and the RX gain that would suit them (a gateway uses one
    gain for every caller):
      3 stations heard, 120 frames. Levels before your RX gain:
        DV1UK         -18 dBFS typical (-21 to -15, 40 frames)
        4I1JKA        -34 dBFS typical (-37 to -31, 40 frames)
        DU3FS         -52 dBFS typical (-55 to -49, 40 frames)
      Your RX gain +24 dB puts DV1UK at +6 dBFS and DU3FS at -28 dBFS.
        DV1UK has peaked at +22 dBFS -- that is clipping, and a clipped frame
        is lost however strong it was.
      -> -8 dB would be better: it keeps DV1UK, your loudest caller, off the
         ceiling. DU3FS drops to -60 dBFS, which is the price of not clipping
         the loud one.
      Nothing has been changed. A gateway runs unattended, so the gain is
      yours to set.

It recommends and never applies. A gateway is unattended by definition, and
a gain that changes itself at three in the morning during an activation is
not something to write lightly. It also waits for real evidence -- two
stations and thirty frames, five per station -- so one loud neighbour cannot
set the gain for the whole network, and it drops a station not heard for a
month, which says nothing about today's antenna.

TX stays procedural: tune against a second partner occasionally and compare.
If two partners disagree by more than a few dB, one of them has a sick
receiver rather than your level being wrong -- and DV1UK's own report, with
a -5 dBFS noise floor and 1780 rejected candidates, is a live example of a
station that would mislead a sweep.

## v0.9.170 — Auto-Tune's last word is now as good as its decision

Field (DW1IRF, 2026-11-27): "during the tuning process there are times we see
a good result but at the end of the auto tune process, it will leave it with
a result where some maybe yellow or even red status, then saves it at the
end... for those stations that should have a good result but due to our
existing tuning process gets a bad result then it would be bad for that
station."

The CHOICE was never the problem. `txtune_choose` takes the best MEAN of
several pings at each level, prefers the loudest within a dB of the best, and
keeps the current level unless something beats it by two. That logic is
sound and this release does not touch it.

The last word was the problem. Since v0.9.16 the run ended with ONE ordinary
ping, to stop the window showing the final sweep level (often a deliberately
quiet one, yellow). But one ping is a single sample of a figure that moves
several dB between frames -- so it can land yellow or red on a level that is
genuinely the best of those tried, which is exactly what he watched happen.
Worse, `_send_ping()` with no modulation uses BPSK when Auto is selected
(v0.9.41), while the sweep measures QPSK Wide: the number left on screen was
not even in the same units as the decision behind it.

So the confirmation now matches the decision. Three pings, in the mode the
sweep used, averaged -- and the result is stated against what the sweep
measured for that level:

    Confirmed TX 28% to DV1UK-10: data carriers 13 dB (good) over 3 check
    pings -- matches the 13 dB measured while tuning.

Where they disagree by 4 dB or more it says so, and says the level kept is
still the best of those tried, so a worsening band does not read as a failed
tuning. Where no check ping comes back, the level stands and is reported as
unverified rather than silently.

In his own numbers: a confirming ping that happened to read 5 dB would have
left a RED box as the last thing on screen; averaged with two ordinary ones
it reads 11 dB, which is not red. That single case is in the tests.

## v0.9.169 — the band report was measuring WHEN a mode is used, not the band

Field (DW1IRF, 2026-11-27), the run straight after he saved his tuned levels.
It carried both Wide modes, over the SAME carriers:

    QPSK Wide    (20 frames)  2062:4.5%  2250:2.8%  2531:4.1%   "tilted"
    16QAM Wide C (35 frames)  2062:0.1%  2250:0.1%  2531:0.1%   clean

16QAM needs a BETTER signal than QPSK, so a band rolled off at the top would
fail there first. It was spotless. His receive band is fine all the way to
2531 Hz, and it always was.

What the report had found is a selection effect of its own making. QPSK Wide
is the mode the rate control drops TO when a link is struggling, so that
bucket holds only bad-moment frames -- and in a marginal frame the top
carriers go first, because they are always the weakest. Reporting per
modulation and judging each bucket alone turns "this mode is used when things
are bad" into "this band is bad".

I called it a de-emphasised audio tap in 0.9.165 and repeated it to him as
hardware advice across three reports, with a slope and an octave figure to
make it sound settled. He asked whether anything in the last test was worth
changing before he rewired a radio in Navotas. It was.

The verdict now has to earn itself. If another mode over the same carriers
runs the top clean AND needs at least as good a signal, the band is declared
fine and the mode that proves it is named -- an EASIER mode being clean
proves nothing, so narrow QPSK's clean band cannot clear a wide one. Under
40 frames it says plainly that this is not evidence about the band on its
own. Only a tilt over enough frames, with nothing sharing those carriers
doing better, now points at the receive audio path.

### What the levels were worth

The same run, the other half of the story: after Auto-Tune and SAVE on his
side, DV1UK started sending him Wide for the first time.

    from DV1UK-10   before: QPSK 92%, BPSK 8%, Wide 0%
                     after: QPSK 88%, 16QAM Wide C 11%
    delivered receive  ~800 bps -> 1720 bps

4I1JKA, which has not been tuned, is still QPSK 84% / BPSK 16% and delivers
642 bps to his 1720 from DV1UK. The levels were the story; the band never
was.

## v0.9.168 — the Ping window says when the levels on screen are not the saved ones

Field (DW1IRF, 2026-11-27). He ran Auto-Tune to DV1UK, dialled in TX 28% and
RX 24 dB, and did not press Save. The header still read `Saved levels: RX +27
dB, TX 12% (2026-11-27)`. So when DV1UK pinged BACK a few minutes later, his
station answered at the SAVED 12%:

    from DW1IRF, sliders at 28%   DV1UK hears you   S/N +24   Data +12  green
    from DV1UK, he replies at 12%  You hear DW1IRF   S/N +12   Data  +5  RED

Twelve dB on the same link in the same evening, and his data carriers in the
red at the far end, because of one unpressed button. The two screenshots
contradicting each other is what made it findable at all.

A gateway auto-saves and announces `APPROVED: Saved for ...` in bold.
Everyone else got `Ping again after a change to see the effect. Press Save
(above) to keep these levels for this station.` -- grey, permanent, and
indistinguishable from boilerplate whether anything is pending or not. That
asymmetry is how a station runs yesterday's levels all day, and the saved
levels are the ones it answers every caller with.

The saved-levels line now says so, where the levels are shown, and in red:

    Saved levels: RX +27 dB, TX 12% (2026-11-27)  --  NOT SAVED: the sliders
    say RX +24 dB, TX 28%. Press Save, or this station keeps transmitting at
    the saved levels.

Only the levels that actually differ are named, a station with nothing saved
is not nagged about a mismatch, and pressing Save clears it at once.

Two notes for whoever touches this next. The traces fire while the window is
still being built, so the lookups read `self.__dict__` directly: `getattr` on
a Tk subclass goes through Tk's own `__getattr__`, which delegates to
`self.tk` and recurses until the stack ends -- the first version of this
crashed the offline suite with exactly that. And the whole thing is wrapped:
a warning label must never break the window it warns in.

### A correction to 0.9.167's analysis

I told him the ping only probes the narrow band and therefore could not see
the receive tilt. Wrong: `txtune_mode()` picks QPSK Wide whenever both ends
hear each other well, so those "Data +13 dB" figures are real Wide-carrier
measurements -- and 13 dB on the weakest Wide carrier is good. That sits
oddly against the band report's 3-6% errors on the top carriers, which came
from 15 frames. The narrow S/N slope (805 frames, 5.4 dB per octave) stands;
the Wide figures want more frames before anyone rewires a radio for them.

## v0.9.167 — the air rate on screen, and two of my own mistakes

Field (DW1IRF, 2026-11-27): "Did we indeed get to as fast as 5,167 bps? Our
speed gauge is only tops 3k and I am not sure I even saw it goes up to the 3k
limit." He was right to ask and the gauge was right. The gauge shows
`rate_bps()` -- payload DELIVERED over a rolling window, which peaked at 1390
bps that run. 5167 was the air rate: what the modulation carries while the
carrier is keyed. I quoted a capability as an achievement.

Then: "does the VARA FM speed status where it just shows 566, 1188, 2390,
3188, 4252, 5668 ... is the actual (delivered) speed like what our Speed
gauge measures, or it seems to me it just shows the top speed of each level?"
A fixed ladder of repeating values is not a measurement, so it is almost
certainly the level's nominal rate -- the equivalent of our air rate, not of
our gauge. Which means his comparison was reading VARA's label against our
delivered figure, two different quantities, and the honest comparison is the
one he was already making: time to pass the same message. By that measure
SARA FM is level with VARA FM and sometimes ahead.

So both numbers now show, side by side: `TX 1390 bps  ·  air 5400 bps (16QAM
Wide)`. `ofdm_core.air_bps()` works it out from SAMPLE_RATE / N_SYM, the
carriers in use and the convolutional rate, and agrees with the hand figures
to the bps: 900, 1800, 2700, 3600, 5400, 6075, 8100. The gap between the two
is the overhead, which is where the remaining speed is.

### The band report's fault, which 0.9.166 printed instead of hiding

    (could not be worked out: ValueError: The truth value of an array with
     more than one element is ambiguous. Use a.any() or a.all())

`not freqs` on a numpy array. Carrier statistics arrive as numpy arrays and
the tests built them from Python lists, so the tests passed on a shape the
program never sees. They now build them the way `_note_carriers` does.

That is the whole value of 0.9.166: one line in the report turned a silent
third failed run into a named bug.

### The clock rule could never have passed

0.9.163 called a figure settled only if the per-frame spread was under 40
ppm. DW1IRF's three gateways came back at spreads of 73, 91 and 94 ppm over
43 to 294 frames -- all dismissed as "disagree too much to trust". But the
premise of the whole module, written above CLOCK_FIX_MIN_PPM, is that one
frame is good to about +-100 ppm. A spread near 100 is the HEALTHY reading. I
had written a test the measurement could never pass, and so the module could
never answer the question it exists to answer.

What a correction acts on is the mean, and how well the mean is known is the
standard error. At 294 frames DW1IRF's -19 ppm was known to +-5 ppm. That is
now the test, with the spread watched only for scatter far beyond what the
measurement itself explains. On his own data all three gateways settle, and
the answer is useful: his station and all three agree within -27 to +63 ppm,
so clock offset is NOT what caps transmission length on these links -- which
is the first real evidence that the batch cap could come up.

## v0.9.166 — a diagnostic that fails silently is worse than none

Field (DW1IRF, 2026-11-27), first run with reports from BOTH ends of the
same link. The two corroborate each other to within 1%:

    DW1IRF sent      5167 bps air   DV1UK received   5106 bps air
    DV1UK  sent      2000 bps air   DW1IRF received  2007 bps air

His transmit has climbed from 3446 bps on 2026-11-26 to 5167, and is now
reaching 64QAM Wide C for a quarter of its bytes -- the top of the ladder is
no longer out of reach. The other direction has not moved: 89% of what DV1UK
sends him is still plain QPSK. The asymmetry is now 2.6 to 1.

And the section added in 0.9.165 to explain exactly that -- **Receive band,
whole run** -- printed nothing at all in his report, from a run that logged
twenty carrier checks. The caller wrapped it in `except Exception: pass`, so
the report could not say whether there was no data or a fault. A whole test
run went by without the one measurement it was built to take.

It now always prints its heading, and when it has nothing it says which:
no accumulator, no frames carrying carrier statistics, data present but
unreportable (with the shapes), or the exception itself. Four of the band
report's tests now hold it to that.

### What the gateway's own report shows

DV1UK's figures, which no amount of looking at DW1IRF's logs could give:

    Noise floor      DV1UK  -5 dBFS      DW1IRF  -40 dBFS
    Rejected cands   DV1UK  680          DW1IRF  11

Thirty-five dB hotter, and sixty times the rejected candidates: 425
snr_too_low_for_mode, 207 low_header_confidence, 24 implausible_length. Its
received signal level is fine (-15 dBFS), so this is not the signal -- it is
what the receiver hears BETWEEN signals. That is an open squelch putting
full-scale FM hiss into the sound card, and the detector spends the whole run
finding candidates in it. Worth DV1UK's sysop closing the squelch or taking
audio from a point that is quiet when the channel is.

Also, from its side: DV1UK made FOUR rate decisions toward DW1IRF in the
entire run, against dozens the other way. Its own carrier checks fault the
BOTTOM of the band (750 Hz 5.7%, 938 Hz 6.0%, 1031 Hz 3.9%) -- the opposite
tilt to DW1IRF's, and another sign of a level problem rather than a path one.

### Not a modem fault, again

DW1IRF's clock figures now file under the right station, and say something
useful: DV1UK +21 ppm over 418 frames, mean known to +-6 ppm. The two sound
cards agree closely, so clock offset is NOT what limits transmission length
on this link. The 115 ppm spread on the per-frame figures is measurement
noise, which is what the module is built to tell apart from a moving clock.

## v0.9.165 — his receiver is the slow half, and the report now says so

Field (DW1IRF, 2026-11-26): a full test matrix, five message sizes, both
directions, two gateways. The headline is in the asymmetry.

    What WE send THEM   16QAM Wide C 84%, QPSK Wide 14%  -> 3446 bps air
    What THEY send US   QPSK 90%, BPSK 8%, Wide 2%       -> 1755 bps air

Exactly half, and his own table shows it: sending runs 1000-1100 bps
delivered, receiving 490-720. All four gateways announce they decode 16QAM,
64QAM and coded, so nothing is being refused. They believe what his receiver
reports about their signal, and his receiver is right: the one Wide-mode
carrier check in the whole report reads 2062 Hz at 8.2% bit errors and S/N
5 dB, 2344 Hz at 6.7%/3 dB, 2531 Hz at 7.1%/3 dB, while the bottom of the
band is clean. The Wide-only carriers above 1875 Hz are dead.

So the de-emphasised audio tap is not a side issue after all, and it is not
costing him a few percent. It halves everything he receives -- and receiving
is the direction that matters for collecting mail. I had this backwards
twice: I analysed a SENDING session, where his receive path never comes into
it, and concluded the tap was third on the list.

That evidence was one check out of twenty-four, buried mid-log, which is why
it took three rounds to find. The station report now carries **Receive band,
whole run**: bit errors per carrier accumulated over the entire session, with
a line saying in plain words whether the top of the band is far worse than
the bottom, which is what a de-emphasised tap looks like, and that this is
why far stations keep to the slower modes when sending here.

### The clock measurement from 0.9.163 was filed under the wrong station

His report:

    ID        +100 ppm (spread 56, 16 frames, range -10 to +193)
    DW1IRF     -8 ppm (spread 70, 14 frames, range -131 to +95)
    WIDE1     +10 ppm (spread 14, 2 frames)

None of those are gateways. `ax25_hops` returns `(next_hop, heard_from,
digis)` and 0.9.163 used `[0]` -- the address the frame is going TO. So
everything received was filed under DW1IRF (the addressee: us), and the
beacon destinations ID and WIDE1 became stations. Four gateways' sound cards
averaged into one bucket, which is precisely what a 70 ppm spread over a
-131 to +95 range means.

It is `[1]` that says who transmitted. Through a digipeater that is the
digipeater, which is correct: the clock being measured belongs to whoever
keyed up.

### Also seen, not a modem fault

A 4:19 session with DX1FLR-10 moved 158 bytes: a perfect 41.6s / 4.2s
alternation of both stations' AX.25 retry timers, at S/N 22-23 dB with FEC
0%. Both ends alive, polling each other, neither sending anything. That is
the application layer, and it matches DW1IRF's earlier report of DX1FLR-10
answering "Welcome to DX1FLR. Type ? for help." instead of forwarding -- that
gateway does not hold a BBS user record for his callsign.

## v0.9.164 — the Windows build takes clock_stats with it

`build_exe.bat` names its modules explicitly (`--hidden-import fec_cc
--hidden-import session_stats ...`) and 0.9.163's new `clock_stats` was not
among them. Caught before a build rather than after: the station that needs
these measurements most is DW1IRF's Windows PC running Winlink Express, so a
frozen build without the module would have wasted the trip.

## v0.9.163 — measuring the thing that actually limits the speed

Field (DW1IRF, 2026-11-25). A 10 kB message to 4I1JKA on a clear channel:
1:41, zero retries, nothing waiting on retry timers -- and 971 bps. Then:
"I am not sure how VARA FM can use a higher speed even though using the same
setup we have now... in Vara FM we go speed up to 9600 > 5500 > 4400 > 2200
to finish the same 10kb message."

He was right and I was wrong twice over.

First I blamed the audio tap. The tilt is real (562 Hz at S/N 17 dB, 1781 Hz
at 0-2 dB, the same shape in all nine carrier checks) and it does gate the
faster rungs -- UP_CARRIER_TO wants the weakest data carriers at 19-24 dB.
But it is not what costs the session. Where the 101 seconds went:

    actually sending data    32 s   32%
    keying silence           30 s   30%   (0.75 s x 40 transmissions)
    waiting -- acks, theirs  39 s   38%

16QAM Wide C, the mode he was already in, carries 3600 bps on the air after
FEC. He delivered 971. The modulation was never the limit; a third of the
session was spent transmitting at all.

Then I proposed raising MAX_BATCH_BYTES to the AX.25 window, which would be
worth about a fifth of the session -- and the comment above that constant is
the record of exactly that experiment failing on the air. A 1780-byte burst
failed CRC repeatedly with drift swinging -110 to +170 degrees at quality
0.95; 500 bytes failed too, at drift_deg=-89.975, right on the quadrant
boundary. The cap is DURATION, and the limit is the two stations'
sound-card clocks running at different rates. His own log says
clock_ppm_est=160 -- above the 150 ppm that 250 bytes was validated against.

So the batch cap cannot move until the clock offset is corrected, and that
is where the real finding is: the receiver MEASURES the offset on every
candidate (preamble_ppm, from the four preamble repetitions) and then does
nothing with it below CLOCK_FIX_MIN_PPM = 500. That floor is right for one
frame, which is only good to about +-100 ppm, and two field incidents
(DW3TDJ 0.9.53, DV1UK 0.9.58) show what a wrong correction does: the station
goes deaf to everyone until it is restarted.

It is the wrong floor for fifty frames. A sound card's offset is a constant,
so the error in the mean falls as 1/sqrt(n): fifty frames put a 160 ppm
offset inside +-20 ppm, which is well under the floor's own uncertainty.

`clock_stats.py` keeps that average per station, and the station report now
carries it with the spread, the standard error, the sample count and the
range -- and says in plain words whether the figure is trustworthy yet, or
whether a wide spread means the MEASUREMENT is noisy rather than the clock
moving. It corrects nothing. It is the evidence that decides whether
correcting below the floor, and then lengthening transmissions, is safe with
a given station. Decoded frames now carry their own estimate
(`DecodedFrame.clock_ppm_est`), which was measured all along and kept only
on the frames that FAILED.

The report also gains **Far stations' decoders**: what each peer announced it
can decode, and the fastest rung that allows. A station that never
advertises 64QAM pins us at 16QAM however good the link is, and nothing in
the report said so -- which is half of why the VARA comparison was puzzling.

`test_clock_stats.py` (19 checks, run from the offline suite) holds the
module to the premise: the per-frame scatter stays wide while the mean lands
on the true offset, and nothing is called settled until there is enough
agreeing evidence to act on.

### Still to do, in order

1. His TX delay is 600 ms -- SARA FM's safe default, not a fast one. 40
   transmissions x 0.75 s is the 30% above. Testing 250-300 ms costs nothing.
2. Apply the averaged correction below 500 ppm, gated on sample count and
   spread, reusing the existing trial/confirm/revert machinery.
3. Only then raise the batch cap -- with a capability bit, since
   MAX_RX_DATA_BYTES_QAM16 = 860 means every existing station drops a bigger
   burst in silence.
4. The audio tap and 64QAM: still real, worth about 9 s of his 101.

## v0.9.162 — the docs catch up

No change to the code. The documents say what the station now does.

`docs/RASPBERRY_PI.md` gains **Using the mail page** (several recipients and
the semicolon that separates them, Disconnect and why it takes ten seconds, a
message marked Forwarded that was refused, the page's own stale-copy bar) and
**Shutting down** under the day-to-day commands, with the reason the order
matters rather than just the command.

The install guide volunteers follow -- "PAREDN Pi station — first install" --
gains the same three subsections under step 10, **Shutting the station down**
under the field Wi-Fi step, five more rows in the troubleshooting table, and
current bundle filenames: it still showed the old date-named zips.

## v0.9.161 — Shut down and Restart from the webmail

Field (DW1IRF-5), after being walked through stopping the stack by hand:
"probably best to put shutdown button on our webmail gui so when a station is
done in the field it will be easy for them to get a good shutdown."

Right, and the reason is that the ORDER matters and nobody in the field has a
terminal. Two separate things need protecting:

The MAIL. LinBPQ writes its message database and DIRMES.SYS as it works.
Killed mid-write, the index can describe messages that are not there. So it
is stopped first, alone, and given up to twenty seconds to finish.

The SD CARD. Linux holds written data in RAM before it reaches the card, and
the card's controller holds it again. Power cut with those buffers dirty is
the usual way a Pi card is wrecked, and it takes the filesystem rather than
one file. So the writes are synced and the halt is left to systemd, which
unmounts properly. `poweroff -f` would skip exactly the step that matters.

`pi/paredn-powerdown.sh` does that in order, and `install_pi.sh` installs it
root-owned with a sudo rule that names the script and its two arguments and
nothing else -- a rule that let the webmail run anything would turn a
convenience into a way in. The rule is checked with `visudo -cqf` before
being put in place, because a bad file in sudoers.d breaks sudo for everyone,
including the operator who would have to repair it.

`pi/tests/test-powerdown.sh` replaces systemctl and sync with recorders and
runs the script for real, so the order is actually observed rather than read:
LinBPQ, modem, webmail, sync, sync, systemd poweroff. It also holds the
installer to the narrow rule, visudo, and root ownership.

## webmail v1.21.0 — the button for it

In Settings, under Station power: Shut down and Restart. Not on the connect
bar, where a thumb would find it, and behind a confirmation that says the
part that cannot be undone -- nothing here can turn the station back on, and
if you are on the station's own Wi-Fi that goes with it.

The station is asked first whether it can do this at all (`GET
/station/power`), and the section stays hidden where the sudo rule was not
installed: a control that cannot work should not be on the page. The answer
is cached, except a "no", which is re-checked in case the installer is run
while the webmail is up.

The reply is sent BEFORE the script runs, since the machine that would answer
is the one going down -- and the page treats the station going quiet
mid-request as success, because that is what success looks like from a phone.

## v0.9.160 — carries webmail 1.20.2

No change to the modem.

## webmail v1.20.2 — one disconnect at a time, and you can see the wait

Field (DW1IRF-5): "The disconnect once used and then at some time between 10
seconds a connect request is made again, this gets the webmail in idle and no
connection is made to the Gateway, is there a way for the disconnect to
disappear when used and then appear if the function again is ready and
available? This way the user won't be able to clicked the disconnect and add
more delays."

He could press it again mid-disconnect because `showDrop` runs every three
seconds from the session watcher and set `disabled = false` each time,
undoing the click's own guard. A second press starts a second ten second
hold on top of the first, and takes the connect script away again while the
first run is in the middle of putting it back -- which is how an entry ends
up empty with nobody holding it, and the station idle with nothing dialling.

So while a disconnect is in flight the button belongs to the disconnect.
Greyed, counting down, and not hidden: v1.18.x hid this button and he could
never find it, and a control that vanishes teaches nothing about why. The
countdown also answers the rest of his question -- the wait is visible, and
so is the moment it is ready again.

Two more things fell out of it:

A state change made DURING those ten seconds used to be lost. A session
ending mid-disconnect called `showDrop(false)`, the guard dropped it on the
floor, and the button sat looking live with nothing to disconnect from. What
was asked for is remembered now and applied when the countdown ends.

And the page's own button only guards the page that pressed it. A second
phone, a second tab or a reload can post the same request, so the station
takes one disconnect at a time and tells the others how many seconds are
left rather than starting anything.

`tests/drop.test.js` drives the real page through it: pressable, pressed,
refused while counting, its own label back, pressable again. `dropsession.
test.js` posts a second disconnect 800ms into the first and holds the
station to refusing it while still finishing the first properly.

## v0.9.159 — carries webmail 1.20.1

No change to the modem.

## webmail v1.20.1 — the To box agrees with its own advice

Field (DW1IRF-5), straight after 1.20.0: "while typing the email address a
suggestion shows up and pick it for the email address the comma disappears
from the TO: box, it again just shows space. Although if manually done it
would keep the comma in the address line."

He is right to flag it. 1.20.0 accepts spaces, so picking a suggestion still
sent correctly -- but the box was putting back the very thing that had just
silently broken multiple recipients for him, and an operator who has been
bitten by spaces should not watch the page reintroduce them. A control that
contradicts its own advice is not a cosmetic problem.

Everything that writes the To box now writes "; ": picking a suggestion, and
the address book's add button, which had the same space. The suggestion
matcher also treats a space as a separator, which it did not before -- with
two addresses in the box it was taking the whole line as the search term, so
the suggestions stopped appearing after the first recipient.

`tests/recipients.test.js` now checks every writer of that box, and that the
matcher finds the word being typed after a semicolon, a comma or a space.

## v0.9.158 — carries webmail 1.20.0

No change to the modem.

## webmail v1.20.0 — several recipients, and where they actually go

Field (DW1IRF-5): "whenever I send to multiple addresses, it doesn't get
received although it says in the session that (FS Y), the status on the sent
message in the Sent in-Box is (PF)... In the TO: box, when I add a multiple
email address I use comma or semi colon and it becomes spaces."

The spaces were the fault, and they were ours. BPQ32's New Message handler --
SaveNewMessage in WebMail.c, which is what the compose form posts to --
separates recipients on a SEMICOLON and nothing else:

    HDest = _strdup(WebMail->To);
    while (HDest && HDest[0]) {
        HDestRest = strlop(HDest, ';');
        ...
        HDest = HDestRest;
    }

So "a@x.com b@y.com" was never two recipients. It was one recipient whose
address has a space in it, which came out as to=A via="X.COM B@Y.COM" -- an
address that cannot exist. The CMS has no quarrel with a message it is
offered, so the proposal was accepted, FS Y came back, BPQ32 marked it
forwarded, and nobody received anything. Every part of that is working as
built, which is why it was invisible. (A second handler, for template forms,
splits on " ;" and would have forgiven us. Plain messages do not use it.)

Verified on real LinBPQ 6.0.26.1 by posting both forms at its own WebMail
and reading its message directory afterwards:

    K6IRF@YAHOO.COM DW1IRF@WINLINK.ORG  K6IRF  K6IRF  28_K6IRF   (space)
    K6IRF@YAHOO.COM                     K6IRF  RMS    26_K6IRF   (semicolon)
    DW1IRF@WINLINK.ORG                  K6IRF  RMS    27_K6IRF   (semicolon)

One message addressed to nowhere, against two addressed to the gateway. The
page now takes whatever the operator types -- comma, semicolon, space, or a
line break from a paste -- and hands BPQ32 the one separator it reads. The
placeholder shows semicolons too; the old one taught spaces.

### The second fault, found while proving the first

With the separator fixed, his two addresses still went different ways:

    k6irf@yahoo.com      -> to K6IRF   (the local BBS -- it never leaves)
    dw1irf@winlink.org   -> to RMS     (out through the gateway)
    RMS:k6irf@yahoo.com  -> to RMS     (out through the gateway)

SaveNewMessage decides with

    if (strlen(HDest) > 6 || !CheckifPacket(Vptr))   // treat as email

and "k6irf" is five characters, while CheckifPacket calls the last element of
yahoo.com a continent or country. Both halves of the test fail, so the
message is filed as packet mail for a local user, with no warning at all. A
callsign-shaped local part is exactly what a radio operator uses for their
own webmail, so this is not an edge case for us.

An explicit RMS: prefix skips that test, so the page now adds one to an
internet address whose local part is six characters or fewer -- and only
where the station HAS a gateway entry to route through, because without one
RMS: would queue the message to nobody, which is worse than the wrong
mailbox. A packet address (no dot, or hierarchical and ending in a continent
such as .ASIA), a long local part BPQ32 already gets right, and anything the
operator has prefixed themselves are all left exactly as typed.

Both are in `tests/recipients.test.js`, which reads the page's own separator
and its own routing function rather than a copy that could drift.

### For G8BPQ

A fourth finding for the list: SaveNewMessage splits recipients on ';' alone
while the template-form path splits on " ;", and the strlen(HDest) > 6 test
sends mail for a short callsign-shaped internet address to a local user.

## v0.9.157 — carries webmail 1.19.3

No change to the modem.

## webmail v1.19.3 — a station being helped must not look misconfigured

Field (DW1IRF-5): "I connected to DV1UK-10 and then in the middle of
connection I did the disconnect, then shows this (No gateways to call: the
RMS entry's connect script is empty. Add one in Mail Mgmt > Forwarding, for
example "C 1 DV1UK-10".)"

Nothing was wrong with his station. v1.19.2 takes the connect script away for
about ten seconds so the node has no next line to dial, and the connect bar
read the entry during that window and reported exactly what it found. Of all
the things that line could do, sending an operator off to edit his forwarding
in the middle of a disconnect, with mail still to send, is the worst.

The hold is now recorded in the proxy, and anything that reads the entry
while it is in force is told what the script WILL be again rather than the
gap we made on purpose. The bar keeps its gateways throughout, and the
station reports `holding` so the page can say "finishing the disconnect"
instead of crying misconfiguration. A hold that somehow outlives its drop
puts the script back after forty-five seconds regardless.

Mutate `listGateways` to report the gap honestly and `dropsession.test.js`
fails with his symptom exactly: no gateways, empty script, mid-disconnect.

Also worth recording, from the same run: "I used it in an ongoing good
connection where it is transferring files and would take a bit of back and
forth TX and RX before it fully disconnects... while on a non responding
Gateway a disconnect is easily made." That is right, and it is AX.25 doing
its job. A healthy link has frames outstanding and a window to close, so the
DISC waits its turn behind them and is acknowledged; a dead one has nothing
in flight to finish. The wait is the protocol being honest, not the button
being slow.

## v0.9.156 — carries webmail 1.19.2

No change to the modem.

## webmail v1.19.2 — a connect script is a list of things to TRY

Field (DW1IRF-5), six seconds after pressing Disconnect:

    09:14:19 <RMS  DISCONNECTED
    09:14:25R Pause Ok
    09:14:25R C 1 DX1FLR-10

"You will notice that it seems like it is going through the script of the
RMS." It was, and that is the node doing exactly what it is configured to do.
A connect script is a list of alternatives to try, and a circuit that
disconnects looks to BPQ32 exactly like a gateway that did not answer -- so
it runs ELSE, PAUSE 5, and dials the next line. Hanging up ends a CIRCUIT. It
cannot end a RUN, because ending one line of the script is what the script is
written to survive.

Nothing on the node's side says "stop forwarding". What does stop it is an
entry with nothing left to dial. So Disconnect now takes the entry's connect
script away first, hangs up, watches for about ten seconds and closes
anything that opens in the meantime, and then puts the script back. A run
cannot step to the next line because there is no next line.

The original goes into the restore file before it is taken away, so a process
that dies in those ten seconds still puts it back at the next start -- the
same safeguard the gateway calls have had since v1.13.0. Where a gateway call
had already narrowed the entry, what goes back is the station's own list, not
the single line that call left behind.

It takes about ten seconds, so the page says so rather than letting the
operator press it again.

The stand-in node in the tests now walks its script after a disconnect, the
way a real one does, behind `/_test/walkscript`. Leave the script in place
instead of taking it away and `dropsession.test.js` fails with the field's
own symptom: RMS dialled again, seconds after being told to hang up.

## v0.9.155 — carries webmail 1.19.1

No change to the modem.

## webmail v1.19.1 — a Disconnect that leaves the station ready

Field (DW1IRF-5), the first session that actually hung up: "once I send the
disconnect it send a TX request and that disconnects it" -- then "I clicked
on the drop down to connect to a new Gateway, the dropdown only list the
gateway that was just disconnected", and "most of the time on second
connection upon disconnect, the Radio does not connect even though the
Gateway button was already clicked. Unresponsive."

He also asked whether there is a timer to wait out, and whether it could be
shown. There is no timer. What he found was the teardown, half done.

A gateway call narrows RMS's connect script to the one gateway, and the
dropdown reads its list out of that same script. Putting the script back was
left to the gateway watcher, which polls every three seconds and then needs a
read and a write of its own. For those few seconds after a Disconnect the
station sat in the state the operator least expects: the list narrowed to the
gateway just hung up on, and gatewayRun still set, so the next call came back
"a session is already running" -- the "gateway is in use" of the earlier
report, read in the field as a button that does nothing. The leftover script
is also why an unresponsive call then ran the wrong one: what went out was
the line still in the entry, not the gateway just picked.

The drop finishes the job itself now, before it answers: the stream is freed,
the lock is off, the connect script is back, and the page re-reads the
gateway list on the way out. The watcher finds nothing left to do. Where no
run is in hand, the restore file is used instead, so a narrowed script left
by a watcher that died is put back too.

`tests/dropsession.test.js` covers it end to end. Leave the restore to the
watcher again and it fails with the field's own three symptoms: a one-gateway
dropdown, `C 1 DX1FLR-10` still in the entry, and "A session to DX1FLR-10 is
already running" on the next call.

## v0.9.154 — carries webmail 1.19.0

No change to the modem. The KISS hold-off added in 0.9.151 is still there and
still right, but it is now the fallback rather than the way out: the webmail
asks BPQ32 to hang up first, and only breaks the link from underneath it when
BPQ32 shows no session or will not let go of one.

## webmail v1.19.0 — Disconnect, because the node can hang up after all

Field (DW1IRF-5) on 1.18.4: "I used the drop the link button, then it states
that the gateway is in use. After a while I noticed it still continues with
the connection... Then I tried again and it seems like it is still connected
to a gateway but nothing is happening. Like it is out of sync."

Closing the KISS socket was never going to end a session, and this is why. A
port that goes away is not a transmission that failed: BPQ32 keeps the AX.25
session and the stream allocated, waits for the port to come back, and
carries on where it left off. Twelve seconds of silence is nothing to a link
layer whose own patience is FRACK x RETRIES. The stream it went on holding is
the second half of the report -- StartForwarding only dials when the entry's
Forwarding flag is clear, and that flag is cleared by the circuit
disconnecting, so "still connected but nothing is happening" is exactly what
a station looks like afterwards.

I had this wrong twice, and said so twice in these notes. BPQ32's FORWARDING
page has no stop -- FWDSave takes StartForward and nothing else -- but its
MAIL STATUS page has a Disconnect, and this proxy has used it since v1.14.2
to clear a stream left behind by a failed connect. In BBSHTMLConfig.c that
button is ProcessDisUser -> Disconnect(Stream), and asmstrucs.h has
`#define Disconnect(stream) SessionControl(stream,2,0)` -- the same call
BPQ32's own terminal makes to hang up. It is a proper teardown: the far
station is told, the circuit closes, the Forwarding flag clears and the
stream is freed, so the next call can dial straight away.

So the button asks BPQ32 to hang up, and only falls back to holding the KISS
port shut when BPQ32 shows no session at all or will not let go of one. It is
called **Disconnect** now rather than Drop the link, and the confirmation no
longer warns that the far station is left guessing, because it is not. The
reply says which way it went -- a hang-up and a session you can replace at
once, or a link broken from underneath a node that is still holding it --
because those mean different things for the next call.

`tests/dropsession.test.js` holds the station to the part that bit: after a
drop the node must be holding no forwarding stream at all.

## v0.9.153 — carries webmail 1.18.4

No change to the modem. The version moves so a station can tell the bundle
landed.

## webmail v1.18.4 — the Drop button stops trying to be clever

Field (DW1IRF-5), on 1.18.3, with both versions checked on disk: "upgraded
to latest but the drop function button did not show up."

Three releases tried to show this button at exactly the right moment and
the operator has not found it once. The fault is the idea, not the timing.
It was shown only while the PAGE believed a session was running, and the
page learns that by polling the node. Between pressing a connect button and
the node admitting it is busy, after a refresh, on a second phone, or any
time a poll was missed, there was a session on the radio and no way out of
it on the screen -- and a session the page has not noticed is exactly when
an operator reaches for it.

So it is always on the bar now, and always works. Nothing to drop is not an
error worth hiding a control for: SARA FM holds the port shut either way,
which is right, because BPQ32 may be between connect attempts and letting it
straight back in would leave the session running after the operator asked
for it to stop. The watcher now changes only how it looks -- red while a
session is running, quiet otherwise -- and the confirmation says that
dropping with nothing connected costs twelve quiet seconds and no more.

It also moved. At phone width it had been the third item on a fourth row,
after the status line, the modem link and the session log: present, and
still not found. It now sits directly under the BBS and Gateway buttons,
next to the buttons that start what it stops.

## v0.9.152 — carries webmail 1.18.3

No change to the modem. The version moves so a station can tell whether the
bundle landed, and so the menu does not see an update as a step backwards.
What is new is the webmail below.

## webmail v1.18.3 — the Drop button works every time, not just once

Field (DW1IRF-5): "I tried the drop function but it only shows up on my
first message... on my second and third test it did not show up."

Dropping the link hid the button and then, eight seconds later, stopped
the session watcher. Both outlived the session they belonged to. A new
call started inside those eight seconds got its button taken away by the
previous drop's timer -- so the way out of a session was disabled by the
one before it, and the operator who most needed it, on the second and
third attempt, is exactly who did not have it.

Dropping now ends that session's watching once, there and then, the same
way every other end-of-session path does. The next session's watcher
brings the button back with nothing left over to take it away. The late
timer only clears the status line, and only if nothing has started since.

`tests/drop.test.js` drives the real page in a real browser through
drop, reconnect, drop, reconnect -- the fault was in how two timers from
different sessions overlapped, which reading the function could not show.
Put the old code back and it fails on "still offered 9s after the drop".

## v0.9.151 — dropping the link now actually ends the session

Field (DW1IRF-5), the first real use of the button: "I connected to the
4I1JKA-10 gateway, then without finishing the connection I clicked on
Drop the Link... a few connection exchanges will still continue until it
finishes the actual connection."

The button worked. What it did was not enough. Closing the KISS socket
for an instant is invisible to a session: BPQ32 is the side that dials
in, so it reconnects immediately and its AX.25 link carries on where it
left off. The node even went on reporting the session as running.

The port is now held shut for twelve seconds after a drop, which is past
BPQ32's connect retries (2 on a PAREDN station) times its retry timer, so
the link layer gives up and the session really ends. The modem keeps
running throughout and BPQ32 is let back in by itself afterwards.

Dropping while nothing is connected holds the port too -- BPQ32 may be
between attempts, and letting it straight back in would leave the session
running after the operator asked for it to stop.

The webmail says what happens rather than promising an instant stop:
frames already queued in the modem still go out. `test_drop_hold.py`
covers all four cases.

## v0.9.150 — an update that quietly went backwards

Field (DW1IRF-5): "I actually haven't tested v1.18.1 since after I
updated it still says v1.18.0."

Both copies on the station read 1.18.0: the installed one, and the one in
the unzipped bundle. A webmail unzipped straight into place had been
replaced by the older copy that came with the bundle, because the menu
installs from the folder it is running out of. Nothing said so. The
operator updated, saw the old number, and had no way to tell whether the
update had failed or never happened.

`sync_part` now compares versions before it copies, and asks before going
backwards:

    PAREDN Webmail on this station is NEWER than the one about to be
    installed.

        installed   1.18.1
        installing  1.18.0

    Go back to 1.18.0 anyway?

It asks rather than refuses, because going back is sometimes deliberate.
A normal update is never questioned.

Found while writing the test: it extracted only `sync_part` from the
menu, so the helpers the new check calls were missing and the guard was
silently skipped. A test that stubs out the thing that broke is not a
test of it.

## v0.9.149 — "update this station" now means the whole station

Field (DW1IRF-5), minutes after 0.9.148 shipped: "I updated to version
0.9.148 but my Webmail still have the old buttons."

Of course it did. The newer-version question asks "Update this station to
0.9.148 now?" and, on Yes, installed the modem and stopped. The webmail
sat in the unzipped bundle, unused, and the operator was expected to know
to go and install it separately.

Half an update is the worst kind, because nothing shows it. The menu's
version line reads the new number straight afterwards -- it reports the
modem -- so there is no sign at all that the other half is a release
behind. The only way to notice is to look at the page and recognise an
old button.

The handover now installs the webmail too, whenever the bundle carries a
newer one than the station has, and names both versions as it goes. When
the bundle's webmail is the same, nothing extra happens and the update
stays quick.

Checked by removing the new step and watching the test fail with exactly
the field's symptom: wanted 1.18.0, got 1.17.0.

## v0.9.148 — breaking off a connect that is going nowhere

Field (DW1IRF-5): "is there a way to add a stop or abort connecting
button... so right away if a user wants to stop a connection they stop it
and get to run a new connection without waiting."

There is no polite way. BPQ32's forwarding endpoint accepts StartForward
and nothing else, and the Disconnect in its web code belongs to the
browser terminal's own session. So the link has to be broken from
underneath it.

Of the ways to break it, the KISS socket is the gentlest.
`BpqBridge.drop_client()` closes the connection BPQ32 dials in on:
BPQ32 fails the session at once and reconnects a moment later, while the
modem keeps running -- the sound card, the levels and the sync are all
untouched. Stopping the modem would have lost all three. Injecting an
AX.25 DISC is not something this modem does, by design.

The operator's own question shaped it: "I am not sure how the Gateway or
BBS would respond and might take even longer." The far station is told
nothing -- it sees a link that stopped answering and times out on its own
schedule -- so the webmail says exactly that before it does it, rather
than letting the operator discover it. A client station does not retry by
itself (v0.9.147), so only the far end is left waiting.

New action `drop_link`; the webmail reaches it through the station
rather than the browser, which cannot cross ports.

## v0.9.147 — a client station no longer dials out on its own

Field (DW1IRF-5): "We need to go all manual on this."

Every station this installer built was given a BBS's forwarding
behaviour: forward on a timer, and send anything new within half a
minute. On a gateway that is right. On an operator's own station it is
not. It calls out while the operator is still writing, and a message the
CMS refuses is retried again and again through every gateway in the
script -- which is exactly what the field saw tonight, with the entry
also set to a 30-second interval.

The setup questions have asked which kind of station this is since
v0.9.117. Forwarding now follows that answer: a gateway or portable
station forwards automatically, an operator's own station waits until
someone presses Connect now.

A manual start still works with forwarding disabled -- LinBPQ's
StartForwarding says so in G8BPQ's own comment:

    if (ForwardingInfo->Enabled || BBSNumber)  // Menu Command overrides enable

Two tests of mine were wrong before this shipped: both counted
"Enabled = 0" as a substring, which also matches SMTPGatewayEnabled, so
a gateway looked misconfigured when it was not.

## v0.9.146 — the saved mixer is not the running mixer

Field (DW1IRF-5), after a hard power-off: the station came back and
stopped decoding pongs. The operator's own guess was right -- the capture
level had gone back to what was LAST SAVED, not what he had set.

The check for this only ever asked whether `/var/lib/alsa/asound.state`
existed. It did, so it passed, while the level inside it was the old one.
Existing is not the same as current, and the difference is a station that
looks fine until the power blinks.

The self-test now reads the capture level ALSA will restore and compares
it with the one in use:

    [!!] the capture level you are running is not the one that was saved
         -- a power cut brings the saved one back
         save what you are running now: sudo alsactl store

Both sides are read as ALSA's raw number, the only figure the two sources
share; comparing amixer's percentage against the state file's raw value
would have reported every healthy station as broken.

Two faults caught by the tests before this shipped: the first version
compared those two different units, and the second read the level out of
"Limits: Capture 0 - 32" instead of the channel line, which would have
made every station report 0.

## v0.9.145 — "Rejoin Wi-Fi" was fighting the watchdog

Field (DW1IRF-5), the first real use of the field Wi-Fi: "I was able to
go to Field Wi-Fi then rejoin normal Wifi, but that did not work and I am
still connected to the hotspot."

It worked exactly as built, which was the problem. Rejoin dropped the
hotspot and asked the radio to connect. The watcher runs every thirty
seconds; it woke during the gap, before NetworkManager had joined
anything, saw no network, and put the hotspot back -- doing precisely its
job. From the operator's side the menu item simply did nothing.

Rejoin now holds the watcher off BEFORE the radio changes hands, waits up
to 45 seconds for a real network, and only lets the watcher go once there
is one. It names the network it joined and the address the station is now
on, so the operator knows where to reconnect.

If no known network turns up, it says so and leaves the watcher OFF
rather than flipping back to the hotspot, so an operator who is standing
somewhere with no Wi-Fi can keep working instead of being bounced.

Found by the test, not the field: the first version of this fix asked
nmcli two separate questions and could count the hotspot itself as a
network joined. It asks once now.

## v0.9.144 — a menu that says it is starting

Field (DW1IRF-5, over SSH from cmd.exe): "I typed paredn but nothing is
happening, just a cursor blinking". The menu was running the whole time
-- and it was asking whether to install a newer version. The window had
simply not drawn yet, so there was a question on the screen that could
not be seen and could only have been answered blind.

Silence is indistinguishable from a hung command, so the natural response
is to run it again, and now two menus are reading the same keyboard.

One line now prints before anything slow happens:

    PAREDN station menu -- starting...

It is a small thing, but a blank screen is how an operator decides the
software is broken.

## v0.9.143 — SO_REUSEADDR does not mean the same thing on Windows

Found by the Windows build refusing to build (DW1IRF): two tests failed
there that pass on Linux, and behind them was a real fault the Linux
machine cannot see.

The KISS listener set `SO_REUSEADDR`. On Linux that only relaxes the
TIME_WAIT case, and a second bind to a port in use still fails -- which
is what v0.9.108's bind-wait relies on. On **Windows** the same option
lets a second socket bind a port that is ALREADY IN USE and take it. Two
copies of SARA FM, or one left running, would each believe they held the
KISS port, and a BPQ32 connecting could land on either. No error is
raised anywhere; the frames simply go to the wrong one.

Windows' option for "this port is mine" is `SO_EXCLUSIVEADDRUSE`, which
exists on no other platform. `hold_port_exclusively()` now picks by what
the platform actually offers.

The test failed for the same reason: it HELD the port with
`SO_REUSEADDR`, which on Windows invites exactly the theft being tested
against, so the bind under test succeeded at once, waited 0.0 s, and both
checks failed. It now holds the port the way the bridge does.

A third check covers the option itself, since that is the only part of
this visible on a Linux machine.

## v0.9.142 — a menu item that did nothing and said "Finished"

Field (DW1IRF-5), on the Field Wi-Fi set-up item: "it doesn't say
anything after going through it, as if nothing happened". Nothing did.

`run_visible` takes a HEADING and then the command to run. All four Field
Wi-Fi items passed the command AS the heading, leaving nothing after the
shift -- so the menu printed a banner, ran an empty command, got exit 0,
and reported "Finished." The hotspot was never installed, and the menu
said it had been.

That is the worst fault of the evening: not a thing that broke, but a
thing that claimed success while doing nothing, in code shipped an hour
before. All four fixed, and the test suite now lints every `run_visible`
and `run_quiet` call in the menu for the same mistake -- checked by
putting the original bug back and watching it caught.

"Become the Wi-Fi now" also asks first, since it cuts off whoever is
using SSH over that radio, and says how to get back in.

## v0.9.141 — the versions, on the menu

Checking what a station is running meant quitting the menu and typing two
commands -- and after an update that is the first thing anyone wants to
know. The main menu now carries it:

    Station: K6IRF -- installed.
    modem 0.9.141 | webmail 1.16.3

The modem's version is asked of the RUNNING process, not read off the
disk, because tonight's whole episode was a disk that said one thing and
a process doing another. When they disagree the menu says so outright:

    modem 0.9.137 running, 0.9.141 on disk -- restart it

If the modem is not answering, it falls back to the disk rather than
showing nothing.

## v0.9.140 — "Yes" now means yes

Field (DW1IRF-5): three releases in a row were unzipped, the newer-version
question was answered Yes, and the station stayed on 0.9.137 every time.
Nothing was broken -- the question only ever offered to switch to the
newer MENU, and did exactly that. But an operator reading "Switch to the
newer menu?" and pressing Yes means "yes, update me", and what they got
was an identical-looking menu and an unchanged station. The only sign was
a version number checked by hand afterwards, which is how it survived
three rounds.

The question now says what it does -- "Update this station to 0.9.140
now?" -- and Yes hands over and runs the install.

Driven end to end in the tests, with a fake bundle and a fake installer,
checking the install actually ran, ran from the station's own folder, and
left the new version there.

## v0.9.139 — a dialog that hid its own reasoning

Field (DW1IRF-5), a screenshot of the new hand-over question:

    Everything this menu installs, it installs from its own folder -- so
                        <Yes>              <No>

and that was all of it. The message is nine lines; the box was a fixed
twelve rows, and whiptail spends about six of those on its border, title
and buttons -- so six lines showed and three did not. The three lost were
the ones saying what happens if you answer No.

Both boxes now take their height from what is in them, clamped to the
terminal. A dialog that cuts off its own explanation is worse than no
dialog: it asks for a decision and hides the reason for it.

## v0.9.138 — one word for the menu

`bash ~/sara-fm/pi/paredn-menu.sh` is a lot to remember, and more to
retype on a phone over SSH. An operator who cannot find the menu cannot
fix anything else either, so the installer now puts a `paredn` command on
the path. Type it from anywhere.

Also: the installer told every run to reboot. On a first install that is
right -- the audio, serial and GPIO groups only take effect on a new
login. On an update it is wrong, and a little alarming, because the
service has just been restarted onto the new files a few lines earlier.
Telling an operator to reboot a working station for no reason is how one
goes off the air at a bad moment. An update now says it restarted and
that no reboot is needed; a first install still asks for one.

## v0.9.137 — a virtual environment cannot be moved

Field (DW1IRF-5), one minute after the 0.9.136 fix went in:

    venv/bin/pip: cannot execute: required file not found

and the installer stopped dead. The relocation added in 0.9.135 copied
the whole folder, virtual environment included. A venv is not
relocatable: `bin/pip` is a script whose first line is the ABSOLUTE path
of the python that built it. The copy works fine until the folder it came
from is deleted -- so this was a time bomb set by the move and detonated
by the cleanup that followed it.

Re-running `python3 -m venv` over the top does NOT repair it: ensurepip
sees a pip already there and leaves the shebang alone. Verified, not
assumed -- an earlier check of mine called a copied venv safe because it
tested `bin/python`, which is a symlink and works anywhere. Testing the
thing that works rather than the thing that breaks is how this got
through.

Both ends fixed:

- The menu no longer copies `venv`, `node_modules` or `__pycache__` when
  it moves a part. All three are rebuilt where they belong.
- `install_pi.sh` checks the environment actually runs, rebuilds it from
  scratch when it does not, and installs through `python -m pip` rather
  than the pip script, which has no absolute path in it.

## v0.9.136 — the update that left the old modem running

Field (DW1IRF-5), found by checking rather than trusting: after a clean
update every check said it had worked — the files on disk were 0.9.135,
the systemd unit pointed at `~/sara-fm`, the services were active — and
the modem's own page still said 0.9.134. The running process had been
started the night before and was never replaced.

`install_pi.sh` enabled the service but never restarted it. On a first
install that is correct: the user reboots next, for the group
permissions. On an update it meant the new files sat on disk unused, and
the process went on running out of the previous folder — which, with the
relocation fix in 0.9.135, was the folder the operator had just been
told was safe to delete. Delete it and the station would have died at
the next restart.

It now restarts the service when it finds one already running, confirms
it came back, and prints what systemd says if it did not.

`install_linbpq.sh` has the same gap and deliberately keeps it: restarting
the node drops every connected station and interrupts a forwarding session
in progress, which is not an installer's decision to make on a live node.
It now says so, instead of letting the operator assume the new binary is
in use.

## v0.9.135 — the station can be its own Wi-Fi, and updates stop lying

**Updating from the installed menu did nothing, and said it worked.**
Everything the menu installs, it installs from the copy it is running out
of. Unzip a new bundle, then run the menu you are used to --
`~/sara-fm/pi/paredn-menu.sh`, the installed one -- and "Install or update
one part" puts the version you already have back over itself. The install
log scrolls past looking exactly like a successful update.

The menu now looks for an unzipped bundle newer than itself and says so
before the main menu, offering to hand over:

        this menu   0.9.134   (/home/dw1irf/sara-fm)
        unzipped    0.9.135   (/home/dw1irf/paredn-station/sara-fm)

Versions compare numerically, not alphabetically -- 0.9.9 is older than
0.9.135, and a plain string compare gets that backwards.

**And updating one part put it in the wrong place.** A station's parts
live at `~/sara-fm` and `~/paredn-webmail`, and both services are set up
to run from wherever their installer was started. The bundle's install.sh
copies the parts there first; "Install or update one part" did not. So
updating the modem from a freshly unzipped bundle pointed
`sara-fm.service` at `~/paredn-station/sara-fm` -- the folder the install
guide calls disposable -- while `~/sara-fm` stayed on the old version.
Delete the unzip folder afterwards, as the guide says you may, and the
station stops. The menu now copies the part to where it lives and
installs from there, leaving the venv, settings and address book alone.


In the field there is no router, and a phone that cannot reach the Pi
cannot send mail. A station that finds none of its known Wi-Fi networks
in range now becomes an access point of its own, and phones join that:

    network   PAREDN-<CALLSIGN>
    address   http://10.42.0.1:3000/     the mail page
              http://10.42.0.1:8090/     the modem
              http://10.42.0.1:8080/     the node dashboard

Those addresses are fixed — NetworkManager's shared mode always puts the
Pi on 10.42.0.1 and runs DHCP there — so they are worth writing on the
box.

**The design, and why.** A Pi 4 has one Wi-Fi radio, so it is either
joining a network or being one. While it is being an access point it
cannot scan, so there is no way to notice the home network is back
without dropping the access point and throwing every connected phone
off. In the field that is the wrong trade, so once a station becomes an
access point it stays one until it is rebooted or the operator chooses
"Rejoin Wi-Fi" from the menu. A station that would rather check anyway
can set `HOTSPOT_RECHECK_MIN` and accept the outage.

At home nothing changes: the known network is there, so the fallback
never fires. Ethernet counts as connected too — a station on a cable has
no need to take over its radio.

New: `pi/install_hotspot.sh`, `pi/hotspot-watch.sh`, a Field Wi-Fi menu
item (set up, become the Wi-Fi now, rejoin, turn off), two setup
questions, a self-test section, and `pi/tests/test-hotspot.sh` — 13
checks against a stubbed nmcli, since there is no Wi-Fi radio on the
machine this was written on. What is tested is the decision, not the
driver: the first run on real hardware is still the real test.

## v0.9.134 — a gateway list that calls a station that does not exist

Field (DW1IRF-5): the RMS entry's connect script ended

    ELSE
    PAUSE 5
    C 1 RMS

RMS is the name of the forwarding *entry*, not of a station. There is
nothing on the air called RMS, so that line is a connect attempt that can
only fail — and being last in the script, it is the one the cycle ends on.

Two changes:

- The generator now accepts only callsigns with an SSID in `RMS_GATEWAYS`.
  `RMS`, `CMS`, `TELNET` and a bare callsign with no SSID are dropped, and
  if that leaves nothing, no RMS entry is written at all rather than one
  with an empty script.
- The self-test reads the RMS connect script on an existing station and
  names any line that calls something which cannot answer, with what to
  delete.

The setup wizard's own example for Forwarding partners used to end
`RMS:Check Email`, which reads as an instruction to put RMS in the list.
That example now shows two BBS callsigns, and the gateway question says
plainly not to type RMS there.

Note that this helps a *new* station. `apply_configs` deliberately leaves
an existing `linmail.cfg` alone -- LinBPQ owns that file and rewrites it as
it runs -- so a station that already has `C 1 RMS` in its script keeps it
until someone deletes the line in Mail Mgmt > Forwarding. The self-test
now says so by name.

The RMS *entry itself* is still written, and still needed: without it
email has no way off the station at all (v0.9.120).

## v0.9.133 — mail to your own callsign went nowhere

DW1IRF-5. A message sent from DW1IRF's Winlink Express to K6IRF came down
from the CMS perfectly:

    FS Y
    Uncompressing Message Comp Len 194 Msg Len 288 CRC 655a
    B2 Msg To: K6IRF
    Msg 22 Routing Trace To K6IRF Via
    Routing Trace TO K6IRF Matches BBS K6IRF
    Message matches this BBS and ForwardToMe not set - not queuing message

It was received, checked and stored as Msg 22 -- and then sat in the message
base addressed to the BBS rather than to the operator, who never saw it.

On a PAREDN station the BBS name IS the operator's callsign, so every message
anyone sends to this operator is, to BPQ, a message to the BBS itself. BPQ
re-addresses those to the sysop only when `SendBBStoSYSOPCall` is set
(BBSUtilities.c ~11681):

    if (SendBBStoSYSOPCall)
        if (_stricmp(FullTo, BBSName) == 0)
            strcpy(Msg->to, SYSOPCall);

We were writing **0**. Not omitting it -- writing zero, deliberately, which
is worse. Both that and `SendSYStoSYSOPCall` are now 1 (`BBS_MSGS_TO_SYSOP`
and `SYS_MSGS_TO_SYSOP` to change them), verified by reading the generated
file back with libconfig itself.

Two things I got wrong on the way, recorded so the next person does not
repeat them:

- I first blamed our own `F_BBS` flag on the operator record. LinBPQ forces
  that bit onto the record named after the station at every start (LinBPQ.c
  ~1688), so it was never ours to cause or to fix. The operator record no
  longer sets `F_BBS` or a BBS number, but that is tidiness, not a fix, and
  the comment in the generator now says so.
- I wrote the explanation into `linmail.cfg` using `;` comments. That file is
  libconfig, where `;` is a syntax error -- the exact mirror of v0.9.131,
  where I put a `#` comment into bpq32.cfg, where `;` is the comment
  character. There is now a test for each.

## v0.9.132 — FBBPORT, so the mail page can watch a session live

PAREDN Webmail 1.16.0 reads BPQ's monitor stream rather than tailing a log
LinBPQ flushes every thirty seconds. That handshake (BPQTermTCP) is only
accepted on the **FBB port**: the telnet port's own login discards anything
sent with the password, so the request is never seen there.

`FBBPORT` was already written as 8011; it is now `NODE_FBB_PORT` so a station
can move it, with a note in bpq32.cfg saying what depends on it, and the test
suite fails if it is ever dropped.

## v0.9.131 — the field list, after the first collect worked

Four things asked for by DW1IRF-5 once mail was moving, each checked against
LinBPQ's source rather than assumed.

**Connect retries 5 -> 2.** A connect request takes about 1.5 s on a SARA FM
link and FRACK is 12 s, so five tries is a minute of calling a station that is
not there with the channel busy throughout. `AX25_RETRIES` changes it.

**The forwarding records carry their flags.** 16 was `F_BBS` alone -- enough
to keep the entry and nothing more. Each partner now gets `F_BBS | F_Expert |
F_EMAIL | F_Temp_B2_BBS` (69652), and the operator gains `F_Expert` (86036),
decoded from a generated file the way LinBPQ parses it.

**The CMS password reaches the RMS record.** For the `;PR:` login BPQ tries
`conn->UserPointer->CMSPass` first, then that record's plain password, and
only then looks up the connecting callsign (BBSUtilities.c ~8865). A station
built before this authenticated on the last fallback alone.

**The mail page is told where LinBPQ's logs are** (`LINBPQ_DIR` in the
webmail config), for PAREDN Webmail 1.15.0's live session log.

One of my own mistakes, caught by the test suite rather than in the field:
the retry comment was first written with `#`, which is not a comment in
bpq32.cfg. There is now a check that fails if any `#` appears in a generated
bpq32.cfg at all.

## v0.9.130 — every station built by this installer refused all incoming mail

DW1IRF-5, from LinBPQ's own BBS log, after the radio, the gateway, the
forwarding flags and the Winlink account had each been cleared of blame:

    <RMS  ;PM: K6IRF 5NYZVFKO3BOE 196 DW1IRF@winlink.org TEST EMAIL MESSAGE A
    <RMS  ;PM: K6IRF B9KI3HTPB1G3 794 w1aw@example.com     TEST EMAIL MESSAGE B
    <RMS  FC EM 5NYZVFKO3BOE 252 196 0
    ?RMS  Message Rejected by Size Limit
    <RMS  FC EM B9KI3HTPB1G3 1001 794 0
    ?RMS  Message Rejected by Size Limit
    >RMS  FS --

The mail was there, it was offered, and the station said no to both. 252 and
1001 bytes.

`MaxRXSize` was never written to the generated `linmail.cfg`. LinBPQ reads it
with `GetIntValue`, which returns **0** for a key that is not in the file, and
`FBBHeader->Size > MaxRXSize` is then true for every message there has ever
been. Only `MaxAge` is guarded (`if (MaxAge == 0) MaxAge = 30`); `MaxRXSize`,
`MaxTXSize`, `BidLifetime`, `UserLifetime` and `LogLifetime` are not.

So this was not DW1IRF-5's fault, or Winlink's: every station this installer
has ever built silently refused all inbound mail, and outbound worked
perfectly, which is the worst possible shape for a fault to have.

Now written, with the reasoning in the file itself:

    MaxRXSize    = MAX_MSG_BYTES (default 200000)
    MaxTXSize    = MAX_MSG_BYTES
    MaxAge       = 60      BidLifetime = 60
    UserLifetime = 180     LogLifetime = 30

Verified by parsing the generated file with libconfig itself -- the same
library LinBPQ uses -- which reads `MaxRXSize = 200000` where it previously
found nothing, and by loading it into a real LinBPQ 6.0.26.1 with all
forwarding entries intact.

The lesson is the same one as v0.9.128's: the generator writes a config whose
defaults are not what a missing key means. Everything LinBPQ reads with a
zero default now gets written explicitly, and the test suite checks it.

## v0.9.129 — a station that could send mail but never fetch it

DW1IRF-5: "I am not getting email / messages using the Gateway -10 dropdown."
The SARA FM log showed the opposite of a radio fault -- clean sessions to
DX1FLR-10 and DV1UK-10 at S/N +20 to +25 dB, a test email handed over intact
(`B2 message ... 249 bytes in 1 blocks, checksum OK`) and a tidy disconnect.
Sending worked. Receiving never happened.

The generated RMS forwarding entry said:

    FWDNewImmediately = 1;      <- dial when something is queued
    RequestReverse    = 0;      <- never dial when nothing is
    RevFWDInterval    = 0;
    FWDTimes          = "";

So the station called the gateway only when it had something to send. Mail
waiting at the CMS stayed there until the operator happened to send
something -- and a client station's traffic is mostly inbound, which made
this exactly the wrong way round.

- **The RMS entry now polls**: `RequestReverse = 1`, every `RMS_POLL_MINUTES`
  (default 30).
- **The home BBS polls too**, every `BBS_POLL_MINUTES` (default 60), for
  packet mail. Only the home BBS: calling all six partners on a timer would
  put a client station on the air several times an hour for mail its home BBS
  already holds.
- **Minutes are converted to seconds**, because `RevFWDInterval` is compared
  against `time(NULL)` (BBSUtilities.c ~9489). A plain `30` there means every
  thirty seconds, which would sit on the channel; the setting is asked for in
  minutes so nobody has to know that.

Verified by generating a station's `linmail.cfg` and loading it into a real
LinBPQ 6.0.26.1: RMS 1800s, home BBS 3600s, other partners 0, and all five
entries still present after the load -- the same check that caught v0.9.120's
dropped RMS entry.

## v0.9.128 — the station now measures its own input, instead of being told a number

DW1IRF-5, after a reinstall: transmitted perfectly, DX1FLR heard every ping
and answered, and nothing decoded for two hours. The receiver reported 218
candidates turned away as `low_preamble_snr`. Mixer settings all looked
reasonable. `arecord -V` with the squelch open finally gave the number that
mattered: **99%** of full scale on hiss alone. The input was clipping, so
every preamble arrived squared off, and the station looked stone deaf.

AGC off was not the whole answer: `Mic` sat at its maximum (+23 dB), so
turning AGC off simply moved the gain from one stage to the other. Dropping
`Mic` to ~30% -- hiss at 10-15%, signals at 25-40% -- fixed it at once.

What made this expensive is that the project had recorded a **number** and
not a **method**: `docs/RASPBERRY_PI.md` said "`Mic` ... around 70-80% to
start", which on this interface is deep into clipping, and the self-test
checked whether AGC was switched on while never looking at what was actually
arriving. So nothing in the station could say "your input is pinned", and the
same fault had been diagnosed from first principles once before.

- **The self-test records two seconds and reports the peak**: clipping at 90%
  or more is a failure, 40% or more a warning, 1% or less a note that says a
  closed squelch reads this way too. Every message names the command that
  changes it. It says "the modem is using the card" rather than guessing when
  the device is busy, and stays silent where `arecord` or `python3` is absent.
- **The menu's sound-card item** measures after setting AGC and PCM, and says
  what the number means instead of leaving it to be discovered on the air.
- **The Pi guide** now teaches measuring with `arecord -V` and gives 30% as a
  starting point with the warning that interfaces differ, rather than a
  confident 70-80%.

A check that tells a volunteer to change a working radio, and a document that
gives a number for a thing that must be measured, are both worse than
nothing. Both are fixed.

## v0.9.127 — record what the station hears, from the phone

DW1IRF-5, after a reinstall: pongs audible on the radio, 0 frames decoded in
half an hour, 218 candidates turned away as low_preamble_snr. Level, gain
and mixer settings all checked and all plausible. The question that would
settle it -- is a decodable frame actually in the audio? -- had no way to be
asked, because recording the receive stream has been on the desktop's Logs
menu since v0.9.47 and a headless Pi has no menu.

The Log tab now has **Record received audio** beside Save report: 60 s of
what the modem hears, written as a 48 kHz mono WAV next to the logs and
offered at `/recording` as a download. The note under the button counts the
seconds down while it records, then turns into the link. Pressing it while
the modem is stopped says so rather than appearing to work.

The file can be decoded offline, which answers in one step what a week of
level-twiddling might not: whether the frames are arriving and being
rejected, or never arriving at all.

## v0.9.126 — the RX meter was blind to real signals

Field (DW1IRF-5): "with actual sound from a Pong the rx level doesn't move
at all, only when a loud noise like the squelch down does the rx level
work". Exactly right, and it is the browser's meter, not the radio.

The page polls `/api/state` every 350 ms while the modem runs, and the
snapshot reported the needle's value **at that instant**. A pong is a burst
of a few hundred milliseconds, so it usually fell between two polls and the
bar never moved. Open-squelch hiss is continuous, so it registered every
time — which is why the meter looked alive for noise and dead for signal.
The desktop window never showed this: its needle is driven at 15 frames a
second from the same queue.

The modem now keeps the last `RX_PEAK_HOLD_S` (3 s) of levels as it updates
the meter, and the snapshot reports the loudest of them alongside the live
value. The bar follows the peak; the caption reads
`-14 dBFS peak (-55 now)` when the two differ by 2 dB or more, and plain
`-14 dBFS now` when they agree. The green band still means in-target, and
the peak ages out after three seconds rather than latching.

This is what made setting receive levels on a quiet channel impossible: the
only way to see a number was to open the squelch, which measures hiss rather
than the signal. Now a single pong leaves a readable peak for three seconds.

## v0.9.125 — a box the volunteer could not get out of

First use of the menu's **Fix the sound card** on DW1IRF-5: the result
appeared in a whiptail textbox, Enter did nothing however many times it was
pressed, and the station looked hung. Esc closed it. The work itself had
already succeeded -- AGC off, PCM 100%, mixer saved -- so the only damage
was to confidence, which for a volunteer is most of it.

whiptail's textbox does not reliably activate its own OK button on every
terminal. Its msgbox does. So `ui_text` now measures what it is about to
show: 16 lines or fewer and no line over 72 characters goes in a msgbox,
which always closes on Enter, and anything longer stays a scrolling textbox
with `press Esc to close` in the title bar, where it cannot scroll out of
sight. The sound-card summary, the services status and most results fit the
first case; the self-test and the logs are the second.

`PAREDN_PLAIN=1` remains the way out of dialogs altogether, and is worth
knowing for anyone whose terminal draws them badly.

Not reproducible here -- this sandbox cannot drive whiptail at all, where a
msgbox, a yesno and a textbox fail identically -- so this rests on what the
station reported: Enter did nothing, Esc worked.

## v0.9.124 — one apostrophe made a good install report failure

First run of the new menu on DW1IRF-5 stopped at stage one: `SARA FM's
installer stopped`. It had not. The modem was installed and enabled.

`install_pi.sh` ended its closing message with, inside a heredoc:

    http://${IP:-<this-pi's-address>}:$PORT/

The apostrophe in `this-pi's-address` opens a single quote **inside** the
braces, and bash cannot find the closing `}`. So it printed
`bad substitution`, emitted the whole message raw (`${IP:-...}` and `$PORT`
unexpanded, which is what the volunteer sees), and `cat` exited **1**. That
was the installer's last command, so the installer exited 1 too.

Nothing noticed for as long as nobody checked: run by hand, the exit code
went nowhere. The bundle and the menu both check it, so the first thing the
menu ever did was abandon a successful install.

Fixed by working the address out before the message rather than inside it,
and the stale closing advice (`install_linbpq.sh YOURCALL`, then a doc) now
points at the menu.

Two new tests, because either alone would have missed this: no apostrophe
inside a `${VAR:-default}` in any installer, and `install_pi.sh`'s closing
message is actually run — it must exit 0 and leave no `${` in what it
prints. Checked against a deliberately reintroduced copy of the bug to be
sure the check can fail.

## v0.9.123 — a menu, so a volunteer never has to remember a command

Asked for after the DW1IRF-5 reinstall, on the model of AllStarLink's menu:
the commands are fine once you know them, and an obstacle before that.

`pi/paredn-menu.sh` is one list with everything a station needs on it:

- **Install everything** — the whole station, start to finish. In a bundle it
  runs the bundle's own installer; on its own it runs the four parts in the
  order that matters, asking for the callsign if there is none saved.
- **Install or update one part** — SARA FM, LinBPQ or the webmail, each
  marked `(installed)` when it is, for updating a station that already works.
- **Station settings** — the setup questions.
- **Check the station over** — the self-test, in a scrollable box.
- **Fix the sound card** — AGC off, PCM unpadded, mixer saved. It finds the
  USB card itself and runs the commands rather than printing them at you.
  Named for what the self-test complains about, since that is what the
  volunteer is holding when they come looking.
- **Services and logs** — status, a restart in the right order (modem, five
  seconds, node, mail), and the last 200 lines of any of the three logs.
- **Backup and restore** — the small backup, and putting it back.
- **Where to open the station's pages** — the three addresses with this Pi's
  own IP filled in.

It uses whiptail, which is already on Raspberry Pi OS, and falls back to a
numbered list when it is absent; `PAREDN_PLAIN=1` forces the list, for a
terminal that draws boxes badly or a session being pasted into a report.
Long jobs run in plain sight with the screen cleared rather than behind a
progress bar, because when an install stops, what it printed is the only
thing that explains why. It refuses to run as root, since every part of it
asks for sudo itself.

The bundle gains `menu.sh` as its front door, and the LinBPQ and webmail
installers now end by mentioning the menu as the easier way on.

## v0.9.122 — a station that answered every question and still had no callsign

Found on DW1IRF-5's reinstall, at the end of the wizard: the self-test
reported `no callsign set`, no `linmail.cfg`, and neither `sara-fm` nor
`linbpq` running, after every question had been answered.

The answers were in `/etc/paredn/station.conf`. Nothing could read them.
`/etc/paredn` has to be created with sudo, so the file was owned by root at
mode 0600. `conf_set` writes it fine — it falls back to `sudo cp` — but
`conf_load` read it with a plain redirect, which failed with
`Permission denied` on a line nobody sees, and then **returned 0 with an
empty table**. Every later `conf_get` handed back its default, so the
callsign the volunteer had just typed read as empty, `apply_configs` said
"No callsign yet -- nothing to write", and no config was ever generated.

Three changes:

- `conf_init` hands the directory to the station user when it had to make it
  with sudo, and `conf_protect` now always chowns the file to the real user
  (`SUDO_USER` when under sudo, otherwise the invoking user) rather than only
  under sudo. So the file belongs to whoever answers the questions.
- `conf_load` no longer fails quietly. An unreadable file is first repaired
  by `conf_protect`; if that is not possible it is read through `sudo cat`,
  and only if that is unavailable does it print
  `cannot read ... -- settings will look empty` and return non-zero.
- The self-test checks readability before it checks the callsign, so this
  states itself in plain words instead of looking like an unanswered wizard.

Verified by reproducing it: a root-owned 0600 conf read as an ordinary user
gives `CALLSIGN=[]` on 0.9.121 and `CALLSIGN=[DW1IRF]` with the fix, with the
file's ownership repaired in passing.

## v0.9.121 — the installer told volunteers to edit a file the wizard writes

First volunteer-style install, run by Lot on his own Pi. `install_linbpq.sh`
finished by saying "Edit bpq32.cfg -- every CHANGEME", which was true before
paredn-setup existed and is wrong now: the wizard generates that file, and
anything typed into it by hand is overwritten the first time setup runs.
Someone following the installer rather than the guide would have hand-edited
a config, watched their work vanish, and had no idea why.

It now says what it actually means -- LinBPQ is installed, not configured;
do not edit it; run the webmail installer and then paredn-setup -- with the
real paths filled in. The hand-configuration route is still there for anyone
who wants it, with the warning that a forwarding entry needs a user record of
the same name or LinBPQ drops it.

## v0.9.120 — the forwarding entries LinBPQ was dropping

Setting up a volunteer's Pi before a wider rollout turned up two faults in
what `paredn-setup` writes. Both were invisible in the config file and both
left a station unable to forward mail.

**The RMS entry was never loaded.** A fresh station got a correct `RMS`
forwarding entry in `linmail.cfg`, and LinBPQ threw it away on startup. Mail
Mgmt > Forwarding listed the BBS partners and no RMS. The reason: LinBPQ
keeps a forwarding entry only while a user record of the same name exists and
is marked as a BBS, and nothing was writing that record. So every station
built from 0.9.118 or 0.9.119 had an RMS entry on disk that the node did not
have in memory, and email had no way out by radio until someone noticed and
added the record by hand. The generator now writes it, with its own BBS
number — two records sharing a number is the other way an entry vanishes.

**The forwarding partners never reached the node.** `FORWARD_PARTNERS` from
setup went only to the webmail, as the labels on its Connect now buttons. A
volunteer answered "DV1UK-4:Packet mail", and the node had no DV1UK entry to
call. Each partner now gets both halves: a user record marking it a BBS, and
a forwarding entry whose connect script dials the SSID given, carrying this
station's area in `ATCalls` so a bulletin to `ALL@PHL` queues to it.

Also: a partner's flags were going to be 262160, which is `F_BBS` plus
`F_NOBULLS` — and `F_NOBULLS` on a record refuses an `SB` command from that
station. BBS forwarding sends bulletins with `SB`, so a partner carrying that
flag could not have forwarded a bulletin to us. It is 16 now, `F_BBS` alone.
Nothing in the field had it, because partner records were never written.

The self-test now checks what the node will actually keep: every forwarding
entry is matched against the user records, and one without its record is
reported by name rather than looking fine on disk. 81 checks in the setup
suite, up from 62; the offline suite's 962 still pass.

## v0.9.119 — a station that is not a Raspberry Pi

DV1UK asked whether the station would run on a Dell Wyse 3040. It will, and
the installer now knows how.

The modem and the webmail never cared about the processor — Python and Node
run anywhere. LinBPQ is the part that does. G8BPQ builds for ARM, 32-bit x86
and 64-bit x86, and the installer was hardwired to fetch the Pi one, which
downloads perfectly happily onto a PC and then will not execute.

`install_linbpq.sh` now reads `uname -m` and picks: `pilinbpq` on ARM,
`linbpq64` on x86_64, `linbpq` on i386. It also **runs what it downloaded**
(`linbpq -v`) before believing it, because a binary for the wrong machine
arrives looking like a success.

### Building from source, when there is no binary that runs

Offered as the fallback (`BUILD_FROM_SOURCE=1` to skip the question).
Verified by building LinBPQ 6.0.26.1 on x86_64, which turned up two things
G8BPQ's instructions do not mention:

- **`libbacktrace-dev` does not exist** in current Debian or Ubuntu. GCC ships
  `libbacktrace.a` inside its own directory, so the build is pointed there.
- **The `nomqtt` target still links `-lbacktrace`**, so that workaround is
  needed even when building without MQTT. MQTT is dropped regardless: a
  station has no use for it and it is one less package.

The result is stripped from 5.5 MB to about a quarter of that, the 300 MB
build tree is deleted, and the script says how to reclaim the ~500 MB of
build tools — all of which matters on a machine whose 8 GB of storage is
soldered on.

### Disk and logs, in the self-test

A Pi has a card you can swap. A thin client has eMMC soldered to the board,
and a station writes logs every minute of every day: filling that disk stops
the node and wearing it out ends the machine. The self-test now reports free
space, whether the system log has a size cap at all (it does not, by default,
and will grow to a tenth of the disk), and how large LinBPQ's own logs have
become — each with the command to fix it.

Nothing here changes how a Pi installs; `aarch64` takes the same path it
always did.

## v0.9.118 — the mailbox settings nobody can guess

A station can pass every check in 0.9.117 and still be unable to send a
single email. The reason is not in `bpq32.cfg` at all: it is in LinBPQ's
Mail Management pages, where two things have to be right. The operator
needs a user record — without it there is no login and no way to send — and
there has to be a forwarding entry whose connect script says how email
leaves by radio. Neither has a default worth having, and a volunteer looking
at those pages for the first time has no way to tell which of the forty-odd
boxes matter.

So `paredn-setup` now asks five more questions (your name, your town, the
hierarchical route for your area, your home BBS, and the RMS gateways that
carry your email out) and writes `linmail.cfg` from the answers: the
operator record with the right flags, and one RMS entry whose script tries
each gateway in turn five seconds apart —

    C 1 DV1UK-10
    ELSE
    PAUSE 5
    C 1 DX1FLR-10

**Only ever on a fresh install.** LinBPQ owns `linmail.cfg` and rewrites it
from memory as it runs, so a file written under a running node is lost, and
regenerating it would destroy whatever the operator had since set by hand.
If the file exists, setup leaves it alone and says so. On a fresh station it
stops LinBPQ, writes, and starts it again.

The flag values (86032 for the station's own operator, 262160 for a plain
BBS partner) are copied from a known-good station rather than reconstructed
from the bitfield. Guessing at a bitfield nobody has documented is how you
produce a file that loads cleanly and behaves wrongly.

### `linmail.cfg` holds your Winlink password in clear

It does, and LinBPQ ships it `-rw-rw-r--`, which means every account on the
machine can read it. That is worth knowing whether or not you use any of
the above. Setup now chmods both configs to 600, and the self-test fails on
a mail config that anyone else can read.

Four new checks in `paredn-selftest`, under **Mail settings**: the file's
permissions, whether the operator has a user record at all, whether the RMS
entry has a connect script, and whether the H-Route is still a US default
(a note, not a failure — it is a strong hint the station was set up from
someone else's file).

### The shell side gets tests too

    bash pi/tests/test-paredn.sh      52 passed, 0 failed

The Python has had `test_offline.py` since the beginning; the setup scripts
have been verified by hand every release, which is exactly the habit that
cost a week on the webmail send bug. These cover the answers file (including
that a config file still cannot run commands, and that `conf_show` never
prints a password), all three generated `bpq32.cfg` profiles, the full set
of main-section parameters LinBPQ demands, the generated `linmail.cfg`, that
`gen_write` refuses an empty write rather than blanking a working config,
and the four new mail checks in both directions — a good station and a
deliberately broken one.

## v0.9.117 — paredn-setup: one command, three station profiles

    bash pi/paredn-setup.sh

First run asks the questions; after that the same command opens a menu, so
changing the radio later does not mean reinstalling anything. The answers
go in `/etc/paredn/station.conf` and every component config is generated
from them -- `bpq32.cfg` is no longer edited by hand, and the callsign is
asked once instead of three times.

**The first question is the only hard one: what is this station for?**
Most volunteers are not running infrastructure, and should not be asked to
configure it.

- **Go-kit / client** -- their own mailbox, out to the network's gateways.
  Advertises nothing: `QUALITY=0`, `HIDENODES=1`, `NODESINTERVAL=0`, no
  chat server, sysop login from this Pi only. The SSIDs are derived from
  the one callsign (mailbox `-4`, node `-7`, never advertised), so a
  volunteer never sees an SSID question at all. Six questions in total.
- **Portable node** -- the hilltop or temporary digipeater case. Adds the
  node, the digipeater and chat.
- **Full gateway** -- BBS `-4`, chat `-12`, RMS `-10`, inbound access for
  others. What DW1IRF-5 runs today.

The generated `bpq32.cfg` carries all 22 parameters LinBPQ demands and all
three `***` terminators, so it cannot produce "Conversion failed", and it
leaves no CHANGEME behind. The previous file is kept as `bpq32.cfg.bak`.
The Winlink form directories are created as part of applying the config,
so a new station cannot hit the crash that cost an evening at DW1IRF-5.

Passwords are typed blind, kept 0600, never echoed, and listed as "(set)".

## Also in this build — the answers file and the self-test

Asked for after the first go-kit Pi: a volunteer should be able to set a
station up the way AllStarLink does it, answering questions rather than
hand-editing `bpq32.cfg`. This is the foundation, not the whole thing.

**One answers file.** `/etc/paredn/station.conf`, mode 0600 -- callsign,
SSIDs, locator, audio device, PTT, passwords, forwarding partners. The
component configs will be generated from it, so the callsign is asked once
instead of three times and nobody edits `bpq32.cfg` by hand. It is parsed
line by line, never sourced: a settings file should not be able to run
commands, and this one is tested against a file that tries to. Passwords
are never echoed, never logged, and show as "(set)" when the settings are
listed.

**A self-test.** `bash pi/paredn-selftest.sh` checks the station over and
says in plain words what is wrong and what to type. Every check is there
because something went wrong on a real station:

- Auto Gain Control on, or PCM padded by -20 dB -- the two mixer settings
  that cost an evening at DW1IRF-5, with the exact `amixer` line to fix each.
- A CM108 present but no udev rule, which is why PTT would not open.
- Services not running, not enabled at boot, or LinBPQ restarting in a loop.
- Nothing listening on the KISS, node, webmail or SARA FM ports.
- The last KISS event being a disconnect, so LinBPQ is not on the modem.
- The Winlink form directories missing -- the one that crashes LinBPQ.
- A callsign or password still left as CHANGEME, and the settings file
  being readable by anyone.

It degrades on a machine where nothing is installed rather than failing,
and exits 0 unless something really is broken, so it can be run from a
scheduled check as well as by hand.

## Also in this build — LinBPQ crashes without its Winlink form directories

Found at DW1IRF-5 on 2026-11-12, and worth writing down even though the
fault is not SARA FM's.

Opening a message carrying a Winlink form attachment killed LinBPQ
6.0.26.1 outright, and with it the node, the BBS and every mail page until
systemd restarted it. The webmail reported it variously as "Send failed.
Status: 200", "Error loading message: HTTP 502" and "site can't be
reached" -- all of them a node that had just died mid-reply.

The debug log named it:

```
SIGSEGV
WebMail.c:3576 -- DisplayWebForm
WebMail.c:1133 -- ViewWebMailMessage
HTTPcode.c:4732 -- ProcessHTTPMessage
```

and, immediately before every crash:

```
cant open forms dir /home/dw1irf/linbpq/Standard_Templates 2 0
cant open forms dir /home/dw1irf/linbpq/Local_Templates 2 0
```

LinBPQ looks for the form the message names, finds no forms directory at
all, and then dereferences what it did not get. BPQ32 on Windows never
shows this because it finds the templates Winlink Express installs -- the
same message opened fine there throughout.

`pi/install_linbpq.sh` now creates `Standard_Templates` and
`Local_Templates`, and copies the Winlink forms in from PAREDN Webmail's
`app/Templates` when that is on the machine. With the directories present,
a standard Winlink Check-In sent, received and opened in both web pages
without a crash.

The service unit also gained `StartLimitIntervalSec=0`, `Restart=always`
and a 3-second pre-start wait instead of 15. A crash used to cost minutes
of silence, because systemd gives up restarting after a run of them; an
unattended go-kit cannot afford that.

## v0.9.115 — every saved station stays in the list

Field (DW1IRF-5), after v0.9.114: pinged and saved DV1UK, typed DX1PAR,
pinged and saved -- "when I clicked on dropdown only DX1PAR is available".

Two faults, one behind the other. v0.9.114 fixed the first: pinging a
station did not add it to the list. This one fixes the second, which was
introduced in v0.9.111 and hid the fix. A `<datalist>` filters its
suggestions by what is already in the box, so with DX1PAR typed, the saved
DV1UK was not missing -- the browser was hiding it.

The target is now a text box with a plain dropdown of saved stations
beside it. Type any callsign in the box; the dropdown always shows every
saved station with its location, whatever is typed.

## v0.9.114 — pinging remembers the station, and buttons show the press

Two from the same evening at DW1IRF-5.

**"It does save it, but when I save another callsign the one saved before
it disappears from the dropdown."** Nothing was overwritten: the station
was never saved at all. `Save these levels` has always appended properly,
but *pinging* a station did not add it to the list, and the old dropdown
prepended whatever the current target was -- so an unsaved station looked
listed until the next callsign replaced it. Pinging now remembers the
station, with no levels until Save or Auto-Tune sets them.

**"When we click on any of our button it seems to not work although it
does."** The only feedback was a one-pixel nudge, invisible on a phone, and
Ping and Tune take seconds before anything else on the page changes -- so
the button looked dead exactly when reassurance was wanted. A press now
scales and brightens the button and fires a ring that expands over half a
second, and `touch-action: manipulation` removes the phone's 300 ms tap
delay.

## v0.9.113 — the RX meter says the level now, not only after a decode

Field (DW1IRF-5, new interface and radio): "our RX level actually does not
say any dB result". The meter's caption reports the level of the last
*decoded* frame. Nothing was decoding, so there was no number at all --
and that is exactly the moment the levels are being set.

The reason nothing decoded was a clipped input: every frame arrived at
`level_dbfs=0.000`, full scale, through a radio volume plus `Mic +14 dB`
plus SARA FM's own `RX gain +22 dB`. A clipped OFDM waveform still reads a
healthy S/N -- the signal is strong -- but its carriers no longer land
where they should, so the log fills with `fec_uncorrectable` and
`low_header_confidence`. A station in that state cannot decode the one
thing that would tell it what is wrong.

The page now shows the live input level beside the caption -- "-12 dBFS
now" -- in red above -3 dBFS and green inside the target window. It is the
value the needle has always used; it simply was never printed.

## v0.9.112 — the report says which machine it came from

Asked after the first Pi went on the air: "this version is for the Pi only
correct -- we may have to put an ID in the version". It isn't; one build
runs on Windows and on a Raspberry Pi, and splitting the version would mean
two codebases to keep in step for no gain.

What was actually missing is that a station report never said which machine
it came from, so reading one from a mixed fleet wasted the first question
every time. The report now carries a line under the version:

```
System:       Raspberry Pi 4 Model B Rev 1.5 (aarch64), Python 3.11.2
System:       Windows 10 (AMD64), Python 3.12.1
```

A Pi names itself in `/proc/device-tree/model`, so the board and revision
come through rather than a bare "Linux".

## v0.9.111 — the Ping picture on a phone, and any station in the box

Field (first Pi, DW1IRF-5), two things asked for on the same evening.

**Any station can be pinged from the phone page.** The target was a
dropdown of the saved stations, so a station that wasn't on the list
couldn't be pinged at all without opening the desktop window -- which a
Raspberry Pi hasn't got. It is now a text box with the saved stations
offered as suggestions: type a callsign, or pick one.

**The Ping window's picture is drawn on the phone page.** It existed only
on the desktop: both towers, the link between them, and the three boxes a
side -- S/N, Level or Input, and Data. The colours and the figures come
from `tuning.py`, the same call the desktop window makes, so the two
pictures cannot disagree about what counts as a good link.

The figures behind it used to be worked out only when the desktop window
was open, so on a headless station there was nothing to show even after a
successful ping. They are now worked out first and recorded whether or not
a window exists, and the timeout path clears them rather than leaving the
last good numbers on screen under a broken link.

Also in this build, from the same evening's work getting LinBPQ running on
that Pi:

- `pi/install_linbpq.sh` tries each name a library has gone by. Debian
  renamed several in the 64-bit `time_t` change, and on Trixie
  `libasound2:armhf` has no installation candidate at all -- it is
  `libasound2t64`. The install reported "could not install -- continuing"
  and carried on, and LinBPQ then restart-looped on a missing
  `libasound.so.2`.
- A new final step asks the LinBPQ binary itself which libraries it needs
  (`objdump -p`, since `ldd` on a 64-bit Pi cannot read the 32-bit armhf
  binary at all) and stops with the missing list rather than handing over a
  service that will not start.
- The starter `bpq32.cfg` carries the whole main section. LinBPQ has no
  defaults for the routing parameters, so leaving out `OBSINIT`, `MAXNODES`,
  `IDMSG:` and the rest made it reject the entire file with "Conversion
  failed" and a list of nineteen names.
- `linbpq.service` sends output to the journal, so the next missing library
  or config error appears in `journalctl -u linbpq` instead of only when the
  binary is run by hand.

## v0.9.110 — the lamps on the phone page keep up

Field (first Pi, DW1IRF-5): "the TX red indicator is slow and is late when
it TX". The page asked for the state once a second, and a transmission can
be over before the next ask -- so the lamp lit after the radio had stopped,
or never lit at all.

- A lamp now reads on if it is on *or* has been on since the page last
  asked, so no transmission is missed however short it is.
- The page asks every 350 ms while the modem is running and every 1.2 s when
  it is stopped, which keeps an idle Raspberry Pi quiet.

Also recorded here, because it took an evening to find and will catch the
next person: **a CM108 interface on Linux starts with its own mixer
settings, and they are not SARA FM's.** On DW1IRF-5's new interface:

```
PCM   46% [-20.00dB]        <- all transmit audio, attenuated tenfold
Auto Gain Control  [on]     <- the capture gain moving on its own
```

That pad sits below SARA FM's TX level and below the interface's own
trimmer, which is why both at maximum still gave weak audio. The AGC is
worse: it makes the RX level unresponsive to any adjustment, and a frame
arriving after a silence gets the gain pulled out from under it, which read
as the receiver going deaf. `amixer -c <card>` shows them; `alsactl store`
keeps the fix. Both are now in docs/RASPBERRY_PI.md.

915 offline tests.

## v0.9.109 — TX and RX sliders on the phone page

Asked for while tuning the Pi: adjusting a level meant opening Setup,
typing a number and saving -- and the interface's own trimmer was already
at maximum with the audio still weak, which is exactly when you want to
move a level and hear the result.

- The Radio tab has **TX level** and **RX gain** sliders, with the figures
  beside them, and a button to save them for the station being pinged.
- They reach the running modem the same way the desktop Ping window's
  sliders do, through the variables' own traces: the change is immediate
  and nothing restarts.
- The sliders follow the station: picking a target, or Auto-Tune finishing,
  moves them, except while a finger is on one.

907 offline tests.

## v0.9.108 — a settings change no longer kills the KISS port

First full session through the Pi (DW1IRF-5 on 0.9.107 <-> DX1FLR on
0.9.100, Winlink Express peer-to-peer both ends; 2.7 kB, 5.2 kB and 7.6 kB
messages, all three intact at both ends). The Pi decoded at 16QAM Wide C and
logged no dropouts at all.

**Saving a setting from the phone page left the station with no KISS port:**

```
15:08:19.197  Settings changed: restarting the sound card, PTT and KISS port.
15:08:19.378  [error] Bridge error: Could not start KISS server on port 8105:
              [Errno 98] Address already in use
15:08:19.381  Bridge: Stopped.
```

The new bridge met the port the old one had just let go of, and then gave
up. On a desktop that is an error box; on a headless station it means
nothing can reach the radio until someone restarts the service, and there
is nobody at the screen to notice.

- The bridge now waits up to 4 s for its port instead of failing on the
  first try.
- If it still cannot have it, SARA FM tries once more 5 s later rather than
  leaving the station deaf.

Two things that session showed and that this release does NOT fix, both
worth their own work:

**The Pi's transmitted audio is losing its high end.** DX1FLR's per-carrier
check of frames from the Pi: 17-21 dB on the low carriers, 11-13 dB on the
high ones -- about 10 dB of tilt. Frames from the Windows station over the
same path are flat to within a few dB. 16QAM Wide C needs around 19-20 dB
on every data carrier, so the top of the band is far short of it and the
FEC has to repair it (DX1FLR reported 65% and 75% of the FEC used). That is
a transmit audio path question -- which radio socket, deviation, cable --
not a modem one.

**The speed controller oscillates.** 16QAM Wide C -> QPSK Wide -> 16QAM Wide
C -> QPSK Wide, four times in five minutes. It goes up on an overall S/N
report (27 dB) and comes straight back down on heavy FEC, because the
overall figure is carried by the strong low carriers while the weak high
ones decide whether the mode actually works. Deciding on the weakest data
carriers rather than the average is the obvious answer and needs its own
simulation before it goes anywhere near the air.

898 offline tests.

## v0.9.107 — the KISS settings reach the phone page

Found on the first Pi: "I don't see Allow network KISS clients -- nowhere in
Pi yet." It was in the desktop window only. On a headless station that is
not a detail: until LinBPQ is installed there is no KISS client on the
machine at all, so without this setting the modem cannot be driven from
anywhere, and the Pi can only ping and tune.

- The web Setup now has **KISS TCP port**, **Allow KISS clients on other
  computers** and **Allow from**, writing to the same settings the desktop
  window uses. Saving a change to any of them restarts SARA FM, as it
  always has.
- "Allow from" keeps its usual meaning: `private` is this computer,
  Tailscale, AREDN and the LAN, and anything else has to be listed.

Also: the report header said "Audio buffer: large (Slow PC)" while the
engine was running at 2048 samples, because it printed the setting rather
than what the sound card got (v0.9.105 caps it off Windows). It now says
both -- "large (Slow PC), in use 2048 samples (43 ms)".

895 offline tests.

## v0.9.106 — a station report from the phone

Asked for by DW1IRF on the first Pi: "where can I find the station report? I
can only see the log lines." Nowhere, was the answer. Save Report was in the
desktop window's Log menu only, and it writes to the Desktop -- which a
headless Raspberry Pi does not have, and a dialog afterwards that nobody is
there to click.

- The Log tab on the web page has a **Save report** button. It writes the
  report next to the session logs and offers it as a download, so a test
  report can be collected from a phone with the Pi in another room.
- The report itself is unchanged: station details, the session summaries,
  and this run's log without the quiet-channel lines.

886 offline tests.

## v0.9.105 — the Pi was throwing away a quarter of what it heard

Field (v0.9.104, first Raspberry Pi, DW1IRF-5): "sound card input lost" every
ten seconds, in Slow PC mode, with SARA FM's own threads held up 2 ms and the
decoder at 12% of one core. `arecord` at the same rate ran for a full minute
without one overrun, so the Pi and the interface were fine.

**The sound card's period was the fault.** ALSA hands the period straight to
the USB driver, and a long one simply loses audio. Measured on that Pi, 20
seconds of capture per row, counting what the callback actually delivered:

| period | | deliveries | audio received | longest gap |
| --- | --- | --- | --- | --- |
| 16384 | 341 ms | 44 | **15.0 s of 20** | 1034 ms |
| 4096 | 85 ms | 215 | 18.3 s | 266 ms |
| 2048 | 43 ms | 468 | **20.0 s** | 85 ms |
| 1024 | 21 ms | 917 | 19.6 s | 74 ms |

Slow PC mode asks for 16384. So on the Pi it did the exact opposite of what
it is for: a quarter of everything heard was never delivered at all.

- Off Windows the period is now capped at 2048 samples, whatever Slow PC
  mode says. Windows is untouched: the Wyse 3040 gateways keep their 341 ms
  buffer, which is what they need and what works there.
- The slack Slow PC mode exists to give has lived in SARA FM's own queues
  since v0.9.99 -- decoding on its own thread, carrier sense on another --
  not in the sound card's period, so capping it costs nothing.
- The log says what it really got: "Audio buffer: 2048 samples (43 ms). A
  longer one loses audio on a USB sound interface here, so Slow PC mode does
  not enlarge it."

Worth noting for the gateway fleet: this says nothing about the Wyse boxes.
Their dropouts are Windows delivering late with SARA FM ready, which is a
different fault with a different fix.

Also here: an exception while starting now never ends in a message box that
nobody can click. The test suite found that the hard way -- the offline run
hung for ten minutes on a dialog in a window with no one at it.

882 offline tests.

## v0.9.104 — taking out v0.9.100's wait: I had misread the log

Field (v0.9.100 both ends, the same DW1IRF <-> DX1FLR-10 test as v0.9.99):
**980 bps up and 968 bps down, against v0.9.99's 1003 and 1029.** Slower,
not faster. No retries either way, both messages intact.

**v0.9.100's "a whole window went out as four transmissions" was wrong.**
Those four log lines are four FRAMES of one key-up. In both versions' logs a
548-byte 16QAM Wide C payload is followed by the next one 1.70 s later --
1.52 s of audio plus the 0.2 s gap tone, to the hundredth. Four separate
key-ups could not be closer than about 2.3 s apart, each paying its own
600 ms lead-in and tail. The grouping I used to read the v0.9.99 logs
treated every "TX (BPQ32->air)" line as a transmission, and there is no
key-up marker in the log to contradict it.

So the wait at the end of a burst had nothing to catch. What it did do was
sit on the channel for 0.35 s at the end of every window whose last frame
did not ask for a reply -- about 2 s over the six windows of that upload,
which is the whole difference between 1003 and 980 bps.

- The wait, its hook and its tests are gone. The burst loop is as it was in
  v0.9.99.
- What stays from v0.9.100: the honest wait line ("3.8s of it while another
  station was still sending", and naming the rule that held the channel
  instead of a detector that mode never consults), and the noise floor no
  longer learning from our own transmissions.

The noise-floor fix is visible at DX1FLR in this run: floor -3 dBFS, where
before it would have learned a much lower figure from the seconds its radio
was muted for transmit. That is the real idle level of an open-squelch
receiver at RX gain +30, and it is louder than the frames themselves
(-7 dBFS). Which says the RX gain at DX1FLR is too high, not that the floor
is wrong -- and 114 candidates turned away as low_preamble_snr in that run
is what too much gain looks like from the receiver's side.

877 offline tests.

## v0.9.103 — one late transmission no longer takes the station off the air

Field (v0.9.102, first Raspberry Pi, DW1IRF-5): PTT worked, and then one
Tune or one Ping worked after each Start -- and nothing afterwards. Every
later transmission:

```
TX error: OSError: [Errno -9988] Stream closed
```

**SARA FM asked PyAudio to raise on a transmit underrun, and PyAudio closes
the stream when it raises.** From its own source (stream_io.c):

```c
  if (err != paNoError) {
    if (err == paOutputUnderflowed) {
      if (should_throw_exception) goto error;
    } else goto error;
  }
  ...
error:
  PyAudioStream_Cleanup(stream);
```

So the first time the PC was late with the audio -- which on this Pi was the
first transmission -- SARA FM counted an underrun, carried on as designed,
and wrote to a stream PyAudio had already destroyed. Windows underruns on
transmit rarely enough that this sat unnoticed since v0.9.7.

- SARA FM no longer asks for that exception. Holes in the transmitted audio
  have been measured directly since v0.9.98 (`_note_tx_feed`), which also
  says how long they were, so nothing is lost by not asking.
- A transmit stream that dies anyway -- a USB interface that resets, a sound
  card pulled out -- is now reopened and the write tried once more, the same
  way a CM108 that drops off USB is reopened (v0.8.9). The station stays on
  the air instead of needing Stop and Start.
- The PC-not-keeping-up warning says when that happened: "the sound card's
  output died and was opened again 2 time(s), cutting short what was being
  sent".

Still open on the Pi: sound-card INPUT is lost every few seconds even in Slow
PC mode ("longest gap 1.03s, normal 0.34s", SARA FM's own threads held up
2 ms). The dongle is on a USB 2 port and not on a hub. Whether the failing
output stream was disturbing the same USB device is the first thing to check
now that transmit survives.

887 offline tests.

## v0.9.102 — the Pi keys the radio

Same first-Pi session (DW1IRF, Pi 4, CM108 dongle 0d8c:013c). With 0.9.101's
udev rules the interface opened, but every key-up failed:

```
CM108 PTT ON failed after 3 tries: HID write returned -1
```

**SARA FM sends an 8-byte PTT report; this interface takes 5.** hidapi built
with the libusb back end -- what `pip install hidapi` gives on Linux -- sends
the report as a USB control transfer of exactly the length it is given, and
a CM108 stalls on anything but its own report size. Windows and the hidraw
back end quietly ignore the extra three bytes, which is why eight has worked
on every station until now. Direwolf and hamlib send five.

- The report length is now tried 8, then 5, then 4, and the one the
  interface accepts is remembered for the session. Windows stations keep
  sending 8 exactly as before, and nothing about the byte layout changes.
- When it is not 8, the log says so once: "This CM108 interface takes a
  5-byte PTT report, not the usual 8 (hidapi's libusb back end)."
- The length is learned on the PTT OFF that `open()` already sends, so the
  first real key-up goes out at the right length.

**The PC-not-keeping-up advice was written for Windows.** The first Pi in
the field was told to close its antivirus, quit VARA and set a High
performance power plan. On anything but Windows it now says what actually
applies: tick Slow PC mode, and keep the sound interface off a shared USB
hub.

Still open from this session: the Pi loses sound-card input every few
seconds with the normal buffer ("longest gap 0.26s, normal 0.09s", SARA FM's
own threads held up 3 ms). Slow PC mode is the answer for now; whether the
Pi should simply default to the large buffer is a question for the next run.

882 offline tests.

## v0.9.101 — the Raspberry Pi actually runs

First run of the Pi build on real hardware (DW1IRF, Pi 4, Raspberry Pi OS
Bookworm Lite 64-bit, CM108 dongle 0d8c:013c). The modem, the web page and
the sound card all worked first time -- "Running -- 48000 Hz", RX level
moving, decoder idle. Three things were in the way, and all three were ours.

**1. "Audio error: open failed", with the sound card in perfect health.** It
was hidapi refusing the CM108, and SARA FM reported every failure in
`start()` as an audio error. `hidapi` as `pip install hidapi` builds it on
Linux uses the **libusb** backend, not hidraw: it opens `/dev/bus/usb/...`,
which is root-only, and not `/dev/hidraw0`, which the installer's udev rule
had already made group-writable. The giveaway is the path hidapi reports --
`1-1.4:1.3` rather than `/dev/hidraw0`.

- `pi/install_pi.sh` now writes udev rules for the USB node as well as for
  hidraw, so a CM108 interface works whichever backend hidapi was built with.
- `AudioEngine.start()` now says which step failed and with which device:
  "PTT (CM108): open failed" or "Input sound device 1 (USB PnP Sound Device:
  Audio (hw:3,0)): ...", and on Linux adds what "open failed" from hidapi
  nearly always means.
- `docs/RASPBERRY_PI.md` has the two-line check for which backend is in use.

**2. A sound card chosen on the web page could not be opened again.** The
page's device list is empty until "Find devices" is pressed, and what was
saved then was the device's bare name with no number in front. SARA FM reads
the number off the front of that string -- and a Linux device name has
colons of its own ("USB PnP Sound Device: Audio (hw:3,0)"), so the number
cannot be guessed back. Devices are now found by name when the number is
missing, and the warning says to press "Find devices" first.

**3. ALSA's startup noise.** Every run prints two dozen lines about hdmi,
surround51, phoneline and jack while PortAudio walks the device list. It is
harmless and normal on Linux, but it is the first thing a new Pi user sees in
`journalctl`. Said so in docs/RASPBERRY_PI.md rather than trying to silence
it.

The Pi still has to be tried on the air; nothing above is about the radio.

869 offline tests.

## v0.9.100 — a whole window under one PTT; the noise floor stops learning from our own transmitter

Field (v0.9.99 both ends; DW1IRF <-> gateway DX1FLR-10, a 10 kB message up
and an 11 kB one back). Both directions clean: **no retries, no lost frames,
both messages intact, 1003 bps up and 1029 bps down** (v0.9.98 on this pair's
best run: 900 bps).

**v0.9.98's and v0.9.99's turnaround work is confirmed.** Measured from the
other station's last decoded frame to our own transmission: DW1IRF median
1.28 s (23 turns), DX1FLR 1.60 s (25 turns). In v0.9.97 the same figure was
3.2 s, every turn.

**The "waited 3.8s for clear channel" lines were not what they looked like**
-- mine included. The wait is counted from when BPQ32 hands the frame over,
and BPQ32 hands an acknowledgment over as soon as it has something to
acknowledge, which is while the other station is still sending the rest of
its window. So most of those 3.8 s were correct waiting. The line now says
so: "(2.5s of it while another station was still sending)". It also no
longer claims "carrier detected by spectrum" in SARA-PP-only mode, where
neither the spectrum nor the level detector is consulted; it names the rule
that did hold the channel.

**1. A 7-frame window went out as FOUR transmissions.** BPQ32 hands its
frames over two at a time: with ACKMODE it waits for SARA FM's "this frame
is on the air" answer before handing over more, and that answer can only
come once the frame has been sent. The queue was empty at that moment, so
SARA FM unkeyed -- and paid another 600 ms lead-in, another tail, another
carrier-sense check and another jitter wait for each of the next three pairs.
About 1 s of each extra transmission, roughly a quarter of the time a window
took.

- At the end of a burst SARA FM now waits up to 0.35 s for the next frame,
  with the fill tone carrying on (the v0.9.98 machinery), and sends it in the
  same transmission. BPQ32 is on the same PC, so the next pair arrives within
  milliseconds of the answer.
- Only when the frame just sent says BPQ32 is mid-window: an information
  frame that did not ask the other station to reply. After an acknowledgment,
  or after a frame with the poll bit, SARA FM unkeys at once as before, so it
  never sits on the channel when the other station is owed the turn.
- Offline: 7 frames handed over 50 ms apart now go out under one PTT with
  the normal 0.2 s gaps, and a window ending in a poll frame still unkeys
  immediately.
- This should also stop the one true "DX1FLR-10 unkeyed between two frames
  of a window" line in this run: DX1FLR really did unkey between the frames
  of its window, because of this. That line costs the other station a 1.2 s
  wait for ten minutes (v0.9.88), which is where DW1IRF's 2.2-2.7 s turns in
  the second run came from.

**2. The noise floor was learning from our own transmitter.** DW1IRF's report:
noise floor -36 dBFS, while the idle channel read -14. The busy threshold is
the floor plus 13 dB, so it sat at -23 -- 9 dB BELOW the idle hiss, and the
channel read busy whenever it was idle. The radio mutes its receiver while it
transmits, and those seconds were the quietest the floor had ever seen. The
floor already refuses to learn from a second with a SARA FM signal in it
(v0.8.0) and from the quieted hiss under a carrier (v0.7.6); it now also
refuses seconds in which we transmitted, and the 0.6 s after unkeying.

- This is why the level-match rule (v0.9.28) had to be rescued by the signal-
  shape test in v0.9.98: with a floor 22 dB too low, "the channel is busy"
  was always true. With the floor right, the carrier hold ends as soon as the
  channel is quiet again, and the shape test becomes the second line of
  defence rather than the only one.
- It is almost certainly also the DX1PAR figure that made v0.9.98's "Gap
  inside ...'s window" line give a wrong verdict ("idle noise -35" on a
  radio whose true idle is -70). That verdict was removed in v0.9.99.

Expected effect of (1) and (2) together on this pair: about 2.5 s saved per
window of about 9.5 s. Not yet measured on the air.

862 offline tests.

## v0.9.99 — the 1.2 s wait no longer comes back by mistake; sound-card callback only takes audio

Field (v0.9.98 on both ends; DW1IRF -> gateway DX1PAR-10, Wyse 3040; the same
10 kB message twice, first with C modes allowed, then with "No C modes" on
at DX1PAR):

|                         | C modes allowed       | No C modes   |
|-------------------------|-----------------------|--------------|
| DW1IRF sent in          | 16QAM Wide C          | QPSK Wide    |
| session                 | 1:39, 900 bps         | 1:50, 821 bps|
| retries (DW1IRF)        | none                  | none         |
| input lost at DX1PAR    | once                  | none         |

What v0.9.98 was for, confirmed: before its reply to the connect DX1PAR waited
0.5 s for a clear channel (v0.9.97: 3.2 s, every turn), and no frame
vanished in either direction. "transmit audio paused" never appeared -- but
DX1PAR only sent short acknowledgments in this test, so the continuous
tone has not yet been tried on a long burst from the Wyse.

Three things the two logs show:

**1. "DW1IRF unkeyed between two frames of a window" was wrong, four times
out of four.** Each one came straight after DX1PAR's *own* acknowledgment.
BPQ32 ends a window without a poll bit; DX1PAR answers; the next window
starts within 6 s -- and its first frame was paired with the last frame of
the window before. The "gap" between them was DX1PAR's own transmission
(hence "the channel fell to -14 dBFS": its own radio's noise). Each false
line brought the 1.2 s wait (v0.9.88) back for ten minutes: with C modes,
DX1PAR answered 2.5-2.9 s after DW1IRF unkeyed; in the second run, where
DW1IRF's windows ended with a poll, 0.9-1.6 s.
- A pair of frames with this station's own transmission between them is no
  longer looked at.
- This also means the three "DX1PAR-10 unkeyed" lines in DW1IRF's v0.9.97
  log, which the v0.9.98 notes counted as evidence of holes in DX1PAR's
  audio, were probably the same mistake. The 0.10-0.17 s late frames in
  DX1PAR's own log stand; the "unkeyed" lines do not.

**2. The one lost sound-card delivery at DX1PAR came with exactly the
figures v0.9.97 added:** "longest gap 0.69s (normal 0.34s), slowest
hand-over 344 ms; threads held up at most 84 ms; longest single decode
0.77s -> taking the audio from the sound card was slow inside SARA FM". In
Slow PC mode each delivery is 16 blocks, and level, spectrum and carrier
sense for all 16 ran inside the sound card's callback, sharing the
interpreter with a 16QAM Wide C decode. It took a whole delivery period, and
the next delivery was dropped.
- The callback now only queues the audio. Level, carrier sense and the
  hand-over to the decoder run on their own thread; if that falls behind,
  carrier sense is late ("carrier sense ran up to 0.4s behind the audio" in
  the warning) but no audio is lost.

**3. The verdict in the new "Gap inside ...'s window" line was not sound.**
It read "its PC paused the transmit audio" because the gap (-68 dBFS) was
quieter than "this radio's idle noise -35" -- but DX1PAR's squelch is
closed and its true idle level is -70; the idle-noise figure was off for
part of that run (not yet explained; it read -70 again later). The line now
gives the figures only.

Speed: with C modes the Wyse lost input once and nothing was resent; without
them DW1IRF could not go above QPSK Wide (16QAM Wide needs 19 dB on the data
carriers; this path has 14-17). 900 against 821 bps -- for this pair, C
modes allowed is the faster setting, and with (2) the input loss should go.

847 offline tests.

## v0.9.98 — no 3-second wait before every reply; no holes in a slow PC's transmissions

Field (v0.9.97 on both ends; DW1IRF calling gateway DX1PAR-10, a Wyse 3040;
10 kB up, several messages down, 5:21, 56 s of it on retry timers, 15 frames
resent by DX1PAR). Two things in the two logs:

**1. DX1PAR waited 3.2 s before every transmission** (33 times; "channel read
-13 dBFS vs busy above -43, noise floor -70"). After each DW1IRF
transmission DX1PAR's radio puts out noise at -13 dBFS; DW1IRF's frames
arrive at -16. That is exactly inside the 3 dB "still that station's
carrier" window (v0.9.28, v0.9.31), so the carrier hold (v0.9.27) ran its
full 3.5 s every turn. The same thing was fixed twice before by narrowing
the level window; no window is right for every radio.

- The hold now also asks whether what is heard has a SARA FM signal's
  *shape*. Every OFDM symbol begins with a copy of its own last 128 samples,
  so the audio matches itself 512 samples later: about +0.2 for every mode,
  +1.0 for the fill tone (1031.25 Hz is 11 whole cycles in 512 samples), 0
  for noise. Measured over 0.4 s; 0.6 s of noise-like readings in a row since
  the last decoded frame or fill tone ends the hold.
- Simulated (every mode, S/N 10-25 dB, three kinds of radio noise): the
  reading never falls that low inside a burst, preambles and gaps included,
  and a frame whose header is lost to a 0.4 s noise hit is still protected
  (the v0.9.27 case, same test as before). Frames followed by radio noise at
  the same level: channel clear 0.9 s after the carrier drops (median; 1.3 s
  nine times in ten) instead of 3.5 s.
- Stations heard below S/N 10 dB keep the level test alone.

**2. Six of about forty frames from DX1PAR never reached DW1IRF's decoder**
(no reject logged), and DW1IRF logged "DX1PAR-10 unkeyed between two frames
of a window" three times although DX1PAR sent each window in one
transmission. In DX1PAR's log the frames of a 16QAM Wide C burst are
0.10-0.17 s further apart than their audio is long. Cause, in the code: the
next frame was prepared *after* its 0.2 s gap tone had been handed to the
sound card. A normal PC needs ~30 ms for that; the Wyse, with its decoder
also busy, needed 0.3-0.4 s. So before every frame of a burst the sound card
ran out of audio for 0.1-0.2 s -- carrier up, nothing on it -- and the frame
then started on a sound card restarting from empty. Windows reported none of
it ("transmit audio ran dry" never appeared).

- The lead-in tone and the gap tone now carry on, as one unbroken tone, until
  the frame is ready (it is prepared on its own thread meanwhile). On a
  normal PC nothing changes -- 600 ms lead-in, 0.2 s gaps, to the sample. On
  a slow PC the gap is tone instead of silence, and no longer than the
  silence was.
- SARA FM now counts pauses in its own transmit audio instead of relying on
  Windows: "transmit audio paused 3 time(s) in mid-transmission (longest
  170 ms)" in the PC-not-keeping-up warning.
- When a station does unkey inside a window, the log says what the channel
  fell to: "Gap inside DX1PAR-10's window: the channel fell to -58 dBFS (its
  frames -17, this radio's idle noise -39) -- quieter than this radio with
  no signal: its carrier stayed on with no audio on it". On an open-squelch
  receiver that tells a paused sound card from a dropped carrier.

Not shown by these logs: that the holes are what lost the six frames. Two of
them were QPSK Wide frames whose spacing in DX1PAR's log was normal. The
next report from this pair will say: if frames still vanish with no
"transmit audio paused" at DX1PAR, the cause is elsewhere (RF, PTT, the
radio), and the new gap line at DW1IRF will say which.

No sound-card input was lost at DX1PAR in this run, so the v0.9.97 dropout
figures have not been seen yet.

Build fix (same version number): on DW1IRF's PC the build stopped at "a client
outside the allow-list is refused and logged" with "Tcl_AsyncDelete: async
handler deleted by the wrong thread". Not a modem fault: Python's automatic
clean-up ran inside that network test's thread and discarded window objects
left by an earlier GUI test, which Tk does not survive. The test suite now
does that clean-up itself, on the main thread only, and the allow-list test
waits up to 4 s instead of 0.3 s.

845 offline tests.

## v0.9.97 — faster turnarounds; figures for sound-card dropouts

Asked: can SARA FM be made faster and more robust? Measured first, from the
field logs:

- In a clean 16QAM Wide C transfer a window takes about 6.5 s to send, and
  about 4.3 s then pass before the next one starts. Since v0.9.88, 1.2 s of
  that was the wait for "a real end" of the other station's window.
- Decoding a 16QAM Wide C frame costs no more CPU per second of audio than
  QPSK Wide (about 4% of one core here for both; the Viterbi decoder is 17%
  of it). So the Wyse 3040 dropouts during C bursts are not a shortage of
  decoder CPU, and nothing measured so far says what they are.

Changes:

- Answer as soon as a one-burst window ends. The 1.2 s wait is now only
  for stations that unkey between the frames of a window (Winlink Express
  handing over one frame at a time). SARA FM watches each station: carrier
  held between two frames of a window, twice in a row, and its windows are
  taken to end when the carrier drops. One unkeyed gap inside a window and
  the wait is back for that station for 10 minutes. A station not yet seen
  gets the wait, as in v0.9.88. Expected: about 1 s less per window, about
  10% on a large transfer between BPQ32 stations (not yet measured on air).
- The "not keeping up with the audio" warning now says where a dropout came
  from: the longest gap between sound card deliveries against the normal
  one, how long SARA FM took to take a delivery, how late a thread that only
  sleeps woke up, and the longest single decode -- with a one-line reading
  (slow inside SARA FM / SARA FM's threads stalled / Windows or the driver
  delivered late).
- Decoded frames carry the time the sound card delivered them; the engine
  notes each busy -> clear moment in the same clock.

## v0.9.96 — cleaner main window; new-version notice

- The main window has no button row any more: Ping and Chat are on the
  menu bar. Chat on the menu bar shows "(1 new)" for unread messages.
- The big "Tune: not run yet" banner is gone; Auto-Tune's result shows in
  the Ping window and the log, and in the status bar while it runs.
- New version notice, like VARA FM: once per start (20 s in) SARA FM asks
  GitHub for the latest release of PAREDN/sara-fm. If it is newer, the
  status bar says "New SARA FM x.y.z available -- click to download".
  Help > Check for a new version checks by hand; Settings > SARA Setup can
  turn the automatic check off. Only the version number goes out (in the
  User-Agent). It works once the repository is public; with no internet it
  stays quiet. New `update_check.py`.

## v0.9.95 — the station list moves into the Ping window

Field (DW1IRF): from View > Gauges only, Ping opened the Ping window but
there was no way to save the adjusted levels -- Save was on the main
window's Target row, which that view hides.

- The Ping window has Location, Save and Remove, plus the station's saved
  levels. Save keeps the station, its location and the levels on the
  sliders; Remove takes it off the list.
- The main window no longer has the Target, Location, Save and Remove row;
  Modulation stays there.

## v0.9.94 — Ping window sliders follow the station picked

Field (DW1IRF, 0.9.93): picking a station in the Ping window didn't move the
sliders to that station's saved levels. With "This station is a gateway"
ticked, picking a station keeps the gateway's levels (0.9.78), and that rule
applied in the Ping window too.

- Picking a station in the Ping window always brings back its saved levels,
  and the sliders show them, also on a gateway: pinging and tuning from the
  Ping window is this station calling out (as in 0.9.87). The gateway's own
  levels come back for the next caller.
- Settings menu: SARA Setup and Devices only (Tune removed; View > Full shows
  the Target row).
- View menu: "Gauges only" (no "to sit next to VARA FM").

## v0.9.93 — menus laid out like VARA FM

Asked for by the sysop, so volunteers who know VARA FM find their way:

- Menu bar: Settings, View, Ping, Log, Chat, Terminal, Help. Chat and
  Terminal open their windows directly.
- Settings: SARA Setup, Devices, Tune. Tune shows the full window (Target,
  Location, Save, Modulation, PING). "Tune TX level only" is gone (Auto-Tune
  does both). "Start SARA FM with Windows" moved into SARA Setup;
  "Restart SARA FM" and the 10-second test tone (was TUNE 10s) moved into
  Devices, beside Test PTT.
- Main window: only PING (and Chat) on the button row; Tune and TUNE 10s
  are gone from it.
- Ping window: "Ping to:" station picker, so several stations can be pinged
  without closing it (as in VARA FM); picking one brings back its saved
  levels. Two sliders, Transmit audio (TX level %) and Receive audio (RX
  gain dB), to set levels by hand; Save in the main window keeps them.
- SARA Chat: dark (white text on black) by default, with a Light / Dark
  button that is remembered; a Files button opens the received-files folder.
- Messages that said "press TUNE 10s" or "press Tune" now name the new
  places.

## v0.9.92 — the Windows build's tests no longer depend on the PC

Field: `build_exe.bat` for 0.9.91 stopped with 2 failed tests on DW1IRF's
PC (all passed on the test machines). The tests were reading the real
sara_pp_settings.json in the build folder. That file had "This station is
a gateway" ticked, and a gateway keeps one set of levels on purpose, so
"picking a station puts back its saved levels" failed. Since 0.9.89,
closing a settings window can also start the modem, so on a PC with a real
callsign, sound card and RA-Board a test could start the real modem.

- The offline tests use their own temporary settings folder and never read
  or write the real settings file.
- Closing a settings window starts or restarts SARA FM only when it was
  opened to run (main()), not when a test opens the window.

## v0.9.91 — SARA Terminal: acknowledgments and typed lines go out

Field (0.9.90, DW1IRF-7 -> DV1UK-12 BPQ Chat Server): the terminal
connected and the server asked for a name, but nothing typed ever arrived.
DV1UK's log shows it polling DW1IRF-7 every 16 s and hearing nothing back
except the connect and the disconnect. The transmitter was dropping every
terminal I frame and acknowledgment: with no KISS client connected (Winlink
Express had disconnected), SARA FM treats queued data frames as left over
from a session that's over (the 0.9.70 rule), and the terminal's frames were
caught by it. Only U frames (SABM, DISC) passed.

- The terminal's own frames are exempt from the "KISS client gone" and
  "pointless resend" rules, which are about the KISS client's frames. The
  KISS client's leftovers are still dropped as before.

## v0.9.90 — SARA Terminal (connect to a BPQ32 node / Chat Server)

Asked for by the sysop: a plain terminal like VARA Terminal, to reach the
BPQ32 Chat Server on DX1PRD-12 (Mt Mataba) over SARA FM, the way EasyTerm
reaches it over 1200-baud packet with the UZ7HO soundmodem.

- Chat > SARA Terminal: My call (default this station with -7, e.g.
  DW1IRF-7), Connect to (e.g. DX1PRD-12, or "DX1PRD-12 via DW1IRF"),
  Connect / Disconnect, a text window and a typing line. Type CHAT once
  connected.
- New `ax25_term.py`: a small AX.25 v2.0 link layer (modulo 8): connect /
  disconnect, numbered frames with acknowledgments, resends after a lost
  frame (REJ) or a quiet timer (poll), a check on a quiet link every
  5 minutes, and giving up after 6 tries. Timers suit SARA FM air times
  (12 s, like FRACK=12000 on the gateways).
- This is the only place SARA FM makes AX.25 frames itself, and only for
  the terminal's own connection under the terminal's own callsign. Frames
  of BPQ32 / Winlink Express sessions are still never created, changed or
  answered by SARA FM. Received frames for the terminal's callsign go to
  the terminal and never to the KISS client; incoming connections to the
  terminal are refused (DM).
- On the air: SARA FM modes, Auto speed, link reports and the "don't
  answer in a window's gaps" rule, exactly as for BPQ32's frames. The log
  shows them as TX (TERM->air).
- The node needs a SARA FM port in its BPQ32 to hear the terminal.

## v0.9.89 — starts by itself, like VARA FM

Asked for by the sysop: no more pressing Start, and Ping within reach in the
Gauges-only view.

- No Start button. SARA FM starts the sound card, PTT and KISS port as soon
  as it opens. On a PC that isn't set up yet, it opens SARA Setup or Devices
  instead of showing an error, and starts when that window is closed.
- Closing a settings window after changing the sound card, PTT, KISS port,
  network access or Slow PC mode restarts SARA FM by itself (also from the
  phone page). During a Winlink transfer it waits until the transfer is idle.
  Settings > Restart SARA FM does it by hand.
- Ping and Tune are first on the menu bar, so they work in View > Gauges
  only.
- Settings > Start SARA FM with Windows (Windows only) adds or removes a
  shortcut in the Windows Startup folder.
- One copy per folder: Winlink Express can launch SARA FM itself ("Packet
  sound modem" path + "Automatically launch packet sound modem"). A second
  copy from the same folder brings the running one to the front and closes,
  instead of fighting it for the sound card and KISS port. Copies in
  different folders (a gateway and a client on one PC) still run side by
  side. It starts half a second after opening, so it is ready when Winlink
  Express connects.
- `--no-autostart` opens SARA FM without starting (for testing);
  `--autostart` is no longer needed.

## v0.9.88 — don't answer in the gaps of the other station's window

Field: Winlink Express on DW1IRF's PC used DX1FLR's radio over Tailscale
(KISS TCP) to send to the DW1IRF-10 gateway. DX1FLR sent 7-frame windows
with 0.2-0.4 s gaps between frames. BPQ32 at the gateway acknowledged each
frame as it arrived. The gateway's SARA FM read the channel clear in a gap
and sent the acknowledgment on top of DX1FLR's next frame, which was lost.
Every window needed a REJ and a resend, Auto dropped DX1FLR to BPSK (longer
windows, more gaps), and both sessions ended before the message went
through. All 8 lost frames came right after one of the gateway's own
transmissions.

- When the last frame heard from another station is an I frame with no
  poll bit, that station's window isn't over. Our next AX.25 transmission
  now waits for 1.2 s of continuous clear channel, as digipeater relays
  already do (0.9.66), instead of the first clear moment. A window that
  ends with a poll (RR p, or an I frame with P) is answered at once as
  before. The hold lapses 6 s after the last frame heard.
- A strong frame that won't decode within 4 s of this station's own
  transmission no longer counts toward the "OVERDRIVEN transmitter" note.
  It was a collision, and the note told DX1FLR to lower a TX level that
  was fine.

## v0.9.87 — saved levels for the station you call

Field: DW1IRF called DX1FLR-10 on 0.9.86 and the session ran at DV1UK's
levels (TX 14%, RX gain 26). DX1FLR heard DW1IRF at S/N 15-17 dB instead
of the usual 22-25 dB, and DW1IRF received DX1FLR at -1 dBFS (too hot).
So Auto stayed in narrow QPSK for most of the session: 5.2 kB took 1:19.
The cause was that the new 0.9.86 folder's settings file had no levels
saved for DX1FLR. DX1FLR's own 0.9.86 report was clean: no lost audio, and
the decoder peaked at 40% of a core (it was 108% before).

- A station with "This station is a gateway" ticked now uses the saved
  levels for the station it CALLS. When the call finishes, or the next
  caller connects, it goes back to its gateway levels. Callers still always
  get the gateway levels.
- When there are no saved levels for the station on a new connection, the
  log says so and suggests running Auto-Tune once.
- When this folder has no saved levels for that station, SARA FM looks in
  the other SARA FM folders next to it (an older version's folder in
  Downloads, say). If one with the same sound card has levels saved for
  that station, it copies them in and uses them, and logs where they came
  from.
- The station report shows a "Gateway:" line and which stations have
  saved levels.

## v0.9.86 — numpy's maths library on one thread

Field: DX1FLR on 0.9.85, with Slow PC mode on, now decoded ten 16QAM Wide C
frames in a row (about 5 kB) where 0.9.84 lost the first C burst. A 5.2 kB
message arrived intact. There was still one sound-card input loss per
session; when that loss hits a C frame, BPQ32 resends the whole 7-frame
window. The report showed the decoder peaking at 108% of a core and
"waiting for a free core". No change on the air.

- **numpy's maths library (OpenBLAS) now runs on one thread.** By default it
  starts a worker thread for every core, and idle workers spin for a while,
  competing with the sound card on a slow 4-core PC. SARA FM's matrices are
  small, so one thread is just as fast and leaves the other cores free.

## v0.9.85 — coded modes decode at half the CPU; optional "No C modes"

Field: DX1FLR on 0.9.84, with Slow PC mode on, still lost sound-card input,
but only while 16QAM Wide C frames were arriving. The QPSK Wide frames that
followed decoded cleanly. No change on the air.

- **Faster Viterbi decoder.** The branch metrics are worked out in two matrix
  products up front, the adds are done in place, and the path metrics are
  renormalised every 64 steps instead of every step. It gives the same
  output as before: a new test checks this at both code rates, from clean to
  very noisy, and all 20 test vectors still pass. Measured decode cost for
  one 632-byte frame:

  | Mode | Before | After |
  | --- | --- | --- |
  | 16QAM Wide C | 157 ms | 77 ms |
  | QPSK Wide | 70 ms | 69 ms |

  So a C-mode frame now costs about what a QPSK Wide frame costs, where
  before it was twice as much.
- **"No C modes"** (Settings > SARA Setup > Link, also on the phone page) is
  the last resort for a PC that still can't keep up. This station stops
  announcing that it decodes the coded modes, so other stations send it QPSK
  Wide / 16QAM Wide instead; a sender already in a C mode steps down on the
  next report. It's off by default. The "not keeping up" warning suggests it
  when Slow PC mode is already on.

## v0.9.84 — Slow PC mode lightens the window; hide the window and run from the phone

Field: with 0.9.83 and most other programs closed, DV1OTT and the DX1FLR
gateway still warned "not keeping up". DV1OTT's own numbers showed the SARA
FM window using 13–23% of a core, more than decoding, and freezing for up to
0.6 s. No change on the air.

- **"Slow PC mode"** (the 0.9.83 checkbox, renamed) now also:
  - redraws the meters 4 times a second with no needle swing, instead of 15
  - updates the meters, lamps and DCD text 3 times a second
  - keeps 500 lines in the on-screen log instead of 3,000 (the log files
    still keep everything)
  - lets the sound card's callback get the processor sooner when the
    decoder or the window is busy (Python thread switch interval 1 ms)

  Measured on a test PC with the window busy: the window's cost dropped
  from 3.3% to 2.3% of a core.
- **Hidden window on Windows:** start `SARA-FM.exe --headless --autostart`. It runs with
  no window, and the phone page on port 8090 controls it. Measured: 1.5% of
  a core, less than half of the normal window. The page's Setup tab has
  "Show / Hide window on the PC" and "Close SARA FM".
- `QUICKSTART_GATEWAY.txt` §14 lists the steps for a slow gateway PC: Slow PC
  mode, then hidden window, then a Pi.

## v0.9.83 — slow PCs: larger audio buffer; KISS port takeover warning

Field test DV1OTT ↔ DU3FS (0.9.79). The radio link was clean: DU3FS → DV1OTT
data carriers at 15–19 dB, and Tune approved both ways. Transfers still ran
at only 600–1,086 bps, and one message failed twice. No change on the air.

- **Slow PC: larger audio buffer** (Settings > SARA Setup > Link, also on the
  phone page). DV1OTT's PC lost sound-card input 1–6 times every 10 s while
  frames were arriving: its decoder was 30–48% busy where DU3FS's was 2–3%,
  with window freezes up to 0.6 s. Frames arrived with S/N 25–30 dB and still
  failed, with phase jumps of 50–175° where audio was missing. Each loss made
  BPQ32 resend the rest of its window (14–19 frames per session), and Auto
  bounced between 16QAM Wide C and QPSK Wide.
  - The new setting gives the sound card 4× the slack (341 ms instead of
    85 ms).
  - The "not keeping up" warning now suggests it when input was lost.
  - The station report shows which buffer is in use.
  - The cost: the level meter and carrier sense see audio up to a third of
    a second later.
- **KISS port takeover is reported.** At DU3FS, two programs kept connecting
  to the same KISS port. Each new connection silently replaced the last, so
  the program running a Winlink session was cut off mid-session, and the far
  end's polls went unanswered. Now:
  - the log says when a new connection takes over the port
  - the old one is logged as "cut off (replaced)"
  - two or more takeovers within 2 minutes say that two programs are taking
    turns, and how to fix it

## v0.9.82 — Raspberry Pi go-kit mail: LinBPQ + PAREDN Webmail

PAREDN Webmail on a phone was preferred over Pat and RadioMail, so the Pi
go-kit now uses the same setup as PAREDN's BPQ32 stations: LinBPQ keeps the
mailbox and PAREDN Webmail is the phone's mail page. No change on the air.

- **`pi/install_linbpq.sh CALL`** does three things:
  - downloads G8BPQ's LinBPQ, adding the 32-bit libraries it needs on 64-bit
    Raspberry Pi OS
  - writes a starter `bpq32.cfg` (only if there is none) with the node, the
    BBS, web pages on 8080, and the SARA FM port as in `BPQ32.cfg.example`.
    Passwords are left as CHANGEME.
  - makes LinBPQ start at boot after SARA FM
- **The phone page moved to port 8090** (`--web`, the Pi service) because
  8080 is BPQ32's / LinBPQ's own web port; field (K6IRF): it clashed with the
  BPQ32 node.
- **Mail button** on SARA FM's page (`--mail-port=3000`, on by default on the
  Pi) opens PAREDN Webmail on the same computer.
- **`docs/RASPBERRY_PI.md`** has a new section on LinBPQ + PAREDN Webmail,
  with the port plan: SARA FM 8090, Webmail 3000, LinBPQ 8080, KISS 8105.
- PAREDN Webmail itself goes to 1.4.0 so it runs on Linux too. It is a
  separate package.

## v0.9.81 — Raspberry Pi: runs with no screen, run from a phone

For low-power go-kits and small gateways. No change on the air.

- **Phone web page** (`web_ui.py`). `--web` serves a page on port 8080 with
  everything needed in the field:
  - the RX level, S/N and speed meters and the TX / RX / DCD / TCP lamps
  - the Tune answer, and the Start, Ping, Tune, Tune 10 s and TX anyway buttons
  - the target station
  - SARA Chat: direct messages, the NET room, CQ and check-in
  - the live log
  - Setup: callsign, levels, devices, PTT, DCD mode, gateway, digipeater

  Access follows the KISS "Allow from" rule (private addresses by default),
  with no password, like KISS. The page never touches the window from its own
  threads: the window takes a snapshot every 0.5 s and runs the page's
  actions itself, as 0.9.77 requires.
- **`--headless`** runs SARA FM on a virtual display (xvfb) with the web page,
  and turns dialog boxes into notices on the page. Unattended, a dialog box
  would otherwise wait forever and stop the program. **`--autostart`** presses
  Start once the settings are loaded.
- **PTT:**
  - **Pi GPIO**: a Raspberry Pi pin keys the radio through a transistor or
    opto-isolator.
  - **Serial port** setting for RTS / DTR, e.g. a Digirig on `/dev/ttyUSB0`
    or COM5. Fix: until now RTS / DTR never got a port, so they could not key
    anything.
- **`pi/install_pi.sh`** installs everything on Raspberry Pi OS Bookworm:
  - packages, plus USB-PTT, serial and GPIO permissions
  - the self-test
  - a `sara-fm` service that starts at boot
- **`pi/pat_ax25.sh`** attaches SARA FM to the Linux AX.25 stack for Pat.
- **`docs/RASPBERRY_PI.md`**: the guide, with LinBPQ (same configuration as
  BPQ32), Pat, and the Pi's own Wi-Fi hotspot for the field.
- Not yet tested on a real Pi. The modem code is unchanged, and the web page,
  headless mode and installer scripts were tested on Linux.

## v0.9.80 — open source: GPL v3, protocol specification, test vectors

No change on the air: 0.9.80 talks to 0.9.79 and earlier exactly as before.

- Licensed under the GNU GPL v3 or later (`LICENSE`, a header in every source
  file, and a line in Help > About). The protocol specification is CC BY 4.0.
- `docs/SPEC.md`: the SARA FM Protocol Specification, everything another
  implementation needs to work with SARA FM on the air.
- `test-vectors/`: 20 reference recordings (every mode, clean and noisy,
  multi-block Reed-Solomon, ping, pong, chat, and a batch with a link report),
  each with its bytes at every coding stage. `test-vectors/verify.py` checks
  them, and `tools/make_test_vectors.py` rebuilds them.
- The old README (this file) is now `HISTORY.md`. `README.md` is a short
  introduction for the public repository. The Help menu has entries for both.
- Field tested (0.9.79, DW1IRF): RMS Packet 2.2.3.0 connects to SARA FM's
  KISS TCP port with ACKMODE, the same way BPQ32 does.

## v0.9.79 — the Ping window keeps Tune's one answer

Field (0.9.78, DW1IRF): after Tune, the Ping window still only ever showed
the old wordy note ("Tune TX: TX level 10% -- data carriers 16 dB ... S/N
reads lower here than at 14% ... Link looks good."). The one-ping check sent
right after Tune replaced the new answer with it. That ping now shows the
same answer as the banner (e.g. "APPROVED: Saved for DV1UK: TX 10% ..."); the
numbers go to the log. Ordinary pings no longer say "arrives very quietly:
raise your TX level" when the other station reports clean data carriers.

## v0.9.78 — one Tune button with one answer; gateways keep one set of levels

Volunteers found Ping / Auto-Tune / Tune TX confusing: three panels of
numbers and advice that pulled both ways ("data carriers 16 dB -- clean"
next to "arrives very quietly: raise your TX level, or they raise their
volume").
- One Tune button (Auto-Tune and Tune TX in one, as Auto-Tune already ran
  both) ends with ONE answer, like VARA FM's drive calibration: APPROVED
  (saved), or the one thing to do -- TURN UP / TURN DOWN YOUR TX AUDIO,
  RAISE YOUR TX LEVEL to N%, TURN DOWN YOUR RADIO'S VOLUME, YOUR LEVELS ARE
  FINE (the other station should Tune), WEAK LINK (not a setting), NO
  REPLY. Clean data at the far end is approved even when it arrives
  quietly. The answer shows in the big banner, the Ping window and as the
  last line in the log; the numbers stay in the log. "Tune TX level only" is
  in the Settings menu.
- Gateways: Setup > "This station is a gateway: one set of audio levels for
  every caller". Until now a gateway switched to its saved levels for each
  caller it had tuned with, and kept the LAST caller's levels for everyone
  else. A gateway now keeps one set (set once with Tune); callers tune to it
  and their own levels for that gateway come back each time they connect.

## v0.9.77 — fix: remote-chat client read the window from its network thread

The real cause of the 0.9.75/0.9.76 Windows build failure: the remote-chat
client read the callsign from the window on its own network thread. Windows
Tk only allows that while the window's main loop is running; in the build's
test it isn't, so the thread died ("main thread is not in main loop") and
the test operator never connected. In the running app it would usually have
worked, but it was fragile. The callsign is now read on the window's thread
when chat is switched on, and the test enforces the rule.

## v0.9.76 — build fix for the remote-chat test on Windows

The 0.9.75 Windows build stopped at the remote-chat test ("the operator's
message goes out on the STATION's radio"; it passes on Linux). The likely
cause: its second half reused the port the first half had just closed, and on
Windows a port can be re-opened while the old one is still there. The test
now takes a fresh port, waits longer, and on a failure prints what each side
saw instead of stopping the run. The remote-chat port itself no longer uses
SO_REUSEADDR on Windows, so two SARA FM copies set to the same chat port get
"port in use" instead of silently sharing it.

## v0.9.75 — SARA Chat from another computer

Like VARA Chat with a VARA FM modem: an operator without a radio runs SARA FM
on his own PC, ticks Setup > "Chat through a remote SARA FM station" (the
station's Tailscale address, port 8180), and chats under his own callsign
through that station's radio. The station ticks "Let operators on other
computers chat through this station's radio". Remote chat has its own port,
so the station's BPQ32 keeps the KISS port, and several operators can be
connected at once. Each operator's chat (receipts, resends, held messages,
NET, files) runs on his own PC; the station only carries the frames.
Messages between the station's operator and a remote operator are passed
locally, not aired. Access follows the KISS "Allow from" list.

## v0.9.74 — B2 check only for this station's own sessions

Field (0.9.73): DX1FLR overheard part of DW1IRF's direct session with
DV1UK-10 and logged "B2 message ... data stream broken" for a message that
wasn't its own (DV1UK, the real receiver, logged it intact). Frames between
other stations are still passed to the KISS client as before, but only
sessions addressed to this station's client are checked.

## v0.9.73 — fix: 0.9.72 passed held frames on out of order

Field (0.9.72, DX1FLR): long pauses and a disconnect. When a relay arrived,
0.9.72 passed on "earlier" held direct copies first -- but it judged
"earlier" by decode time, and all frames of one burst share it. So the relay
of {UA I0} delivered I0 ahead of the UA, and {I0..I4} delivered I3 first;
Winlink Express dropped the out-of-order frames and waited on its retry
timer. Held frames now keep the order they were heard in, and only frames
heard strictly before the relayed one are passed on ahead of it.

## v0.9.72 — faster through a digipeater

Field (0.9.71, DX1PRD-2 -> DV1UK-10 via DW1IRF): a 14.7 kB message went
through intact but took 8:43, 2:13 of it waiting on retry timers.
- An answer heard direct is passed on when its relay doesn't decode. DX1FLR
  often heard DV1UK-10's acknowledgment direct, cleanly, but not DW1IRF's
  relay of it -- and SARA FM held the direct copy (v0.9.57) while Winlink
  Express waited 10-25 s to ask again. Now the held copy goes to the client
  (as the relay would deliver it) at once when the relay brings later frames
  without it, else 6 s after it was heard; a late relayed copy is then dropped,
  so the client never gets a frame twice. This also shortens the end of the
  session (FF / FQ / DISC), where the same waits added up.
- Link reports addressed to the KISS client's own callsign count. DW1IRF's
  relays to DX1PRD-2 (Winlink Express at DX1FLR) carry DW1IRF's report on how
  it hears DX1FLR, but DX1FLR only took reports addressed to "DX1FLR" -- so
  its speed to DW1IRF never rose above QPSK at 21 dB.
- A resend of a frame the digipeater was heard repeating no longer slows the
  first hop: that frame was lost beyond the digipeater. (It had dropped
  DX1FLR -> DW1IRF to BPSK for the last 2:20 of the message.)

## v0.9.71 — digipeated Winlink: gateway shows the caller to BPQ32 as direct; B2 messages checked

Field (0.9.55-0.9.70): a Winlink message through SARA FM's digipeater failed
the CMS B2 checksum ("failed to assemble correct binary image") at BOTH
gateways -- DW1IRF -> DX1FLR-10 via DV1UK and DX1PRD-2 -> DV1UK-10 via DW1IRF --
with every frame relayed intact and acknowledged. Comparing the logs: the
same message (45RUB2ULLMYU) went through DX1FLR-10 direct half an hour after
failing via DV1UK, and BPQ32 had been given exactly the same AX.25 frames,
accepted in the same order (content checksums match frame for frame). The
only difference BPQ32 saw was the digipeater in the address field.

- Gateway: a session that comes in through a digipeater is handed to BPQ32 as
  a plain direct connection; SARA FM remembers the path and puts it back on
  BPQ32's replies (reversed, not yet repeated). Same frames, same order, same
  timers -- only the address field. On by default (Setup > Digipeater >
  "Gateway: show callers that come through a digipeater to BPQ32 as
  direct"); the log says "Gateway: DX1PRD-2 connected to DV1UK-10 via DW1IRF:
  BPQ32 is shown a direct connection ...". BPQ32's log then shows the caller
  without the digipeater.
- B2 check: each Winlink message passing the bridge is followed the way an
  AX.25 receiver does (repeats and out-of-order copies dropped) and checked
  when it completes -- block checksum, length against the proposal, size
  field. The client station logs "... checksum OK -- intact (as BPQ32 /
  Winlink Express on this PC sent it)", the gateway "... (as handed to BPQ32
  / Winlink Express on this PC)". If the gateway says intact and the CMS still
  reports a checksum failure, the data was changed after SARA FM.

## v0.9.70 — no 4.5 s wait before transmitting; nothing sent after the session ends

Field (0.9.69, DX1PRD-2 at DX1FLR -> DV1UK-10 via DW1IRF):
- Pressing Start in Winlink Express took ~5 s before SARA FM keyed up, and
  almost every transmission waited "4.5 s leaving the channel to the
  digipeater's relay first". DW1IRF relays DX1FLR's frames in 16QAM, the speed
  for its next hop (DV1UK-10), which DX1FLR can't decode -- so DX1FLR never
  "heard the relay" and kept waiting for it. Now any SARA FM signal heard after
  a frame went out counts as its relay.
- After a session ended, queued data frames still went out (two BPSK frames,
  ~7 s). Once the KISS client has disconnected, its queued data and
  acknowledgments are dropped; DISC / DM / UA still go.

The relay itself worked: DW1IRF heard all seven frames of DX1FLR's window and
DV1UK received every one intact (checksums match). DV1UK-10's BPQ32 then
answered with DISC (first try) or eight FRMRs with an empty reason and a
garbled digipeater address (second try) -- that is BPQ32's side.

## v0.9.69 — a slow RA-Board is reported instead of just freezing the window

Field (0.9.68, DV1UK, two RA-Boards): "Not Responding" after Start and on a
PING. The log shows Start taking ~20 s, "Testing PTT" ~10 s per board instead
of 2 s, and a PING whose reply came 13 s later (DV1UK keyed ~10 s late). The
RA-Board (USB HID) calls were taking seconds, and while Windows answers one,
the whole program waits -- window, audio and all.

- Every RA-Board call slower than 0.5 s is recorded and logged with what it
  was and how long it took, plus what usually causes it.
- If Start takes 3 s or more, the log says how long the PTT/RA-Board part and
  the sound card part took.
- The USB scan for RA-Boards no longer runs twice each time.

## v0.9.68 — fix: the window could lock up for good on a new connection

Field (0.9.66, DX1FLR log): after a dropped session the KISS client
reconnected and SARA FM froze ("Not Responding"); the log stops on "KISS client
connected". On Windows a Tk call such as after() made from another thread is
handed to the window's thread, and the caller waits for it. The bridge thread
did that while holding the Auto-speed lock (logging the speed for the new
connection), while the window's thread was waiting for that same lock to
update the speed display -- each waited for the other forever. A slow,
busy PC makes the moment wide enough to hit.

- after() from any thread other than the window's now only queues the call;
  the window's own loop runs it within 40 ms. Nothing waits on the window any
  more.

## v0.9.67 — a frozen window leaves a record of what it was stuck on

Field (0.9.66, DX1FLR -> DV1UK-10 direct): four messages up to 10 kB went in
0:22-0:41 (64QAM Wide C on the good link); on the fifth the session dropped,
and on the retry SARA FM showed "Not Responding" and had to be closed, so no
report could be saved.

- A watchdog thread notices when the window has not updated for 8 s and writes
  what every part of the program is doing to
  logs/sara_pp_freeze_<CALL>_<date_time>.txt. It runs outside the window, so
  it works while the window is frozen. Send that file (and the sara_pp_*.log
  from the same folder, which is written as the program runs) after a freeze.

## v0.9.66 — a digipeater waits for the sender's whole burst to end

Field (0.9.65, DX1FLR -> DV1UK-10 via DW1IRF): a 218-byte message went
through; a 2.8 kB one failed twice. DX1FLR sent its 7-frame windows in BPSK
(3.4 s a frame, 0.2 s gaps). DW1IRF's channel sense read clear for a moment
between two of them and it keyed up to relay the frames so far -- in the
middle of DX1FLR's window. While relaying it couldn't hear DX1FLR, so it
missed every other frame (I6, I1, I3), and DV1UK-10 answered REJ6 over and
over.

- A digipeater now needs the channel clear for 1.2 s without a break before it
  relays (DIGI_MIN_CLEAR_S). Gaps inside a burst are 0.2 s, so it always waits
  for the sender's window to finish. The sender's own transmissions are not
  affected.

## v0.9.65 — the frame trace shows why a frame was rejected

Field (0.9.64, DX1FLR -> DV1UK-10 via DW1IRF): the digipeater path now works
(connects, CMS prompt, proposal), but every time the message itself went
out, DV1UK-10's BPQ32 answered with FRMR (frame reject) and the session fell
apart. The trace couldn't say what was rejected or why.

- FRMR is decoded: which frame it rejects, the sender's V(S)/V(R), and the
  reason (W control field, X info not allowed, Y info too long, Z bad N(R)).
- The P/F bit shows "p" on a command (poll) and "f" on a response (final),
  "p?" when the frame's C bits don't say.

## v0.9.64 — SSIDs are different stations

DV1UK, DV1UK-4 (BBS) and DV1UK-10 (Winlink gateway) are different stations,
as in VARA FM. Up to 0.9.62 SARA FM compared base callsigns when deciding
whether a relayed frame was its own echo; 0.9.63 stopped using callsigns for
that. The note added in 0.9.63 now also needs the exact callsign, SSID
included, and is worded as a note, not a warning.

## v0.9.63 — only frames this station sent count as "our frame, repeated"

Field (0.9.62, DX1FLR -> DV1UK-10 via DW1IRF): DW1IRF relayed every connect
request, but DV1UK-10 never answered. The connect went out from DX1FLR with
source callsign DV1UK (DV1UK>DV1UK-10 via DW1IRF). DV1UK's SARA FM matched the
source against its own callsign, took the relayed copy for its own frame
echoed back, and never passed it to its BPQ32.

- A relayed frame now counts as our own only if this station actually sent
  it (remembered for 3 minutes). Anything else is passed to BPQ32.
- A relayed frame carrying this station's callsign that it didn't send logs a
  warning: another station, or its BPQ32 / Winlink Express, is set to your
  callsign.

## v0.9.62 — "answer quieter" can't push a reply below -12 dB

Field (0.9.61, DX1FLR <-> DW1IRF): DX1FLR asked DW1IRF to answer quieter on
every ping for a minute; DW1IRF went 14% -> 7% -> 5% and DX1FLR still said
"clipped" -- so it wasn't DW1IRF's level. At 5% DW1IRF's SignaLink VOX barely
keyed and DX1FLR then read DW1IRF as far too quiet (-47 dBFS).

- The pinging station asks once per clipped reply it actually sees, not on
  every ping for 60 s.
- The answering station steps down at most 12 dB below its own TX level. If it
  is still called clipped there, it isn't the TX level: it says so, answers at
  its normal level again and ignores that station's asks for 10 minutes.

Results (DW1IRF -> DV1UK-10 direct, 0.9.61): 2.8-14.9 kB messages in 0:16-1:30,
against 0:23-1:38 with 0.9.55 and 0:47-2:05 with VARA FM 4.4.

## v0.9.61 — resends that can't help are skipped; the digipeater goes first

Field (0.9.60, with the new frame trace): neither the digipeater session nor
the direct one to DV1UK-10 got the message through, and the direct session
was much slower than older versions.

- Direct, DW1IRF Winlink Express -> DV1UK-10, BPSK: Winlink Express times its
  retry (FRACK) from when it hands a frame to the KISS port, not from when it
  goes on the air. A 4-frame BPSK window takes ~13 s to air, so the timer ran
  out while the window was still going out and the same frames were handed
  over again -- and aired straight behind the originals in the same key-up
  (I5 I6 I7 I0 I5 I6 I7 ...). DV1UK-10 never got a gap to answer in (it waited
  30 s for a clear channel three times); after 2 minutes it disconnected.
  Earlier a resend queued just as DV1UK-10's acknowledgment arrived was aired
  anyway (20 s of BPSK), and DV1UK-10 answered every stale copy with REJ5.
  Now a resent I frame is skipped when it can't help: the other end has
  already acknowledged it, or it was already sent since the other end last
  had a chance to answer. The log says "[skipped N resent frames ...]". SARA FM
  still sends nothing of its own; every real retry is the client's.
- Those resends also no longer count as "they missed a frame" for Auto speed
  (that wrongly put the link on BPSK for 90 s, making every window longer).
- Via the DV1UK digipeater: DX1FLR's BPQ32 answered (REJ6) the moment
  DW1IRF's window ended -- exactly when DV1UK started relaying it -- so DX1FLR
  never heard the relayed first frame (I6, six times over). A station that has
  just heard or sent frames still to be relayed now leaves the channel to the
  digipeater: up to 4.5 s for the relay to start, and while it runs, until the
  relayed copies are heard.
- Tune TX: when a quieter level gets no reply, one check ping at a level that
  answered before shows whether the other station is still listening. If it
  isn't (field: DV1UK's PC fell 3 s behind its audio during DW1IRF's sweep),
  the misses are forgotten and those levels tested again after a pause, instead
  of "57%: overdriven? 28%: too quiet" and keeping a distorted 40%.

## v0.9.60 — AX.25 frame trace in the log

Field (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.59): the 5 kB message reached the
CMS and failed again, this time "Received data stream not a correct format".
The digipeater bugs fixed in 0.9.57-0.9.59 didn't show; frames did get lost
at DV1UK (DW1IRF overdriven at 40%) and were resent by AX.25 -- but the logs
carried only sizes, so a duplicated or changed frame couldn't be traced.

- Every RX/TX line now ends with the AX.25 frames it carried, e.g.
  {I3/5 #a1f2 RR5}: I = info frame N(S)/N(R) and a checksum of its data,
  RR/REJ with N(R), SABM/UA/DISC/DM. The same frame can be followed through
  all three stations' logs, and a duplicate, a gap or a changed frame found.

## v0.9.59 — clock corrections confirmed only by a whole frame; watchdog

Field (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.58): DV1UK, the digipeater, set a
-8841 ppm "sound-card clock" correction from a burst of weak junk candidates
(estimates scattered -6000..+12000 ppm). A frame HEADER then passed while the
frame itself failed FEC -- and a header was enough to confirm the trial
(v0.9.54). DV1UK went deaf to both ends; DX1FLR's polls were never relayed
and the session died.

- Only a whole decoded frame (CRC good) confirms a clock correction; a
  header passing just keeps the trial open until its frame is in.
- Watchdog: a confirmed correction is dropped again when frames with a real
  preamble (S/N 8 dB+) keep failing and nothing has decoded for 15 s -- a
  digipeater hears several stations, and a correction right for one is wrong
  for the others. Logged as "correction dropped".

## v0.9.58 — the digipeater re-packs relayed frames for its own speed

Field (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.57): no checksum error this time,
but the session broke off. DW1IRF sent its message in 16QAM, two 282-byte
frames per transmission (562 bytes). DV1UK relayed each pair as ONE frame in
QPSK Wide, its speed toward DX1FLR -- over QPSK Wide's size limit, so DW1IRF
and DX1FLR both turned every one away ("implausible_length ... over max
frame size"), every window was resent and BPQ32 gave up.

- The digipeater now packs what it relays to fit the mode it transmits in
  (two QPSK Wide frames instead of one oversized one).

## v0.9.57 — digipeated sessions: only the relayed copy goes to BPQ32

Field (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.55): the same 5 kB message failed
the CMS B2 checksum twice, though DV1UK relayed every data frame once, in
order. Both ends also heard each other DIRECTLY (S/N 8-11 dB) and SARA FM
passed those copies on before the digipeater had repeated them -- so every
frame reached Winlink Express / BPQ32 twice -- plus each station's own frames
echoed back by the relay. A client that acts on a duplicated REJ resends a
window twice; with AX.25's modulo-8 frame numbers a stale copy can then be
taken as new data, and the reassembled message fails its checksum.

- A frame still waiting for its digipeater is no longer passed to the KISS
  client (log: "heard direct -- not passed on, the relayed copy is"), except
  when this station is that digipeater and BPQ32 does the repeating
  (SARA FM's own digipeater off, BPQ32 DIGIFLAG=1).
- Our own frames repeated back by the digipeater are no longer passed on.

## v0.9.56 — connect requests always in a sturdy mode

Field (DW1IRF -> DX1FLR-10 via DV1UK, 0.9.55): a new connection warm-started
at 16QAM Wide (the last session had ended clean in 64QAM), the connect
request failed at the digipeater and Winlink Express waited 15 s for nothing.
A SABM is ~26 bytes: it now goes no faster than QPSK Wide; the session's
data still starts at the warm-start speed.

## v0.9.55 — Tune TX tests in a mode BOTH directions can carry

Field (DU3FS -> DW3TDJ, 0.9.54): DW3TDJ heard DU3FS at S/N 28 dB, so DU3FS's
Tune TX ran in QPSK Wide -- but the replies come back in the same mode, and
DU3FS hears DW3TDJ at only 16 dB with data carriers ~7 dB. The replies failed
to decode, Tune TX reported "57%: overdriven?, 28%: too quiet" and kept 40%,
where DW3TDJ's Ping window showed DU3FS's data carriers at 7 dB (red).

- **Test mode from both directions**: QPSK Wide only when they hear us at
  16 dB+ AND we hear them at 16 dB+ with data carriers 10 dB+; else BPSK.
- **A reply that arrives but won't decode isn't blamed on the TX level**:
  twice in a row and Tune TX starts again in BPSK.

## v0.9.54 — no more false sound-card clock corrections (DW3TDJ went deaf)

Field (DW3TDJ <-> DU3FS, 0.9.53): Auto-Tune from DW3TDJ failed twice -- yet
DU3FS heard every one of DW3TDJ's pings and answered. DW3TDJ's report showed
"sound-card clock correction +15917 ppm" (1.6%), applied at 15:56:46; from
then on it decoded nothing from DU3FS. Its 60 s recording reproduces it: a
steady tone (-24 dBFS, right after DW3TDJ's own reply) can be stretched to
repeat perfectly at the preamble lag, so the clock rescue took it for a
far-off preamble. Every later frame was then warped.

- **A corrected preamble must still look like a preamble**: energy on all
  16 carriers (the tone check), and S/N of at least 8 dB in its own right.
- **A correction is a trial** until a header or frame decodes with it; if
  none does within 3 s it is undone and the buffered audio un-warped. Only a
  confirmed correction is logged.
- Regression test from the real recording (testdata/
  field_dw3tdj_tone_false_clockfix.wav): 0.9.53 decodes 1 of 3 pings and
  sets 17760 ppm; now 3 of 3 and no correction.
- Tune TX no longer prints "nan" when the starting level got no reply.

## v0.9.53 — CPU breakdown for shared gateway PCs

Field (DX1BBC: Wyse 3040 running 4 VARA FM + BPQ32, Winlink session with
DW1IRF, 0.9.52): two messages sent (7 kB at 377 bps), but a "not keeping up"
warning every 10 s while 275-byte frames arrived -- decoder "busy" 33-68%,
0.5-0.9 s behind, no audio lost. Offline the same frames cost ~2% of one
core (23 ms per second of audio), so most of that "busy" time was the
decoder waiting for a core the other programs held.

- **The decoder's own CPU work is measured** (thread CPU time) next to its
  wall-clock busy time. When it mostly waited, the warning says so: other
  programs are using the cores; SARA FM settings won't fix it.
- **Station report CPU line adds a breakdown** for the last minute: decoder
  work, window, audio/bridge/other, and time the decoder waited for a core.
- **"Fell behind" warns from 1.0 s** (was 0.5 s). Audio is only lost past
  3 s, and that is always reported.

## v0.9.52 — Ping window shows the data carriers; Tune TX explains its pick

Field (DX1BBC / DW1IRF, 0.9.51): during Auto-Tune the Ping window showed
S/N +25 dB, all green, at the louder test levels; the final ping at the level
Tune TX chose showed +16..20 dB, partly light green -- it looked as if
Auto-Tune had settled on something worse. It hadn't: at 28% DX1BBC's data
carriers arrived at 6 dB (clipped), at 10% at 15 dB. Overall S/N comes from
the repeated preamble, and a clipped signal still repeats perfectly, so that
number keeps rising with TX level; only the carriers show the distortion.

- **Third box on each side: "Data"** -- the data-carrier S/N (what Tune TX
  measures and the speed follows): green 16+ dB (fastest modes), light
  green 11+ (16QAM), yellow 7+ (QPSK), red below. Every ping now asks the
  other station for it (v0.9.14+ answer).
- **After Tune TX the window keeps its verdict** instead of just "Link looks
  good": the level chosen, its carriers, and -- when S/N reads lower than at
  a louder level -- why that's expected.

## v0.9.51 — an overdriven REPLY is recognised; "answer quieter" ping

Field (DX1BBC fresh install at TX 40%, DW1IRF Auto-Tune, 0.9.50): DX1BBC
heard and answered every ping, but each pong reached DW1IRF strong (preamble
25 dB) and clipped. The new overdrive NOTE fired, yet Auto-Tune took it as
"no reply" and changed DW1IRF's OWN TX level (40 -> 20 -> 55 -> 70 -> 85%),
which couldn't help. With DX1BBC set to 20% by hand, both Auto-Tunes worked.

- **A strong clipped frame while a ping waits for its pong = "they answered"**:
  logged as such; Auto-Tune keeps your TX level instead of changing it.
- **The next ping asks for a quieter reply** (new flag bit in the ping's
  flag byte): a 0.9.51 responder halves its reply level for that station
  (40% -> 20% -> 10%, never below 5%), says so in its log, and keeps it until
  it runs Auto-Tune / Tune TX to that station. Old stations don't recognise
  the flagged ping (they were unreadable anyway); only sent after a clipped
  reply.
- Auto-Tune's result says plainly when the OTHER station must lower its level.

DX1BBC's 60 s recording also showed the one pong it missed after tuning:
80 ms of signal, then the radio's audio muted for 0.45 s (below the hiss) --
the same mute appears with nobody transmitting. A radio setting (dual watch /
scan / battery save / squelch at threshold), not the decoder.

## v0.9.50 — Auto-Tune also tries LESS audio; overdrive warning; VOX margin

Field (DX1BBC <-> DW1IRF, 0.9.49): DX1BBC's pings at TX 40/55/70/85% all
reached DW1IRF strong (preamble S/N 20-25 dB, -5.5 dBFS) but garbled -- FEC
and header failures even in BPSK. At 20% they arrived 1.5 dB quieter and
decoded at once: the radio was clipping. Auto-Tune only ever went UP. And
DW1IRF's Tune TX kept 14% right above a level (10%) where its VOX never
keyed; DX1BBC then missed most of DW1IRF's pongs.

- **Auto-Tune first retry goes DOWN**: no reply at the start level -> about
  half of it (40% -> 20%, minimum 15%), then 55 / 70 / 85% as before.
- **Overdrive warning at the receiving station**: frames with a strong, clean
  preamble (18 dB+) that still fail to decode are counted; two in a minute
  log a NOTE asking the sender to lower its TX level. The station report's
  Receiver line shows the count ("strong but undecodable").
- **Tune TX keeps a VOX margin**: the quietest level that answered, right
  above one that got no reply at all, is swapped for the next level up when
  that one is about as clean (within 1 dB).

## v0.9.49 — about half the receive CPU; lighter meters; volunteer guide

Field (DW3TDJ, 0.9.48): the decoder used 22-24% of a core with nothing on
the air, and 81% at peak in sessions, on a slow PC -- and a Wyse 3040 gateway
box will be slower still.

- **Idle gate in the receiver**: every audio block used to re-filter and
  re-search the whole search buffer (~8x the audio received). Now a cheap
  streaming check -- a causal band filter over the new audio only, and the
  detector's own repetition test held for 192 samples -- decides whether a
  preamble could be arriving; only then (and for 1.5 s after, or while a
  frame is under way) does the full search run.
  Measured on the real DW3TDJ / DU3FS recordings: **16.9 -> 7.4 ms and
  17.5 -> 9.7 ms of CPU per second of audio**; idle flat hiss skips >80% of
  full searches. Decoding is unchanged: FM channel simulator (every path,
  CNR 6-20 dB), sound-card clock offsets, and the field recording excerpt
  all decode exactly as in 0.9.48.
- **Meters redraw only when the needle moves**, at 15 frames a second (was
  all three, 25 times a second, even at rest).
- **Quick Start section 17**: what test volunteers should do and send back
  (report from both ends, a 60 s recording when two stations can't decode
  each other, the VARA FM ping for comparison).

## v0.9.48 — fix: frames lost at the header after a clean preamble (DW3TDJ <-> DU3FS)

Field (0.9.47 recordings, Log > Record received audio): DU3FS's BPSK pings
reached DW3TDJ at preamble S/N 26 dB, -12 dBFS, clock offset only ~-500 ppm
-- yet 4 of 5 were lost with low_header_confidence. Decoding the recordings
offline showed why: the preamble detector fired **260-370 samples early**,
more than the 128-sample guard interval, so the header was read straddling
two symbols. The audio just before the preamble (the lead-in fill tone, with
a 2nd harmonic at 2060 Hz from the radio path) already correlated at the
repetition lag, so the detector's plateau began early. VARA FM's sync isn't
fooled by that; ours was.

- **Fine timing against the known preamble**: after the detector's guess,
  the receiver cross-correlates with the (receive-filtered) preamble
  waveform within +-480 samples and starts there. The real recordings: 5 of
  5 pings decode at DW3TDJ (was 1), and DW3TDJ's ping in DU3FS's recording
  decodes (was 0). A 5.8 s excerpt of the real recording is now part of the
  test suite (testdata/).
- The detector also ignores negative correlation at the repetition lag
  (a real preamble repeats in sign; a tone half a cycle out does not) --
  fewer noise candidates too.
- Header energy check limit 1.8 -> 2.05: with exact timing one clean header
  measured 1.81; a real overlap measures ~2.4.
- **BPQ32 beacons no longer count as a Winlink session**: DW3TDJ's APRS
  beacon every 5 minutes made SARA FM refuse to answer pings for 20 s
  ("Winlink session in progress -- not answering"). UI frames are now
  ignored for that.
- FM channel simulator: decoding at CNR 6 dB slightly better; no change
  elsewhere; CPU unchanged.

## v0.9.47 — tools to find out why two stations can't decode each other

Field (0.9.46, DW3TDJ <-> DU3FS): still no pings either way, VARA FM fine.
No clock correction fired, so the sound-card clock is NOT the problem. In
both directions the frames are heard and their preambles recognised, then
lost at the header/FEC stage: DU3FS turned away 10 (low_header_confidence 7,
fec_uncorrectable 3) for DW3TDJ's 12 pings; DW3TDJ turned away 15 (9 + 4 +
implausible_length 2) for DU3FS's 12. DU3FS works fine with DW1IRF; DW3TDJ
has never decoded a SARA FM frame from anyone. Something in DW3TDJ's audio
chain changes the signal between the preamble and the header -- the kind of
thing audio "enhancements" (noise suppression, AGC, loudness) or a radio's
DSP noise reduction / mic compressor do.

- **Log > Record received audio (60 s)** saves exactly what the sound card
  delivers (before RX gain) as a WAV in the log folder
  (SARA-FM_rx_<CALL>_<time>.wav), to send to the sysop for analysis.
- **A frame lost after its preamble was recognised is always logged** (no
  Verbose RX needed) with the preamble's S/N, level, measured clock offset
  and carrier spread -- rare, and exactly the clue for links like this one.

## v0.9.46 — copes with sound cards whose clock is off (DW3TDJ <-> DU3FS)

Field (0.9.45): VARA FM pinged DW3TDJ <-> DU3FS-10 every time; SARA FM never.
DU3FS's receiver turned away 19 candidates at the header/FEC stage
(low_header_confidence 15, fec_uncorrectable 4) -- one for each of DW3TDJ's
19 pings, every one with a clean preamble -- while DU3FS and DW1IRF ran a
Winlink session fine. That is the signature of a sound card running
off-frequency: cheap "USB PnP Sound Device" dongles can be 0.2-1% fast or
slow, and the receiver only tolerated about +-0.15% (1500 ppm).

- **The preamble now measures the offset** (its four identical repetitions
  slide in phase in proportion to each carrier's frequency): within +-300 ppm
  at S/N 13 dB.
- **The receiver resamples the incoming audio to undo it** -- the frame
  being received and everything after -- and re-measures on every station's
  preamble, so stations with different clocks can take turns (tested:
  +0.5%, 0, +0.5%, +0.3%, 0, -0.2%, +0.5% in a row, every frame decoded).
  A correction is only applied when it makes the preamble repeat more
  cleanly, so a noisy estimate never spoils a good frame and open-squelch
  hiss never sets one (tested).
- Every mode now decodes with the other station's sound card up to 0.5% fast
  or 0.6% slow (often 0.8%); before: 0.15%. Frames with normal clocks decode
  exactly as before (FM channel simulator, all paths and S/N levels).
- The log says when it corrects ("Sound-card clock: the station on the air
  runs 0.49% slow relative to this PC (+4935 ppm) -- corrected"), and the
  report's Receiver line shows the correction in use.
- Both ends benefit: each station corrects what it receives, so DW3TDJ's
  own off-clock card is undone at DU3FS, and DU3FS's normal signal is undone
  at DW3TDJ. Both need 0.9.46.

## v0.9.45 — fix: decoder at 100% on an idle channel

Field (DW1IRF, 0.9.44, only Auto-Tune to DV1UK): "decoder working 99-100%
of the time" with nothing else on the air; the report showed 8413
low_preamble_snr and 2073 not_preamble candidates in ~4 minutes (~44 a
second) at RX gain +20 dB. Pongs then arrived after their timeout, and 3 s
of audio at a time was skipped.

- Cause: each turned-away candidate skipped only half a symbol and waited for
  the next audio block, which adds two -- so with a candidate in every block
  the receive buffer grew to its 9 s ceiling and every block re-filtered all
  of it. Before v0.9.41 the level gate trimmed those quiet candidates away;
  loud open-squelch hiss (high noise floor) could always cause it, which may
  also be what the "not keeping up" warnings on gateways like DX1PAR and
  DX1FLR were.
- Fix: every candidate in the buffer is now handled in the same pass. Same
  stress (56 candidates a second): buffer max 0.09 s instead of 5.6 s,
  decoder 4-5% of a core instead of 25% on the test machine (100% on
  DW1IRF's). Frames decode exactly as before (FM channel simulator, all
  paths and S/N levels).

## v0.9.44 — CPU meter

- A **CPU** meter in the status bar (both views), like VARA FM's CPU gauge:
  the bar and first number are SARA FM's share of this whole PC (all cores,
  comparable with VARA's figure); "decoder N%" is how busy the receiver is
  on its one core -- near 100% it is about to fall behind. Green below 50%,
  amber 50-80%, red above (either number). Updated every second, smoothed.
- Station reports get a **CPU:** line (now, peak in the last minute, decoder
  load, number of cores) -- for comparing gateways such as the Wyse 3040
  boxes with VARA FM running alongside.

## v0.9.43 — the "not keeping up" warning says where the time went

Field (DW1IRF, 0.9.42, during a Winlink session): "decoding fell 1.0s
behind", then "3.0s skipped". Checked first: the receiver changes in
0.9.41/0.9.42 cost nothing extra -- on white noise, open-squelch FM hiss with
hum and whine, at -54 to -9 dBFS, the receiver uses the same CPU as 0.9.40
(~2% of one core here), and decoding a frame takes 0.02-0.10x its air time
in every mode. So the warning now carries its own diagnosis:

- **decoder working N% of the time** -- how long the decoder itself worked
  in those 10 s;
- **SARA FM used N% of one CPU core** -- the whole program;
- **longest window freeze** -- if SARA FM's own window stalled;
- and what that points to: the decoder too slow for this PC (use QPSK Wide
  or untick 64QAM), *other programs or Windows* holding the PC up (SARA FM
  itself wasn't busy -- antivirus, updates, browser, VARA/BPQ32, power
  plan), or the window freezing (send the report).

## v0.9.42 — field DW3TDJ/DU3FS: diagnostics, and a better tone check

- **Reports always show what the receiver did**: a "Receiver:" line with
  frames decoded this run and every candidate it turned away, by reason --
  even without Verbose RX (the DW3TDJ/DU3FS reports had nothing to go on).
- **Two RA-Boards connected**: at Start the log names the RA-Board used for
  PTT and the sound card used for audio, and says to check they are the same
  interface (DU3FS has two; audio to one radio while keying the other means
  nothing goes out).
- **Tone check (v0.9.41) made sturdier**: a candidate is a whistle if its
  carriers peak either before or after removing the radio's frequency tilt.
  Checked: every exactly-repeating tone 450-1875 Hz is caught, and no real
  preamble through any radio audio path (incl. 12 dB de-emphasis tilt) at
  CNR 6-12 dB is mistaken for one. In the FM channel simulator, frames
  decode exactly as with no tone check at all.

## v0.9.41 — hears weak and quiet stations like VARA FM; a sturdier Auto-Tune

Field (DW3TDJ -> DU3FS-10): VARA FM pinged fine (DU3FS heard DW3TDJ at
S/N +9.9 dB, VU -35 dB) while SARA FM's Auto-Tune got "no reply"; starting
from RX gain 0 and TX 40% often took a lot of knob-turning.

- **The receiver no longer drops quiet frames.** Before, a frame arriving
  below about -30 dBFS was thrown away by a fixed level gate unless the
  noise floor was quiet -- so at RX gain 0 a weak or quiet station was never
  heard and Auto-Tune had nothing to tune from (it only worked once the gain
  was already roughly right). Now only near-silence (-60 dBFS) is gated;
  noise and whistles are told apart from a real preamble by its shape: it
  must repeat (preamble S/N, as before) and spread over all 16 carriers (a
  whistle or hum sits in one or two). Measured: a BPSK ping at S/N 9 dB in
  hiss now decodes at -30, -40 and -46 dBFS input (before: lost below
  ~-30). RX gain is back to what it should be -- setting the meter, not
  deciding whether anything is heard.
- **PING and Auto-Tune ping in BPSK** when Modulation is Auto (the most
  sensitive mode, ~4 dB better than QPSK; the pong comes back in BPSK).
- **Auto-Tune raises the TX level when nobody answers**: 40% -> 55% -> 70%
  -> 85% between tries (on FM more audio = more deviation = better S/N at
  the far end), keeps the level that got a reply (Tune TX then fine-tunes
  it), and puts it back if nobody ever answers.
- **Tune TX on a weak link pings in BPSK** (QPSK Wide only when the far end
  last reported S/N 16 dB or better), so it gets replies at all.
- **Advice**: when the far end hears you quietly *and* noisily, it now says
  to raise your TX level (deviation), not "it's the radio path".

## v0.9.40 — more file data per burst on fast links

Field (DW1IRF -> DV1UK, 0.9.39, 64QAM Wide C, no errors): each burst was 4
frames of one 300-byte piece, ~0.55 s each, then ~2.7 s of turnaround for
the receipt -- about 1.6 kbps of file data, most of it preambles and waiting.

- At **16QAM / 64QAM Wide** chat now packs **two file pieces per frame** and
  sends **6 frames per burst** (3.4 kB per burst instead of 1.2 kB): about
  1.6x the file speed on a good link (~2.6 kbps of file data at 64QAM Wide C
  by the same timing). Slower modes keep one piece per frame, 4 per burst.
- Frame sizes stay inside what the receiver decodes with 200 ppm sound-card
  clock drift, measured per mode: up to 320 bytes in BPSK/QPSK/QPSK Wide,
  680 bytes in the 16QAM/64QAM modes (both checked in the test suite).
  File pieces are 280 bytes (were 300) so one piece fits every mode with
  margin.
- Multi-piece frames only go to a station whose receipts say it takes them
  (0.9.40+); a 0.9.38/0.9.39 station keeps getting one piece per frame, so
  mixed versions still work.

## v0.9.39 — chat speed: the gauge moves, and Auto climbs with the S/N

- **Speed gauge and speed line count chat traffic.** Message text and file
  pieces, sent and received, now feed the same meters as Winlink data (the
  gauge showed "idle" through a whole file transfer).
- **Auto speed for chat works like a Winlink session.** Every chat receipt
  now carries a link report (how the receiving station hears the sender:
  S/N, carrier S/N, FEC, frames lost), so a file or a long chat steps up
  QPSK -> QPSK Wide -> 16QAM ... as far as the S/N allows (64QAM only if
  "Auto may use 64QAM" is ticked), and steps down on losses or a window that
  had to be resent. 0.9.38 kept chat at QPSK Wide or below and never
  learned from chat itself. The speed gauge shows the mode to the station
  you are chatting with.
- File pieces are 300 bytes (were 200): fewer frames per file. Every chat
  frame size is checked to decode in every mode.
- A 0.9.38 station still chats with 0.9.39 (it ignores the report in the
  receipt), but speed only climbs when both ends run 0.9.39.

## v0.9.38 — SARA Chat

Keyboard-to-keyboard chat between SARA FM stations, built into SARA FM:
**Chat** button or **Chat > Open SARA Chat**. It shares the radio with a
running BPQ32 gateway -- chat frames are SARA FM's own and never reach
BPQ32 -- so a sysop can chat without stopping Winlink. Every station needs
v0.9.38 or newer to chat.

- **One-to-one chats with delivery receipts.** Each message shows
  *sending*, *sent* (on the air), *delivered* (the other station confirmed
  it) or *held/failed*. Up to 4 messages go per burst; the other station
  confirms them in one short reply; anything unconfirmed is resent
  automatically (the 3rd and 4th tries one speed step slower). Messages
  always show in the order they were written.
- **Leave a message.** A message that isn't confirmed after 4 tries is
  *held* and delivered automatically the next time that station is heard --
  on chat, a ping or Winlink traffic -- for up to 7 days, even across
  restarts. The other side sees it was held and when it was written.
- **NET room** for everyone on frequency, with **CQ** and **Check in**
  buttons; check-ins are marked in the Heard list. NET messages go once,
  without receipts.
- **Small files and pictures** (up to 32 kB) inside a chat, in 200-byte
  pieces with receipts and a CRC check; received files go to the
  `chat_files` folder with Open / Folder links in the chat.
- **Heard list**: every station heard (chat, ping or Winlink), when, S/N
  and how; the chat header shows how you hear them and how they hear you.
- **Courtesy to Winlink**: while a Winlink session is moving data, chat
  waits (receipts still go, they are short). Speed: QPSK to a station Auto
  knows nothing about, otherwise its Auto speed up to QPSK Wide.
- Unread messages show on the Chat button and in the status bar, with a
  beep. History and held messages are kept in `sara_chat.json` next to the
  program.
- Not yet: chat through a digipeater (SARA Chat goes direct).

## v0.9.37 — digipeater

A station in the middle can now relay for two stations that can't hear
each other (DW1IRF -> "DX1FLR-10 via DX1CW"). Every station on the path
needs v0.9.37 or newer. See QUICKSTART section 15.

- **SARA FM's own digipeater**: Settings > SARA Setup > Digipeater, "Repeat
  frames sent via this station". Repeats each frame whose next digipeater
  is My callsign (SSID included) or the alias, sets the AX.25 H bit
  (an alias is replaced by the real callsign), and sends the whole window
  as one burst. A relay site needs only a radio, an interface and SARA FM
  -- no BPQ32. Frames decoded twice within 3 s are repeated once; a real
  AX.25 retry (after FRACK) is repeated again, as it must be.
- **BPQ32 digipeating** (DIGIFLAG=1 on the SARA FM port) works too; SARA FM
  warns if both are on.
- **Speed, link reports and saved levels follow the radio hop**: the next
  digipeater not yet repeated (else the destination) when sending, the
  last one that repeated (else the source) when receiving. A burst for
  several hops goes at the slowest of their speeds. A link report counts
  only at the station it was meant for, so a station overhearing a relay
  no longer takes another hop's report as its own (direct links behave
  exactly as before).
- **Logs show the path**: "DW1IRF>DX1FLR-10 via DX1CW*" (* = repeated),
  "DIGI: repeating 2 frames ...", "TX (DIGI->air)", and "[our frame,
  repeated by DX1CW]" when a station hears its own frame relayed. Relayed
  frames stay out of the session retry accounting.
- The station report has a Digipeater line; the status bar says "DIGI on".

## v0.9.36 — SARA FM name, gauge title, simpler SARA Setup

- **Gauge title**: a new box next to *My callsign* in Settings > SARA Setup.
  Its text appears as a title line above the gauges in **View > Gauges
  only** (e.g. "DX1FLR-10  PAREDN Winlink Gateway - Navotas"); leave it
  empty for no title. Saved with the settings.
- **Ping/Pong Test mode removed.** SARA FM always runs as the BPQ32/KISS
  bridge; PING, Auto-Tune, Tune TX and TUNE 10s work while bridged and idle,
  as before. An old settings file with mode "pingpong" now starts bridged.
- **No Start/Stop Bridge button**: the bridge starts when you press Start and
  stops with Stop. KISS port and network-access changes take effect at the
  next Start.
- **Auto-ping** (count / interval) removed.
- **Name**: the version is now `sara-fm-0.9.36`; the Windows build is
  `SARA-FM.exe` in a `SARA-FM` folder, zipped as `sara-fm-<version>-win64.zip`;
  reports and log bundles are `SARA-FM_report_...txt` / `SARA-FM_logs_...zip`;
  the self-test is `SARA-FM Selftest.bat`. The settings file keeps its name
  (`sara_pp_settings.json`), so copying it from the old folder into the new
  one keeps your setup.
- On-air behaviour is unchanged from 0.9.35 / 0.9.34.

## v0.9.35 — saved audio levels per station

Auto-Tune to one gateway, then another, used to overwrite the first
station's levels.

- Each station in the Target list now keeps its own **RX gain and TX
  level**. They are saved automatically when Auto-Tune or Tune TX finishes
  for that Target, and by the **Save** button (which also saves the
  location).
- **Picking a station** from the list puts its saved levels back; the line
  under the Target row shows them ("Saved levels: RX +24 dB, TX 25%
  (2026-10-28)"), and the list shows them next to each station.
- A **new Winlink connection** (AX.25 connect either way) with a station
  that has saved levels uses them too -- DX1CW-10 matches an entry saved as
  DX1CW. The log says when levels change and from what.
- Stored in sara_pp_settings.json with the target list; older files load
  as before (no saved levels yet).

## v0.9.34 — "Gauges only" view next to VARA FM; radio-style meters

- **View menu**: *Full* (target row, gauges, buttons, Auto-Tune bar, log)
  or *Gauges only* -- a strip about the size of VARA FM's window (three
  meters, TX / RX / DCD / TCP lamps, status bar) to sit above or below it.
  The choice is saved.
- **Meters drawn like a transceiver's**: dark bezel, amber back-lit face,
  brown printed scale turning red at the top end, thin black needle with a
  shadow, the dark needle housing, and a caption strip underneath:
  - **RX LEVEL** (dBFS): green target band at -12 +/-4, red over -3; needle
    = live input, green marker + caption = the last decoded frame.
  - **S/N** (0-40 dB): red under 8, amber 8-12, green above; needle and
    caption = the last frame's S/N.
  - **SPEED** (0-3 kbps): current link rate and the mode Auto is using.
- **Lamps**: TX, RX, DCD and **TCP** (lit while BPQ32 / Winlink Express is
  connected over KISS), with *TX anyway*.
- **Status bar** (both views): status, DCD reason, Auto-Tune progress,
  mode.
- Fixed (v0.9.33): the bridge status line was missing from the new layout,
  so starting or stopping the bridge raised an error.

## v0.9.33 — new main window, VARA FM style

Volunteers will run SARA FM next to VARA FM and pick whichever suits the
day, so the window now works like VARA's:

- **Menu bar**: Settings > SARA Setup (callsign, mode, KISS port and bridge,
  network KISS, DCD mode, Auto 64QAM, auto-ping) and Settings > Devices
  (sound card, PTT / RA-Board / GPIO, TX delay, RX gain, TX level, live RX
  bar). Log > Save Report, Save Logs, Open log folder, Verbose RX
  diagnostics, Clear window. Help > Quick Start, README / version history,
  About. Settings are saved when a dialog is closed.
- **Main window**: Target (with location) and Modulation on top; a
  radio-style **analog RX level meter** (gauges.py: cream face, dBFS scale,
  green target zone at -12 +/-4 dBFS, red clip zone, needle with meter
  ballistics, green marker and readout for the last decoded frame); **TX /
  RX / DCD lamps**; the last frame's **S/N in large type** (green / amber /
  red); speed line; Start / PING / Auto-Tune / Tune TX / TUNE 10s; the
  Auto-Tune status bar; the log.
- Fixed: on a fresh install (v0.9.32) Modulation showed Auto but the
  program kept using BPSK until the box was changed.
- No change on the air; every control keeps its name and setting.

## v0.9.32 — volunteer-ready defaults and a clearer window

Ahead of handing SARA FM to more volunteers:

- **Defaults** (a new install with no settings file): Mode **BPQ32/KISS
  Bridge**, Modulation **Auto**, DCD **SARA-PP signals only**, TX level
  **40%** (was 80), TX delay **600 ms** (was 300 -- most PAREDN stations use
  the DX1PRD USB interface), RX gain 0 dB. Existing settings files are
  unchanged.
- **Target list**: the Target box is now a drop-down of stations
  (callsign + location), kept in the settings file. Type a callsign, enter
  its location, press *Save to list*; *Remove* deletes it. Starts with
  DV1UK, DX1CW, DX1FLR, DX1PAR.
- **Auto-Tune status banner** in large type under the buttons: yellow while
  running ("AUTO-TUNE RUNNING (1 of 2: RX gain) -- ping 2 to DV1UK..." then
  "(2 of 2: TX level) -- TX 25% (level 2 of 6)..."), green when done with
  the result (RX gain, TX level, data-carrier S/N), red if it stopped (no
  reply). Tune TX on its own uses the same banner.
- **Audio device lists** show each sound card once. Windows lists every
  card under 3-4 audio systems with different numbers; after plugging in a
  second USB interface DW1IRF ended up on the wrong copy and decoded
  nothing until a reboot. A device saved from another list is still found.

## v0.9.31 — no 3-second hold after every transmission at DX1FLR

Field (DW1IRF -> DX1FLR on 145.220): with v0.9.30, DX1FLR held DCD
~3.3 s after each DW1IRF transmission ("waited 3.2-3.8s ... channel read
-6 dBFS"); the same path on v0.9.26 ran visibly quicker. DW1IRF's frames
reach DX1FLR at -12 dBFS; when DW1IRF's carrier drops, DX1FLR's radio puts
out noise at -6 dBFS -- inside v0.9.28's 6 dB level window, so the carrier
hold (v0.9.27) read it as DW1IRF still on the air.

- The carrier hold now needs a level within 3 dB of the station's frames
  (was 6). Simulated: noise 6 dB over the frames now holds DCD 0.0 s
  (3.1 s before, matching the field); a burst with an unrecognised header
  still reads busy throughout.

## v0.9.30 — retry-time accounting per session

Field (v0.9.28 on 145.220, DX1CW / DX1FLR): the biggest cost in slow
sessions was silence -- 12-15 s with no traffic, each ended by BPQ32 or
Winlink Express giving up on a lost frame (FRACK) and polling or resending.
It took lining up log timestamps by hand to see it.

- New module session_stats.py. A **recovery** is a stretch of 4 s or more
  with no SARA-PP traffic either way, ended by a resent I-frame (same N(S),
  same contents, by either station), a poll (RR/RNR/REJ with the P/F bit),
  or a repeated connect request. A pause ended by ordinary new traffic is
  not counted.
- Each recovery logs one line, e.g.
  `Retry: 13.8s with no traffic, then DX1CW-10 polled (AX.25 retry timer)`.
- The session summary line (also in Save Report) ends with
  `retries: 8 (frames resent: 3 by us, 5 by them), 1:52 waiting on retry
  timers (24% of the session)`, or `retries: none`.
- No change on the air.

## v0.9.29 — receiver uses less than half the CPU on an idle channel

Field (v0.9.28, DW1IRF -> DX1FLR gateway): a bare test connection took over
a minute or failed. DX1FLR's PC fell 3-9 s behind on an IDLE channel and
skipped audio to catch up, over and over ("decoding fell over 3s behind,
so 3.0s of received audio was skipped"), and the first connect request of
every attempt never reached its decoder -- each connect waited out BPQ32's
retry timer at least once.

- Profiling the receiver on open-squelch FM hiss: over half of its time
  went to the band-pass filter re-deriving its fixed starting conditions
  and padding through a generic helper, on every audio block. They are now
  computed once. Same filter output (to about 1e-8), 2.2-2.7% of one core
  instead of 5.8% on an idle channel -- less than half the load.

## v0.9.28 — no 3-second pause after every reply on noisy radios

Field (v0.9.27, DX1CW <- DW1IRF): DW1IRF's frames reached DX1CW at
-30 dBFS, but when DW1IRF's carrier dropped DX1CW's radio put out noise at
-20/-21 dBFS (squelch tail / hiss). v0.9.27's carrier hold read that noise
as DW1IRF still on the air, so on nearly every turn DX1CW waited ~3.2 s
before answering ("waited 3.1s for clear channel ... channel read -21 dBFS").

- The carrier hold now counts only a level within 6 dB of the frames that
  station's signal actually arrived at. Noise 9 dB louder (DX1CW) no longer
  holds DCD; a missed header in the middle of a burst (DW1IRF) still does.

## v0.9.27 — DCD holds through a whole burst, even past a missed header

Field (v0.9.26, DX1CW -> DW1IRF, Auto in BPSK): DX1CW sent 6-frame bursts
(2.8 s frames, ~19 s keyed). Every second or third frame, DW1IRF's DCD
("SARA-PP signals only") read clear right after decoding a frame -- the next
frame's header hadn't been recognised -- and DW1IRF keyed its
acknowledgment into the middle of DX1CW's burst, destroying the next frame
each time. Simulated: one unrecognised header left that DCD deaf for a whole
BPSK frame (2.7 s).

- After direct proof of a SARA-PP station (its fill tone, a frame arriving
  or decoded), its carrier now also holds DCD for 3.5 s. The carrier is read
  by the level detector, whose threshold sits between the noise floor and
  the weakest station heard, so open-squelch hiss still doesn't trip it.
- Only proof heard since this station's own last transmission counts, so
  its own squelch tail never stretches the wait.
- DCD still clears within about half a second of the burst's end.

## v0.9.26 — steadier on slow or busy gateway PCs

Field (v0.9.24, gateway DX1PAR): "sound card input lost" 5-13 times every
10 s through whole sessions, and right after Start the decoder fell 19 s
behind. Lost input damages frames; a late decoder delivers frames after
the sender has timed out and leaves DCD deaf to the other station (it then
keys up over this one). The modem itself needs about 4% of one core of a
modern PC on any input, so this is about timing on a busy or low-power PC.

- The sound card hands over audio in 85 ms pieces instead of 21 ms (four
  times the slack before input is lost). Inside, they are cut back into the
  same small blocks, so level, DCD and decoding behave exactly as before.
- A decoder more than 3 s behind now skips ahead to live audio instead of
  falling further behind; the warning says how much was skipped.
- SARA-PP asks Windows for "above normal" priority, so the audio gets its
  turn first on a busy PC.
- The on-screen log keeps the last 2,000-3,000 lines (hours of verbose
  diagnostics slowed the whole program). The daily log file keeps
  everything.

## v0.9.25 — DCD ignores a steady tone near 1 kHz

Field (v0.9.24, DV1UK, DCD mode "SARA-PP signals only"): the lamp sat on
"busy -- SARA-PP signal" with nobody transmitting. The fill-tone detector
read +23..+28 dB at a quiet input (-48 dBFS): something at that station's
input whistles near 1 kHz (hum, sound-card whine or a carrier), close
enough to SARA-PP's 1031 Hz fill tone to pass for it. Every transmission
waited the full 30 s and an 8-minute session moved 135 bytes. (Not caused
by v0.9.24 -- the DCD code was unchanged.)

- A real fill tone never runs unbroken for more than about a second (or
  10 s for a far-end TUNE). A tone heard unbroken for 12 s is now marked
  foreign: the lamp shows "clear (ignoring a steady ~1 kHz tone)" and the
  log says so once. For the next 30 minutes the tone counts as busy only
  for its first 2.5 s each time it reappears, or when it comes back 10 dB
  louder (a station's fill tone on top). Real SARA-PP bursts and a far-end
  TUNE still read busy throughout.
- A burst left waiting for DCD when Stop was pressed is now dropped
  instead of failing with "OSError: Stream closed".

## v0.9.24 — stronger error correction: coded 16QAM / 64QAM Wide

Field (v0.9.23 vs VARA FM over the same DV1UK <-> DW1IRF path): SARA-PP
finished every Winlink session sooner (VARA spent 40-60 s connecting and
stepping through speeds), but on the weak direction (DV1UK -> DW1IRF, data
carriers 13-18 dB) VARA moved the data itself ~1.8x faster -- SARA-PP had to
stay in QPSK Wide, because plain 16QAM needs carriers of ~16 dB+.

- **Coded modes**: "16QAM Wide C" and "64QAM Wide C" add an inner
  convolutional code (K=7, the 802.11a/DVB code, rate 2/3 and 3/4) decoded
  with SOFT decisions (the receiver's confidence in every bit, weighted by
  each carrier's measured noise), interleaved across carriers and symbols,
  inside the existing Reed-Solomon code (fec_cc.py). Simulated FM channel,
  250-byte frames:
    QPSK Wide      ~2.1 kbps on air, from data carriers ~9-10 dB
    16QAM Wide C   ~2.6 kbps, from ~12-13 dB   (plain 16QAM: from ~16 dB)
    16QAM Wide     ~3.8 kbps, from ~16 dB
    64QAM Wide C   ~4.2 kbps, from ~18 dB      (plain 64QAM: from ~21 dB)
    64QAM Wide     ~5.2 kbps, from ~21-22 dB
- Auto's ladder: BPSK, QPSK, QPSK Wide, 16QAM Wide C, 16QAM Wide, 64QAM Wide
  C, 64QAM Wide. Coded modes are used only with stations that announce them
  (v0.9.24+); with older ones Auto skips those rungs. Step-ups need the
  receiver's reported data-carrier S/N: 15 dB for 16QAM C, 19 for 16QAM, 20
  for 64QAM C, 24 for 64QAM.
- On the air the coded modes use header code 2 with training-symbol patterns
  of their own. The pattern is now matched against the preamble's channel
  estimate. Offline this also fixed two old faults: the FIRST frame of a
  16QAM burst was often lost, and plain 64QAM bursts failed altogether (its
  pattern was misread when the FFT window sat near the cyclic-prefix edge).
  Wide FFT windows that sit too near that edge are now moved.
- Auto-Tune now runs Tune TX right after setting the RX gain: one button for
  both. The Tune TX button stays for TX-only.
- Speed memory files from earlier versions are ignored (the ladder changed).

## v0.9.23 — 64QAM Wide try on 21 dB carriers (experiment)

Field (v0.9.22, DW1IRF -> DV1UK): sends ran in 16QAM Wide with DV1UK
reporting data carriers of 18-23 dB (mostly 20-22, FEC 0-17%) -- never the
24 dB Auto needed for 64QAM -- while DV1UK had decoded manual 64QAM pings at
~22 dB with only 5 bytes of FEC.

- Auto now tries 64QAM Wide from carriers of 21 dB (was 24), still only on a
  spotless 16QAM run (FEC 4% or less, no losses, S/N 29+) or at S/N 33.
- In 64QAM it steps back down when carriers fall under 18 dB (was 21), and
  on any loss or heavy FEC as before; a failed try puts 64QAM on hold
  (90 s, doubling).
- Untick "Auto: 64QAM (test)" to go back to 16QAM as the top.

## v0.9.22 — 16QAM Wide only on clean carriers

Field (v0.9.21): receives much better (15.3 kB in 1:38). The one long pause
(send 3: 33 s with both DCD lamps green) was a lost acknowledgment that
DV1UK had sent in 16QAM Wide: its QPSK Wide reports were spotless at
21-23 dB, so Auto kept trying 16QAM -- but DW1IRF measures DV1UK's data
carriers at only 13-18 dB, where 16QAM needed 42-92% of its FEC.

- Stepping up from QPSK Wide to 16QAM Wide now also needs the receiver to
  report data carriers of 19 dB or better (v0.9.18+ reports carry them;
  older stations step up on S/N alone, as before). DW1IRF -> DV1UK (carriers
  21-22 dB) still runs 16QAM.

## v0.9.21 — Save Report: one small file per test run

Verbose test logs were 2-12 MB, nearly all "[rejected: low_energy ...]" and
"[rejected: low_preamble_snr ...]" lines (the receiver noting quiet audio or
noise 10-20 times a second).

- New **Save Report** button (next to Save Logs): writes
  SARA-PP_report_<CALL>_<date>_<time>.txt on the Desktop -- station info,
  the Winlink/BPQ32 session summaries, a count of every kind of rejected
  candidate, then this run's whole log WITHOUT those two noisy kinds.
  Field logs: 9.3 MB -> 61 kB, 2.6 MB -> 85 kB. Every other line (frames,
  speed changes, link reports, lost frames, carrier checks, warnings) is kept.
- Save Logs (the full zip) is unchanged, for when something goes wrong.

## v0.9.20 — interference doesn't drag Auto down to BPSK

Field (v0.9.19, DV1UK-10 -> DW1IRF): receives 3 and 4 took 3:19-3:24
instead of ~1:10. Every lost frame was a long one (306-317 bytes on the
air) at the link's normal ~20 dB, and the frames that arrived showed every
data carrier clean -- in BPSK as well as QPSK Wide. That's interference
hitting frames, not a weak signal. Auto still stepped down to BPSK, whose
3 s frames are hit even more often.

- Losses while the receiver reports clean carriers (12 dB or better) and
  light FEC (25% or less) now stop at QPSK Wide. A weak signal (low S/N),
  heavy FEC or poor carriers still step down as before.

## v0.9.19 — Auto remembers each station for hours, and across restarts

Field (v0.9.18, DV1UK-10 -> DW1IRF): after a ~40 minute break between test
sets, Auto had forgotten that QPSK Wide works better than narrow QPSK with
DW1IRF (its memory lasted 30 minutes), so every receive started in narrow
QPSK again -- 43 of 47 frames -- and ran slower than in v0.9.17.

- What Auto learns about a station (which modes worked, which failed, where
  the last session ended) now lasts 6 hours instead of 30 minutes. The
  first report of a new session still corrects a wrong start.
- It is also saved to sara_pp_speed.json next to the program (when a
  Winlink/BPQ32 session ends and when SARA-PP closes) and loaded at start,
  so a gateway restart doesn't forget it. Delete the file to start fresh;
  build_exe.bat leaves it out of new builds.

## v0.9.18 — 64QAM Wide (experimental)

Goal: sessions past 2,000 bps on clean links. After Tune TX, DW1IRF's data
carriers reach DV1UK at ~22 dB -- close to what 64-QAM needs.

- **64QAM Wide**: 6 bits per carrier on the 18 Wide data carriers, 50% more
  than 16QAM Wide. Two full AX.25 frames take ~0.72 s on the air instead of
  ~1.04 s. Simulated FM channels: decodes from ~29 dB preamble / ~23 dB
  data-carrier S/N, clean from ~32 / ~25.
- On the air it uses header code 2 (as 16QAM Wide) with its own training
  symbol; the receiver tells them apart by which pattern gives a smooth
  channel estimate. Stations announce "I decode 64QAM" (CAP_QAM64), and
  Auto never sends it to one that hasn't -- so 64QAM is only used between
  two v0.9.18+ stations.
- Link reports now also carry the median data-carrier S/N (an 11th byte
  that older versions ignore). Auto steps up from 16QAM to 64QAM only when
  the other station reports carriers at 24 dB or better (S/N 33, or a
  spotless run at 29+), and back down when carriers fall under 21 dB, S/N
  under 28, or on losses / heavy FEC.
- "64QAM Wide" can be picked by hand for tests, and the "Auto: 64QAM (test)"
  box next to Modulation turns it off for Auto (saved in settings).
- The verbose link-report line shows the reported carrier S/N.

## v0.9.17 — reach QPSK Wide sooner on a weaker clean link

Field (v0.9.16, DV1UK-10 -> DW1IRF, a weaker day: 19-21 dB): every report
was spotless (FEC 0%, 7 ok / 0 lost), but under the 21 dB step-up from
narrow QPSK, so receives sat in QPSK for 45-80 s per session before a probe
moved them to QPSK Wide, and every new connection started in QPSK again.

- Spotless QPSK reports at 17 dB+ now try QPSK Wide (which decodes from
  ~12 dB), like spotless Wide reports at 22 dB+ try 16QAM Wide.
- Spotless tries wait 15 s in the mode (was the 45 s probe wait); the
  wait still grows after a failed try.
- A session that ENDED spotless in a mode starts the next connection in
  that same mode ("last session ended spotless in QPSK Wide"), not one
  below.

## v0.9.16 — receives can reach 16QAM Wide on a clean, quieter link

Field (v0.9.14 after Tune TX, DV1UK-10 -> DW1IRF): DV1UK's QPSK Wide frames
arrived spotless -- every carrier clean at 17-19 dB, FEC 0%, 0 lost -- but
at 22-25 dB preamble S/N, under the 27 dB Auto needs to step up to 16QAM
Wide (which decodes from ~22 dB). Every receive stayed in QPSK Wide.

- Three spotless reports in a row (FEC 4% or less, no losses) at 22 dB or
  more now try the next mode up, on the probe timer ("trying faster: QPSK
  Wide spotless ..."). A try that fails doubles the wait, and below 24 dB
  puts the faster mode on hold as before.
- 16QAM Wide steps down below 20 dB S/N (was 23); losses or heavy FEC
  still step it down at any S/N.
- After Tune TX, one ordinary ping at the level kept refreshes the Ping
  window (it showed the last, deliberately quiet test ping).

## v0.9.15 — Tune TX works with VOX

Field (v0.9.14, DW1IRF with a SignaLink on VOX): at the quietest test
levels (9%, 6%) the VOX never keyed, three unanswered pings ended Tune TX
as "no reply", and the good measurements at 35-13% were thrown away.

- A quieter level that gets no reply at all now ends the sweep, and the
  levels already measured are used and shown. The table lists it as
  "no reply (too quiet to key VOX, or to be heard)".
- "No reply" is reported only when the other station never answered.

## v0.9.14 — Tune TX

Field (v0.9.12-13, DW1IRF -> DV1UK-10): frames arrived at 30-38 dB on the
preamble but only 9-13 dB on the data carriers (the DISTORTED warning), so
16QAM Wide sat at its limit. SARA-PP sets the transmit audio level itself,
so it can now find the right one.

- New **Tune TX** button (next to Auto-Tune): pings the Target in QPSK Wide
  at the current TX level, one step louder when there's room, then 3, 6, 9
  and 12 dB quieter -- two pings each. The other station's PONG reports the
  data-carrier S/N for each ping; the log lists every level, and the
  loudest one within 1 dB of the cleanest is saved (the current level stays
  unless another is at least 2 dB cleaner). If the carriers read the same
  at every level, the log says TX level isn't the cause.
- Both stations need v0.9.14 (older versions don't answer a Tune TX ping).
  Ordinary PING, Auto-Tune and all Winlink traffic are unchanged and work
  with older versions.
- The red "CLIP" on the input meter no longer shows while transmitting:
  that was the station's own TX audio leaking into its input, not receive
  clipping (field: DX1BBC on every TX).

Also recommended (no new version needed): RESPTIME=500 on the SARA-PP port
in BPQ32 -- see BPQ32.cfg.example.

## v0.9.13 — Auto skips narrow QPSK when QPSK Wide does better

Field (v0.9.12, DW1IRF <-> DV1UK-10): sends were good (10 kB in 1:08, QPSK
Wide), but receives from DV1UK ran mostly in BPSK, and sessions often
stalled ~20 s right after connecting. DW1IRF heard DV1UK's two lowest
carriers (562/656 Hz) at only 5-7 dB, so narrow QPSK frames used 40-100%
of their FEC or were lost -- often DV1UK's first reply, which Winlink
then retried ~20 s later. QPSK Wide doesn't use carriers that low and
reported FEC 0-8% on the same link, but Auto had to pass through the
failing QPSK to reach it, and v0.9.12's holds kept it in BPSK.

- Auto keeps 30 minutes of each mode's link reports per station. When
  narrow QPSK has been clearly more troubled than QPSK Wide (a loss or
  FEC 40%+ in a quarter more of its reports), the ladder skips QPSK:
  BPSK <-> QPSK Wide, a troubled QPSK goes to Wide instead of BPSK, and a
  new connection starts in QPSK Wide ("QPSK Wide has worked better than
  QPSK with this station").
- Links where narrow QPSK is fine are unchanged.
- Auto-Tune's noise warning is clearer when background noise is as loud
  as the signal, and suggests closing the squelch or DCD "SARA-PP
  signals only".

## v0.9.12 — no stalls from a failing mode or a noisy channel

Field (v0.9.11, DW1IRF with Winlink Express <-> DV1UK-10, VHF): the first
message went through, the second never did. Two causes in the logs:

- DW1IRF's QPSK frames reached DV1UK at preamble S/N 40 dB but only ~6 dB
  on the carriers (distorted) -- BPSK arrived clean, QPSK never did.
  Every clean BPSK report stepped Auto straight back to QPSK, the next
  7-frame window was lost, and the session sat 25-35 s in a FRACK wait
  (5 times in one message); every new connection started in QPSK.
  Now a mode that fails before giving one clean report (at S/N under
  24 dB) is put on hold -- 90 s, doubling on each repeat up to 10 min:
  no step up, probe or new-connection start in it until then. The log
  says "QPSK on hold 90 s". A clean report in that mode clears it.
- DV1UK waited 10-30 s for a "clear channel" while nobody was
  transmitting (noise floor 1 dB under the signal, "carrier detected by
  spectrum") -- each wait another stall. During a session (a SARA-PP
  frame decoded in the last 60 s), DCD Auto now transmits after 8 s of
  "busy" that has no SARA-PP signal in it; the log adds "busy but no
  SARA-PP signal: local noise or interference?". A real burst from the
  other station (its frames decoding, its fill tone) is still waited out,
  and outside a session the full 30 s wait is unchanged.

## v0.9.11 — no deaf spells from noise claiming a fast mode

Field (DV1UK gateway <- DW1IRF with a SignaLink, VHF, 4-6 km): DV1UK
rejected 17 "16QAM Wide" headers at preamble S/N 3-11 dB claiming 450-810
bytes. Each was noise, but the receiver waited ~1 s for it -- deaf to real
frames meanwhile. 16QAM needs ~19 dB.

- A header claiming a mode its preamble is far too weak for (QPSK < 5 dB,
  QPSK Wide < 8, 16QAM Wide < 14) is rejected at once
  (snr_too_low_for_mode) -- and counted as a lost frame for the link
  report, so a real fade still steps Auto down.

## v0.9.10 — uploads reach 16QAM Wide sooner

Field (v0.9.9): no collisions, 9.7 kB sent in 0:52 (1:33 in v0.9.8), but
uploads spent much of each session climbing: K6IRF sent 45 of its 135 data
frames in 16QAM Wide, the gateway all 103. Each session restarted at QPSK
and needed 2 clean reports per step, and a report arrives only once per
window. Downloads hid this: the handshake gives the gateway its reports
before the bulk data starts.

- **One clean report steps up** when it is 2+ dB above the step-up S/N
  with FEC <= 10% (otherwise 2 reports, as before).
- **A new connection within 30 min of a session that ended clean** starts
  one step below where that session ended (e.g. QPSK Wide after 16QAM);
  one good report takes it back up. After losses, or a long gap, it still
  starts fresh at QPSK.

## v0.9.9 — the gateway's own squelch tail no longer cuts its yield short

Field (v0.9.8): no losses, no step-downs, only 3 frames missed (23 before),
but both 9.7 kB sends ran ~1:35 vs ~0:52 receives. Each stalled ~30 s at
the end: after its acknowledgment, BPQ32 sent one more 19-byte control frame
~1.5 s later, just as K6IRF started its next (last) window -- both lost,
then Winlink's ~30 s retry timer. The 6.5 s control yield should have held
that frame, but it ended after ~0.5 s: the channel read "busy" from
DW1IRF's own squelch tail right after its transmission.

- In the yield, a SARA-PP signal (fill tone / frame) still ends it at
  once; any other "busy" only after YIELD_SELF_TAIL_S (1.2 s).

## v0.9.8 — frames that never reached the decoder; Auto ignores those resends

Field (v0.9.7, K6IRF -> DW1IRF sends 2:10-2:38 vs ~0:52 in v0.9.4):
DW1IRF decoded every frame it locked onto, but many of K6IRF's frames --
often the first data frame of a window -- never reached its decoder
(low_preamble_snr rejections right where their preamble arrived). Winlink
resent whole windows (15.7-20 kB on air for a 9.7 kB message), and each
resend made Auto step down (once 30 ms after stepping UP), so the resends
went out slower still.

- **Receiver**: after a candidate whose "preamble" doesn't repeat
  (low_preamble_snr) it moves on half a symbol, not four -- four could
  jump over a real preamble starting just after it. Test: a fake repeated
  symbol right before a real frame, 15/20 -> 18/20 decoded.
- **Auto**: a resend while the other station's latest report is clean and
  strong no longer steps down (a frame that never reached their decoder,
  or a lost acknowledgment, isn't fixed by a slower mode).

## v0.9.7 — sends back to v0.9.4 speed; transmit gaps made visible

Field (v0.9.6, K6IRF <-> DW1IRF): sends slowed (9.7 kB 0:52 -> 1:15-2:07).
That path's narrow carriers run ~14 dB below the preamble yet decode
cleanly; v0.9.6's +8 dB offset dropped its reports to 21-23 dB, under the
24 dB "strong" mark, so resent frames walked Auto down to BPSK. Also 23 of
K6IRF's frames never reached DW1IRF's decoder (0 in v0.9.4; the modem is
unchanged), with K6IRF's PC losing input audio at the same time.

- CARRIER_SNR_OFFSET_DB 8 -> 14; distortion warning at an 18 dB gap.
  DV1UK's distorted signal (gap ~20) is still reported ~22 dB and warned.
- Transmit-audio underruns are counted and reported ("transmit audio ran
  dry N times") in the PC-not-keeping-up warning.

## v0.9.6 — distorted signals reported honestly

Field (DV1UK -> DU3FS, v0.9.5): DU3FS read DV1UK's frames at a 27-31 dB
preamble S/N while its carrier check measured only 1-11 dB on the data
carriers; ~half the QPSK frames were lost, yet Auto kept "trying faster
again: S/N 28 dB". The preamble S/N compares four identical repetitions,
so a signal distorted the same way each time still reads clean.

- **Link reports** use min(preamble S/N, median carrier S/N + 8 dB) --
  unchanged on healthy links (carriers run ~8 dB below the preamble
  figure), honest on distorted ones, so Auto stops probing faster there.
- **Carrier check warns** when the preamble reads 14+ dB above the
  carriers: the signal is distorted (TX audio too loud / clipping, or a
  steady tone in the band), not weak.

## v0.9.5 — network KISS never locks out this PC

Field (DV1UK): with "Allow network KISS clients" on and only a Tailscale
address in the list, the gateway's own BPQ32 (127.0.0.1) was refused every
30 s -- the gateway was off the air while the setting was on. This PC
(127.x, ::1) is now always allowed; the list only controls other computers.

## v0.9.4 — 16QAM Wide: a faster top speed for strong links

The v0.9.3 field carrier checks show 18-26 dB per-carrier S/N (error-vector
based, so real radio distortion included) on every Wide carrier, and the
links run 28-32 dB preamble S/N -- room for a denser constellation.

- **16QAM Wide** (header code 2, once the retired narrow 8PSK): QPSK Wide's
  22 carriers, training symbol, pilots and tracking, 4 bits per carrier
  (72 bits/symbol, 2x QPSK Wide), Gray-coded per axis. Simulated (field-
  shaped and FM channels): every frame decodes from ~22 dB preamble S/N,
  fails below ~19; survives 300 ppm clock drift and mid-frame dropouts;
  sensitive to TX overdrive (2x clipping breaks it -- keep TX level so the
  far end reads in target).
- **Two AX.25 frames per OFDM frame** in 16QAM Wide (MAX_BATCH_BYTES_QAM16
  560): one preamble, no gap. A 7-frame window: ~8.8 s in QPSK Wide ->
  ~4.4 s; with the field's ~2.2 s per-window overhead, ~1.6x on big
  transfers.
- **Auto**: ladder BPSK -> QPSK -> QPSK Wide -> 16QAM Wide. Up from Wide
  after 2 clean reports at >= 27 dB; down below 23 dB or on any loss/heavy
  FEC. Only to stations that say they decode it: link reports gain a 10th
  byte (capabilities) that v0.9.0-v0.9.3 ignore; a 9-byte report means
  "no 16QAM" -- mixed versions keep working, topping out at QPSK Wide.
- Older receivers (v0.7.1-v0.9.3) reject a 16QAM frame instantly
  (invalid_modulation), never misread it. "16QAM Wide" is also selectable
  manually (testing only -- the other station must run v0.9.4+).

## v0.9.3 — reply yield by frame type

Field (v0.9.2, 8 runs): download wrap-up (last data -> disconnect) fell
from 33-39 s to 14-16 s, as intended. One upload still collided at the
end: BPQ32 answered ~4.3 s after K6IRF's last frames and Winlink's next
control frame went out at 4.5 s. The longer yield also held the gateway's
consecutive BPQ32 text lines ~2 s each.

- **Two yields** (audio_io.reply_yield_s): a burst of AX.25 control frames
  only (RR/RNR/REJ, DISC, UA... -- every collision seen so far was one)
  yields CONTROL_REPLY_YIELD_S 6.5 s; a burst carrying I-frames keeps
  REPLY_YIELD_S 2.5 s. Both end at once when the other station is heard.

## v0.9.2 — quicker disconnect after downloads; log files named by station

Field (v0.9.1, 10 runs): no lost frames in either direction, no BPSK, no
audio warnings. But every one of the 5 downloads ended with a collision:
K6IRF acknowledged BPQ32's last frame, Winlink Express's next frame went
out when the 2.5 s reply yield ran out, and BPQ32's reply started ~3.1 s
after K6IRF's transmission -- both keyed within ~0.1 s, both frames lost,
~20 s wait for the retry.

- **REPLY_YIELD_S 2.5 -> 4.5 s.** Still ends at once when the other
  station's carrier is heard or a frame from it is decoded, so normal
  turn-taking isn't slowed; only an unanswered station waits longer.
- **Session log files** are now logs/sara_pp_<CALL>_YYYY-MM-DD_HHMMSS.log,
  one per program run (new one at midnight or on a callsign change); a
  file started before the callsign loaded is renamed for it. Save Logs
  still collects the last 3 days, old-style names included.

## v0.9.1 — long BPSK frames lost on a busy PC; Auto stops getting stuck slow

Field (v0.9.0, run 12): the gateway's BPSK frames reached K6IRF at S/N
33-36 dB, yet 17 of 27 failed FEC or vanished (every other frame of a
window missing, the rest with random +-180 deg "drift"), while K6IRF
decoded 236 of 237 Wide frames and the gateway decoded K6IRF's BPSK fine.
Auto read the losses as a bad link, went to BPSK and stayed ~5 minutes.

- **Decoder off the sound-card callback** (audio_io._rx_worker): the
  callback now only measures levels (DCD stays live) and queues the audio;
  a decoder thread does the rest, so a slow decode can't make the sound
  card drop input. The callback used to re-filter and re-search the whole
  growing buffer on every 21 ms block while a frame arrived -- work that
  grew with frame length (BPSK 2.8 s worst).
- **Receiver waits cheaply** (OFDMReceiver.poll): a frame that passed the
  header checks and is still arriving isn't re-processed until all of it
  is here. Measured: BPSK 13% -> 2% of real time on the test machine.
- **Audio health in the log**: sound card input overruns and decoder lag
  over 0.5 s produce a warning (at most every 10 s).
- **Auto**: losses reported at S/N >= 24 dB never step below QPSK (not a
  noise problem; also applies to BPQ32 resends after a strong report).
  In a slower mode for 45 s with a strong enough signal for the next one,
  Auto tries one step up ("trying faster again"); a probe that fails within
  30 s doubles the wait (up to 180 s). An AX.25 connect (SABM) either way
  starts that station fresh at QPSK, like reconnecting in VARA FM.

## v0.9.0 — Phase 2: automatic speed selection; KISS ACKMODE

VARA FM changes speed during a session; it runs its own ARQ, so it knows
which blocks failed. SARA-PP sits under AX.25 (BPQ32 / Winlink Express
own the acknowledgments), and the field showed one station can't judge how
it is heard from how it hears (K6IRF heard DW1IRF cleanly while DW1IRF
struggled with K6IRF's Wide frames). New module link_adapt.py:

- **Link reports.** Each bridge burst carries, after its AX.25 frames, a
  9-byte report for the station it's addressed to: mode, frames ok/lost,
  median preamble S/N, worst and average FEC use (% of capacity). Batches
  carry explicit frame lengths, so receivers since v0.5 never see it (it
  never reaches BPQ32). Lost frames (fec_uncorrectable/crc_fail at S/N
  >= 5 dB, not during our own TX) are charged to the station heard in the
  last 20 s; rejects now always feed this, logging still only if verbose.
- **Per-station speed controller**, ladder BPSK -> QPSK -> QPSK Wide,
  start QPSK. Down one step at once on a reported loss, FEC use >= 60%,
  or S/N below 11 dB (QPSK) / 16 dB (Wide); up one step after 2 clean
  reports with S/N >= 15 (BPSK) / 21 (QPSK) and FEC <= 25% -- hysteresis
  4-6 dB. After a step down: further downs held off 8 s (rest of the old
  window), ups 30 s. Reports about another mode are ignored.
- **Retransmission detection** (older peers): BPQ32 resending the same
  I-frame (same N(S) and contents within 90 s) steps down -- unless a clean
  report arrived AFTER our last transmission (then their ack was lost).
  Without reports Auto never goes above QPSK; it creeps back to QPSK
  after 90 s clean.
- **"Auto" Modulation**: bridge traffic per destination callsign; pings,
  Auto-Tune and TUNE use QPSK. Mode changes are logged with the reason;
  the speed line shows "Auto: <mode> to <station>".
- **KISS ACKMODE** (BPQ32 KISSOPTIONS=ACKMODE): command 0x0C frames carry
  a 2-byte id; SARA-PP echoes it once the frame has actually been
  transmitted (merged batches matched by content), and acknowledges
  everything outstanding if a transmission fails so BPQ32's own timers
  retry. FRACK then counts from transmission (BPQ32.cfg.example: try
  12000). An older SARA-PP ignores ACKMODE frames, so upgrade first.
- **Receiver**: Wide gets its own size limit (MAX_RX_DATA_BYTES_WIDE 420):
  the largest AX.25 frame (8 digipeaters) + report is 415 bytes on air in
  Wide (391 in BPSK/QPSK) -- the 8-digipeater case already exceeded 400 in
  Wide since v0.8.3.

**Simulated with the real modem, receiver, reports and controller** (two
stations, 7-frame windows of 236-byte frames, AX.25 go-back-N, link S/N
30 -> 17 -> 9 -> 30 dB, 34 windows):

| | delivered | bps | link survives |
|---|---|---|---|
| Auto | 46.4 kB | 684 | yes -- Wide at 30/17 dB, BPSK at 9 dB, back to Wide |
| fixed QPSK Wide | 40.0 kB | 740* | no -- 0 of 56 frames at 9 dB |
| fixed QPSK | 40.3 kB | 606* | no -- 1 of 56 at 9 dB |
| fixed BPSK | 49.1 kB | 468 | yes |

(*average over the windows it ran; a real AX.25 session would have
disconnected after 5 windows with nothing delivered.) Auto: Wide from the
3rd window; at 9 dB two lost windows (Wide, QPSK) then BPSK; back to Wide
four windows after the link recovered.

Compatibility: no change to the waveform; reports are invisible to older
versions; fixed modulation settings behave exactly as before.

- link_adapt.py: new. kiss.py: CMD_ACKMODE. bpq_bridge.py: ACKMODE,
  on_client_frame hook. audio_io.py: finalize_payload hook (after merge,
  before encode). ofdm_core.py: Wide size limit. sara_pingpong.py: Auto,
  reports, controller, speed line. BPQ32.cfg.example, QUICKSTART 14.
- test_offline.py: +34 checks incl. ACKMODE over a socket and a short
  two-station simulation with the real modem (306 without a display).

## v0.8.9 — real error messages; PTT can't stay stuck

*Package update (same program):* the Windows build stopped at 273 passed /
1 failed -- "a 7-frame window goes out under ONE key-up -- sent=7,
key-ups=1". The check also required PTT to have been released, but checked
the moment the 7th frame was reported sent; PTT is released after the
150 ms closing tone, which hadn't finished on that PC. A test timing flaw,
not a program fault: the test now waits for the release and prints it.
Reproduced with a slowed closing tone (releases=0 at the old check point,
1 about 0.3 s later); the fixed test passes under the same slowdown.

**Field (v0.8.8, K6IRF):** SARA-PP stopped working and the radio's PTT
stayed keyed until the program was restarted. The console showed only

    NameError: cannot access free variable 'e' where it is not associated
    with a value in enclosing scope   (sara_pingpong.py line 1021, "TX error")

Two bugs together:

1. **Lost error messages.** Six places logged errors with
   `self.after(0, lambda: self._log(f"...{e}"))`. Python deletes `e` when
   the except block ends; the lambda runs later on the GUI thread, so the
   real error was replaced by a NameError. Now `_report_error()` formats the
   message and traceback immediately (traceback also into the daily session
   log). A test scans every module for this pattern.
2. **PTT left keyed.** A transmission failed (most likely a USB hiccup on
   the RA-Board -- RF in the cabling was seen earlier), and the PTT-OFF HID
   write failed too. PTTController.ptt_off() had already cleared its
   "keyed" flag BEFORE the write, so every later release was skipped; the
   CM108 layer then skipped "on" writes too. Only a restart (which reopens
   the board and sends OFF) cleared it.

**Fixes:**
- CM108 writes check the result, retry 3 times, and on a stale handle
  REOPEN THE SAME BOARD by USB path -- never "the first board found" (a
  station with two RA-Boards must not key the other radio). ptt_off/ptt_on
  always send their command.
- PTTController keeps PTT marked keyed until a release succeeds
  (`release_failed`), so the next release really retries.
- PTT watchdog in the GUI: while a release has failed and nothing is
  transmitting, retry every second; warn every 15 s ("PTT release is
  FAILING -- the radio may be stuck transmitting ..."); log when released.

Tests with a fake RA-Board: one failed OFF write -> retried, released; a
release that keeps failing -> PTT stays marked keyed, watchdog retries,
released when USB recovers; with two boards, the other is never opened.

No on-air change; interoperates with v0.8.x.

## v0.8.8 — Save Logs button

DU3FS gateway now runs v0.8.7 on UHF, with volunteers testing. Field
logs used to be copied out of the window by hand, files had to be found in
folders, and some arrived named for the wrong station.

- **Every log line is also written to logs/sara_pp_YYYY-MM-DD.log** next
  to the program (one file per day, header with version and UTC offset),
  so nothing is lost when the window closes or the program crashes.
- **"Save Logs" button** (next to TUNE 10s, always available): one zip on
  the Desktop (OneDrive Desktop too; else next to the program), named
  SARA-PP_logs_<CALLSIGN>_<YYYY-MM-DD_HHMM>.zip, holding station_info.txt
  (version, callsign, mode, modulation, DCD mode, devices, PTT, TX delay,
  RX gain, TX level, KISS settings, noise floor, DCD state, time zone),
  log_window.txt, the last 3 days' session logs, the ping/pong CSV, the
  settings file, and the crash log / self-test result if present. Opens
  Explorer with the file selected and says to attach it. Nothing is sent
  anywhere automatically.
- build_exe.bat also removes the build PC's logs folder from the zip.

No on-air change; interoperates with v0.8.x.

- log_bundle.py: new (SessionLog, make_bundle). sara_pingpong.py: button,
  _station_info(), _save_logs(). QUICKSTART section 13.
- test_offline.py: +8 checks (264, no display).

## v0.8.7 — yield until the reply is heard; millisecond log times

**Field (v0.8.6, hand-timed):** sends 1133/1159 bps and receives
1084-1212 bps; all carrier checks clean, no audio-glitch losses. Two
problems remained:

1. **8.3 kB send took 2:01 (551 bps): two collisions.** 22:37:28 --
   DW1IRF sent a 19-byte frame 2.0 s after its previous transmission,
   just past the 1.5 s yield, as K6IRF keyed up its next window: the
   window's first frame was lost (decode error at normal drift and S/N)
   and AX.25 resent the rest. 22:37:54 -- K6IRF's final frame overlapped
   DW1IRF's transmission ("hissing"); nothing moved until K6IRF's poll 45 s
   later. One-second log stamps couldn't time the second one.
2. **Fifth message stopped; cured by lowering TX power.** K6IRF logged
   signals 5-7x stronger than anywhere else in the session plus garbled
   headers and a lost frame at excellent S/N: consistent with RF getting
   into the audio/USB cabling at full power. QUICKSTART: ferrite chokes.

**Changes:**
- REPLY_YIELD_S 1.5 -> 2.5 s, but the yield ends as soon as a complete
  frame from the other station has been received after our TX ended
  (REPLY_HEARD_MARGIN_S excludes our own echo). Timing test: nothing heard
  -> 2.55 s; reply already received -> 0.28 s (turns aren't slowed).
- Log timestamps now carry milliseconds.

No on-air change; interoperates with v0.8.x. (Source restored from the
v0.8.6 release zip; git history restarts at v0.8.6.)

## v0.8.6 — glitch-proof tracking on strong frames; single TX report

**Field (v0.8.5, both station logs):** hand-timed against v0.8.4, all in
QPSK Wide. Receives improved as predicted by acknowledgment batching:
~1065-1089 -> ~1104-1296 bps (+18-20%); the logs show K6IRF's 7
acknowledgments going out as one frame ("TX 121 bytes (7 frames)").
The 2.9 kB send also improved (933 -> 1123 bps), but the 5.7 and 8.4 kB
sends were slower (1020/1066 -> 872/836 bps).

Two separate findings explained the sends:

1. **Reporting bug (v0.8.5):** a merged frame was logged -- and counted in
   the speed meter / session summary -- once per merged item ("TX 265
   bytes (7 frames)" x3 in the same second; DW1IRF received it once). The
   GUI passes a bound method as the TX callback; each reference is a new
   object, and de-duplication compared identity. Inflated the TX kB
   figures, not the traffic. Fixed (equality).
2. **A real lost frame:** de-duplicated, the 8.4 kB send still needed 47
   large data frames vs 33 in v0.8.4 -- 14 resent. DW1IRF lost one: S/N
   28.7 dB, fec_uncorrectable, drift +150 deg where its neighbours read
   ~-34: a ~180 deg jump mid-frame. AX.25 go-back-N then resent the rest
   of the window, more than once.

**Cause, simulated:** a few audio samples dropped or repeated mid-frame (a
USB sound card / Windows audio hiccup) shift every later symbol's timing;
each sample becomes ~12 deg of phase SLOPE across the band (the field jump
~= 15 samples). Up to 8 samples decoded; 16 killed every frame in every
mode. Narrow tracking (one common correction) couldn't represent a slope;
Wide's line fit used phase angles that wrap at +-180 deg.

**Fix -- phase-line tracking (receiver only):** pilots weighted by channel
magnitude, phases UNWRAPPED across frequency, a straight line (common
phase + slope) fitted and applied; a symbol that straddles a glitch or is
hit by a burst doesn't fit a line and is skipped (FEC repairs its bytes).
Glitch survival: narrow up to ~48 samples, Wide ~32 (was 8); two glitches
per frame fine; clock drift on strong frames: all modes 8/8 at 500 ppm
(narrow QPSK used to fail at 200).

**Weak links unchanged, deliberately:** side by side with the old tracker
at the decoding edge, any slope term cost frames (BPSK 8 -> 4-7 of 16,
QPSK 10 -> 5-7) -- 4 noisy pilots can't measure a slope, and it often
looks like a jump. So narrow modes use phase-line tracking only on frames
with preamble S/N >= 15 dB (TRACK_SLOPE_MIN_SNR_DB); below that they are
bit-for-bit the pre-v0.8.6 tracker (equal at every edge level: 14/8/1 and
16/15/10 of 16). Wide keeps slope tracking always (as validated; it's used
on strong links).

Disconnect: on the air the closing takes ~11 s after the last data frame
(final acknowledgment window + FF/FQ/DISC/UA); further time before a
gateway session is fully free isn't visible in SARA-PP's log.

No on-air change; interoperates with v0.8.x.

- ofdm_core.py: `_robust_track()`, SNR-gated `_track_pilots()`, Wide uses
  the shared tracker. audio_io.py: merged-frame callback de-dup by equality.
- test_offline.py: +5 checks, 8PSK drift test restated (254, no display).

## v0.8.5 — acknowledgment batching (Phase 1 of the speed plan)

**Field (v0.8.4):** six transfers (three each way) all completed in
QPSK Wide at ~1000 bps; cleaner disconnects; one 16.8 s hold-off was a
non-SARA-PP signal on the frequency (loud, no SARA-PP preamble) -- DCD
correctly waited it out. Every carrier check clean (18-22 dB per carrier
on the K6IRF -> DW1IRF path that used to struggle).

**Where a transfer cycle's time goes** (one 7-frame window, Wide):
~8 s data (1.6 kB), ~3.4 s for the 7 acknowledgments, ~1.5 s key-ups
and turnarounds -- ~13 s, ~1000 bps. Winlink Express acknowledges each
data frame separately; those 19-byte RR frames queue up while DCD holds
the station during the other side's window, then went out as SEVEN OFDM
frames, each with its own preamble and gap.

**Change:** at burst time the engine merges consecutive queued batches
(`bpq_bridge.merge_batches`) -- same modulation, AX.25 order preserved,
within the same 250-byte MAX_BATCH_BYTES cap the coalescer uses (so no
frame is longer on the air than the drift tests validated). 7
acknowledgments: 7 frames / 3.5 s -> 1 frame / 1.4 s, cutting ~2 s from
each ~13 s cycle: expect roughly 15-20% more throughput in every
modulation. No on-air format change: receivers have always unpacked
multi-frame batches, so this works with v0.7.x stations too.

**Speed plan** (from the VARA FM comparison): 1) acknowledgment batching
(this); 2) automatic Wide/QPSK/BPSK selection + KISS ACKMODE; 3) a 16QAM
Wide level for strong links (carrier checks show 18-22 dB per carrier,
plausibly enough); beyond -- a 9600-port mode and/or SARA-PP's own
large-block ARQ, where VARA-like level-3 rates live.

- bpq_bridge.py: `merge_batches()`. audio_io.py: burst-time merging,
  `_requeue_front()`. sara_pingpong.py: enables merging in bridge mode.
- test_offline.py: +5 checks (249, no display).

## v0.8.4 — yield to the reply; BPSK bridge warning

**Field (v0.8.3), K6IRF <-> DW1IRF BBS, both in QPSK Wide for uploads:**
5546 B in 46 s, 10683 B in 1:25, 16388 B in 2:20 (~940-1000 bps); two
downloads 5722 B in 43 s and 16940 B in 2:23. Two earlier downloads
stalled -- and the BBS was transmitting **BPSK** then (its Modulation
setting); the smooth ones came right after it switched to Wide.

**BPSK stall:** a 7 x 256-byte BPSK window is ~21.3 s on the air (QPSK
11.8, Wide 8.9) -- longer than BPQ32's FRACK (20 s), which starts when
BPQ32 hands the frames over. Every window timed out and was resent; the
resends kept the BBS transmitting almost continuously, K6IRF's DCD held
its acknowledgments (up to 30 s), and more timeouts followed: one
download ran 17 minutes / 40 kB. Not a Wide problem; the real fix is
KISS ACKMODE (BPQ32 starts FRACK when a frame actually goes out) --
planned with automatic speed selection. For now SARA-PP logs a warning
when a bridge starts in BPSK; QUICKSTART says use MAXFRAME 3 for BPSK.

**Talk-over collisions:** at the end of one download the BBS sent FQ,
K6IRF acknowledged, then K6IRF got a second short frame to send ~1 s
later -- exactly when the BBS sent its DISC. Both keyed up together,
both frames were lost, and the BBS's 23 s timeout made the hang-up take
~45 s. AX.25 takes turns: when one station stops, the other usually
answers within ~0.5-1 s; a NEW transmission in that gap sees a clear
channel (the reply hasn't keyed up yet), and the 0-0.3 s CSMA jitter
can't separate two stations reacting to the same moment. The logs show
this pattern ~46 times in one test (1-s resolution, so approximate);
each one on a control frame costs a 15-23 s FRACK stall.

**Fix -- yield to the reply:** a new transmission waits until
REPLY_YIELD_S (1.5 s) after our own last transmission ended, unless the
other station's reply shows on DCD first, in which case the normal DCD
wait holds us until it ends. Timing test: second frame 0.3 s after our
first, reply on air 0.6-1.6 s -> our key-up at ~1.75 s, no overlap
(before: ~0.3 s, on top of the reply). Bulk transfers are unaffected
(the next window follows the other side's acknowledgment). Pings/pongs
skip it. Not counted as a carrier-sense wait in the log.

The normal 4-6 s after a transfer before the link is free is the closing
exchange itself (FF, FQ, DISC, UA: several over-the-air turns) -- also
true of older versions and other half-duplex modems.

No on-air format change; interoperates with v0.8.3.

- audio_io.py: `REPLY_YIELD_S`, `_yield_to_reply()`, `_last_tx_end`.
- sara_pingpong.py: BPSK bridge warning. QUICKSTART section 12.
- test_offline.py: +3 checks (244, no display).

## v0.8.3 — Wide moved up the band; smaller Wide FEC blocks

**Field (v0.8.1/0.8.2), K6IRF -> DW1IRF BBS, QPSK Wide:** a 2966-byte
message went through in 22 s; a 6000-byte one choked three times at the
same point. The per-carrier check answered the band question -- it was
the LOW end, not the top:

| carrier | bit errors | S/N |
|---|---|---|
| 469 Hz | 1.4-2.5% | ~4 dB |
| 562 Hz | 4.6-6.3% | ~5 dB |
| 656-750 Hz | ~0.1% | 7-8 dB |
| 1.0-1.9 kHz | 0% | 10-14 dB |
| 2531 Hz | 0.3-0.8% | 7-8 dB |

(DW1IRF -> K6IRF: only 469 Hz slightly weak.) Radios commonly high-pass
the audio below a few hundred Hz to keep CTCSS tones out.

The choke: each 6000-byte attempt sent 21 x 275-byte frames, then a final
211-byte frame -- rejected fec_uncorrectable at +29 dB every time. The
275-byte frames (277 data bytes) got TWO Reed-Solomon blocks, 24 repairs,
and needed 4-12. At <= 231 data bytes a frame got ONE block, 12 repairs,
and the 211-byte frame needed more. A retransmission is identical, so it
failed the same way each time. (The 2966-byte message happened to end on
a 181-byte frame that squeaked through with 9.)

A channel shaped to the measured per-carrier S/N (field_channel_dw1irf.py,
calibrated so Wide's repair counts match the field's) reproduces it:
v0.8.2 Wide 20-22/24 frames decoded, median 4.5-8 repairs.

**Changes (Wide only -- narrow QPSK/BPSK unchanged, bit for bit):**
- Band 656-2625 Hz (bins 7-28): 22 carriers, pilots at both edges and
  every 7th, 18 data = 36 bits/symbol (QPSK 24, v0.8.0 Wide 40).
- Wide FEC blocks hold at most 160 data bytes (`WIDE_MAX_BLOCK_DATA`),
  so 161-231-byte frames get two blocks; shorter and longer frames are
  unchanged. fec.py takes the block size as a parameter.

**Measured (simulation):**
- Field-shaped channel: 24/24 at 275/211/181 bytes, median 1 repair.
- 3 dB worse than the field: Wide 15-19/24, QPSK 23-24/24 -- Wide has
  less margin; it is for strong links.
- FM channel: like QPSK to CNR 8 on speaker audio; on the 9600 port its
  dependable floor is ~CNR 10 (QPSK ~8).
- Drift: phase-slope tracking 8/8 to 400 ppm (QPSK fails at 200).
- 7 x 256-byte window 8.9 s (v0.8.0 Wide 8.2 s, QPSK 11.8 s).

**Compatibility:** v0.8.3 Wide is not compatible with v0.8.0-0.8.2 Wide
(both test stations must upgrade). QPSK/BPSK interoperate with all
v0.7.x/v0.8.x stations as before.

- ofdm_core.py: Wide band/pilots, `WIDE_MAX_BLOCK_DATA`, `fec_block()`.
- fec.py: `max_block_data` parameter. field_channel_dw1irf.py: new (tests).
- QUICKSTART section 12 rewritten. test_offline.py: 241 (no display).

## v0.8.2 — duplicate-callsign warning; clean distribution zips

**Field (v0.8.1):** pings between the two test stations went unanswered
in every modulation, on v0.8.1 at either or both ends. The software path
was verified (a decoded PING produces a PONG in BPSK, QPSK and Wide, and
the PONG decodes), and K6IRF's log showed why: it received PINGs "from
K6IRF" with sequence numbers it never sent (restarting at seq 1, at
-38/-28 dBFS -- not its own loud echo), labelled "own TX heard locally".
Both stations had My callsign = K6IRF -- nobody was DW1IRF, so nobody
answered, and each took the other's pings for its own echo. Settings
(including the callsign) live in sara_pp_settings.json next to the
program, so copying a SARA-PP folder between PCs copies the identity.

- A PING from our own callsign whose sequence number we didn't send in
  the last 20 s is flagged "[ANOTHER station is using YOUR callsign]",
  with a log warning and a one-time pop-up. Our real echo stays quiet.
- build_exe.bat deletes per-station files (settings, logs, self-test
  result, crash log) from dist\SARA-PP before zipping, so a build PC's
  identity never ships to other stations.
- QUICKSTART: don't copy SARA-PP folders between stations.

No on-air change. test_offline.py: +4 checks.

## v0.8.1 — per-carrier check; Wide pilot weighting

**Field (v0.8.0), K6IRF <-> DW1IRF BBS:** QPSK worked throughout (four
messages, 557-778 bps sessions). QPSK Wide: the first two messages went
through, the third stalled on three attempts (sessions of 5-6 minutes
sending 18-30 kB for one message -- retransmissions), and a final Wide
run reached 1004 bps, the fastest yet. The logs showed:
- K6IRF -> DW1IRF, large Wide frames: 100% needed FEC repair, median 15
  bytes, up to 24 -- the FEC limit (12 per block x 2). Frames just past
  it can't be fixed, the sender retransmits, and Winlink Express sits
  with its progress bar at the end. Overall S/N was +29 dB, drift
  moderate -- not a weak link. QPSK on the same path: 48% repaired,
  median 3 bytes.
- DW1IRF -> K6IRF, Wide: 15% repaired, median 1 byte -- clean.
So Wide works over the air, but this one direction (K6IRF's transmit
path or DW1IRF's receive path) damages some carriers. A simulated 15 dB
roll-off above 2.5 kHz reproduces the signature (median 15 bytes, ~40%
of frames failing), so the top edge is the leading suspect -- but not
proven, so the band is left alone until field data says which carriers.

**Per-carrier check.** After a frame decodes, re-encoding the corrected
data gives the exact transmitted bits, so each data carrier's raw bit
errors and S/N (error-vector power vs the ideal point) are measured.
Frames from OTHER stations are accumulated and every 20 frames of a
modulation the log shows every carrier (Hz: bit errors / S/N) and names
the weakest -- e.g. a simulated 2.5 kHz roll-off is flagged as
"2531 Hz (13.2%, S/N -10 dB)".

**Wide pilot weighting.** The phase-vs-frequency fit now weights each
pilot by its channel magnitude. With the radio's low end rolled off (the
375 Hz pilot buried), the equal-weight fit skewed every carrier: 0/12
frames decoded; weighted, 11/12. Top-edge losses are dominated by the
lost data carriers themselves, which the carrier check will locate.

No on-air change; Wide interoperates with v0.8.0.

- ofdm_core.py: `_equalized()`, `_carrier_stats()`,
  `DecodedFrame.carrier_stats`, weighted `_track_pilots_wide()`.
- sara_pingpong.py: `_note_carriers()` / `_log_carriers()`.
- test_offline.py: +5 checks (234, no display).

## v0.8.0 — QPSK Wide (Phase 1): more carriers, ~25% faster transfers

VARA FM uses more carriers as conditions allow. Phase 1 adds a
selectable **QPSK Wide** mode; Phase 2 (automatic selection) can follow
once field results are in. (8PSK, tried in v0.5.11, packed more bits per
carrier and needed a cleaner channel than FM audio gives; Wide keeps
QPSK's robustness per carrier and adds carriers.)

**Is the band there?** The FM channel simulator measured per-carrier S/N
within a few dB of today's band out to ~2.7 kHz on both the speaker
(pre/de-emphasis) and 9600-port audio paths. Real radios' TX audio
filters/limiters aren't modelled, so the top edge stays at 2.625 kHz
pending field tests.

**Layout:** 25 carriers on bins 4-28 (375-2625 Hz) vs 16 on 5-20
(469-1875 Hz); 5 pilots (both edges) + 20 data carriers = 40 bits/symbol
vs 24. Frame: [preamble x4][header][Wide training symbol][data...]. The
preamble and header are unchanged (narrow), so detection and every
header check are untouched; header modulation value 3 = QPSK Wide (a
receiver without Wide support rejects it instantly as invalid_modulation
-- never misreads it). The training symbol gives the channel estimate
for the new outer carriers. Wide data is demodulated from a separately,
wider-filtered copy of the buffer; detection keeps the narrow filter.

**Drift tracking:** a sample-clock mismatch rotates higher carriers
more, so Wide fits phase vs frequency across its pilots instead of
narrow mode's single common correction. Measured (256-byte frames):
Wide survives 300 ppm (8/8) where QPSK, and Wide with a common
correction, fail at 200 ppm. (Narrow mode is unchanged here; giving it
the same tracking is a candidate for a later version.)

**Measured:**
- 256-byte frame 1.41 s -> 0.89 s; 7-frame window 11.8 s -> 8.2 s on the
  air (~30%); with turnarounds, large transfers ~25% faster. Shorter
  windows also give Winlink Express's 15 s FRACK more margin.
- FM channel, frames in open-squelch hiss: Wide decodes like QPSK down
  to CNR 8 dB on speaker and 9600 audio, needing ~1 dB more at the edge.
- DCD: Wide carriers reach the 2.3-2.9 kHz band Auto DCD's spectrum
  check uses; a Wide transmission could look idle, the open-squelch
  noise floor learned it, and idle hiss then read busy 100% (speaker
  audio). Fixed: a second containing a SARA-PP signal (fill tone or a
  frame arriving) is never treated as idle -- now 1% on all paths.

**Compatibility:** both stations need v0.8.0 to use Wide; everything
else is unchanged, and v0.8.0 interoperates with v0.7.x in BPSK/QPSK.

- ofdm_core.py: `MOD_QPSK_WIDE`, `WIDE_BINS/PILOT_POS/DATA_POS`,
  training symbol, `extra_symbols()`, wide demod + phase-slope tracking.
- audio_io.py: noise floor never learns from seconds with a SARA-PP
  signal. sara_pingpong.py: "QPSK Wide" option; self-test covers Wide.
- QUICKSTART section 12. test_offline.py: +10 checks (229, no display).

## v0.7.7 — VARA-style DCD; minimum preamble S/N

**Field (v0.7.6):** with squelch open, a test station would not transmit
-- its DCD read busy. VARA FM, on the same radios (open squelch, or the
9600 port), keeps its DCD green; its DCD can be overridden; and pings
ignore it.

**Investigation.** The FM simulator gained realistic radio audio paths
(flat; speaker/accessory with pre/de-emphasis -- the usual RA-Board
hookup; narrow speaker; 9600 data port). De-emphasis reshapes open-
squelch hiss a lot (in-band/above-band ratio ~+11 dB instead of ~+2,
hiss 14 dB louder than a SARA-PP transmission) -- yet v0.7.6 still showed
0% false busy on all four paths with STEADY hiss. Real hiss isn't steady:
hiss swelling +-6 dB made Auto read busy ~35% of the time. The field
failure is plausibly that (or something else the model lacks), so rather
than tune detectors blind, DCD now works like VARA's:

- **DCD lamp** (green clear / yellow busy, with the reason: level,
  spectrum, SARA-PP signal).
- **DCD Mode:** Auto (as before); **SARA-PP signals only** -- busy only
  when a SARA-PP station is audible: its fill tone (lead-in, gaps, tail;
  detected from the same FFT, tone bin vs neighbours) or a frame that
  passed every header check still arriving. Hiss of any shape can't trip
  it (swelling hiss: 0%), it detects real bursts on every audio path
  (speaker and 9600 port, CNR 10: 99-100%); it won't hold off for voice
  or other modes. **Off** never waits.
- **Transmit anyway** button: releases a busy DCD for 3 s.
- **PING, PONG, Auto-Tune and TUNE ignore DCD**, as in VARA.
- **Stuck-busy diagnostic:** busy 15 s with no SARA-PP frames heard logs
  what each detector read (level vs threshold, spectrum vs baseline, fill
  tone) and suggests "SARA-PP signals only".

**Receiver fix found on the way:** simulated FM voice on the channel made
the receiver commit to four bogus "frames" (48-370 bytes, each leaving it
deaf for that long) with preamble S/N of -12.9 to -60 dB -- the weak-
signal rule only covered claims over 4 s. Every candidate now needs
preamble S/N >= 2 dB (`RX_MIN_PREAMBLE_SNR_DB`), checked before the
header is read. Measured: weakest real frames that still decode ~4.8 dB
(BPSK; QPSK ~9.5); noise candidates never above -1.2; voice -12.9 or
lower. Voice now causes 0 bogus waits.

No on-air change; compatible with v0.7.4-v0.7.6 stations.

- audio_io.py: `DCD_MODES`, fill-tone detect, `sara_busy()`,
  `dcd_state()`, `override_dcd()`, `transmit(ignore_dcd=)`, TUNE ignores
  DCD. ofdm_core.py: `receiving_frame()`, `RX_MIN_PREAMBLE_SNR_DB`.
- sara_pingpong.py: DCD row, pings/pongs ignore DCD, saved DCD mode,
  stuck-busy diagnostic. fm_channel.py: audio paths.
- QUICKSTART section 11. test_offline.py: +10 checks (220, no display).

## v0.7.6 — open-squelch radios: carrier detect by spectrum

Many PAREDN gateways run their radio with squelch at zero, so VARA FM's
input gauge shows activity. Then the radio outputs loud hiss whenever
nobody transmits, and a carrier QUIETS it. To test this properly a
realistic FM channel simulator was added (`fm_channel.py`: transmitter
FM at 5 kHz deviation, RF noise at a chosen CNR, 16 kHz IF, phase
discriminator, 3 kHz radio audio). It reproduces a strong carrier's audio
(correlation 0.90 against the radio-filtered reference), and with no
carrier its hiss arrives ~9 dB LOUDER than a real SARA-PP transmission.

Measured with v0.7.5 on an open-squelch radio:
- Decoding is fine: frames decode at CNR 8-30 dB; 5 minutes of loud hiss
  produced no false frames and no noise candidates.
- Carrier sense was BLIND: the other station's bursts were seen as busy
  0% of the time, strong or weak -- every open-squelch gateway would
  step on incoming bursts. And once a burst had been heard, the noise
  floor (quietest second of the last minute) became the QUIETED
  transmission, so idle hiss then read busy ~75% of the time.

Fixes:
1. **Spectral carrier detect**, the radio noise-squelch principle: FM
   hiss is strongest at high audio frequencies, so with no carrier the
   band above SARA-PP's signal (2.3-2.9 kHz) is full of hiss; any
   carrier quiets it while the signal fills 0.4-1.95 kHz. In-band /
   above-band ratio (median): open-squelch hiss ~+2 dB; SARA-PP bursts
   +17..+27 dB (CNR 12-30), +10..+13 (CNR 6-8); squelch-closed sound-
   card hiss ~0; mains hum ~+16 -- so it is judged against the station's
   own idle baseline (lowest 1-s average over a minute), +8 dB, and OR'd
   with the loudness rule.
2. **Noise floor learns only from idle-sounding seconds** (spectrum near
   its baseline), so quieted transmissions can't become the "floor".
3. **Clipping counts only while a carrier is present**: open-squelch hiss
   that clips is harmless, and "lower the radio volume" advice would
   weaken real signals.

Result (simulated, two 7-frame bursts each): open squelch CNR 30/12/8 dB
-- bursts seen busy 100%, idle hiss 0%, key-up detected within 0-64 ms,
14/14 frames decoded; closed squelch (with and without mains hum)
unchanged. Long waits in the log say "carrier detected by spectrum".

No on-air change: compatible with v0.7.4/v0.7.5; any station whose radio
runs open squelch needs v0.7.6.

- audio_io.py: `spectral_ratio_db()`, `spectral_busy()`, `level_busy()`,
  idle-only noise floor, carrier-gated clip tracking, `last_wait_by`.
- fm_channel.py: new (tests). sara_pingpong.py: wait note.
- QUICKSTART_GATEWAY.txt: open-squelch notes.
- test_offline.py: +8 checks (210 without a display).

## v0.7.5 — network KISS access for remote testing

Until now the KISS server listened on 127.0.0.1 only. For remote testing
(running Winlink Express on one PC against another station's radio over
Tailscale, the AREDN mesh, or a LAN) the bridge can now listen on the
network. No change on the air: fully compatible with v0.7.4 stations;
only a station that should accept remote clients needs it.

KISS has no authentication -- whoever connects can transmit on the radio
under any callsign -- so the design is conservative:
- **Off by default** ("Allow network KISS clients", bridge mode). Off =
  127.0.0.1 only, exactly as before.
- **Allow-list**, default `private`: this PC, Tailscale (100.64.0.0/10),
  AREDN/LAN (10/8, 172.16/12, 192.168/16). Public internet addresses are
  refused unless listed (IPs or CIDR ranges, e.g. `private 44.0.0.0/8`).
  Typos are reported, not ignored.
- **No hijacking.** Previously ANY new connection replaced the current
  client -- harmless on localhost (lets BPQ32 reconnect after a restart),
  but on a network a stray connection or port scan would silently
  disconnect a gateway's BPQ32. Now a connection from a DIFFERENT address
  is refused while a client is connected ("already serving ...", logged);
  a reconnect from the SAME address still takes over, so BPQ32 recovery
  and a remote tester's reconnect both work.
- Starting the bridge with network access logs this PC's IP addresses,
  the allowed ranges, and a no-password warning. Refusals are logged but
  don't overwrite the status line (which keeps showing who's connected).
  Settings are saved; the controls lock while the bridge runs.

Steps for operators: QUICKSTART_GATEWAY.txt section 10.

- bpq_bridge.py: `start(host, allow)`, `parse_allowlist()`,
  `ip_allowed()`, refusal rules.
- sara_pingpong.py: network controls, start logic, saved settings.
- test_offline.py: +7 checks (202 without a display), incl. live
  sockets from stand-in remote addresses.

## v0.7.4 — field-test candidate: shorter in-burst gaps (+13% per window)

**Both stations must run v0.7.4.** An older receiver stays deaf for the
whole post-decode cooldown and would miss frames 2-7 of every burst.

**v0.7.3 field results:** the ping window and Auto-Tune graphics worked
as intended. The DW1IRF-side failures traced to that station's radio
receive audio, not SARA-PP:
- 13:54-13:55: DW1IRF's carrier sense held its pings 30 s on a steady
  -29 dBFS signal while K6IRF's log shows K6IRF transmitted NOTHING in
  that window -- sustained audio from DW1IRF's own radio (squelch opening
  on noise, or another signal on frequency).
- 14:09: K6IRF decoded both of DW1IRF's pings and sent PONGs; DW1IRF
  decoded neither. After the re-tune, with RX gain unchanged, K6IRF's
  frames arrived 15 dB hotter (-2 dBFS) -- radio volume/squelch changed.
- Over 5 minutes after Auto-Tune, K6IRF's level at DW1IRF drifted from
  -12 to -24 dBFS with no gain change, while K6IRF heard DW1IRF at a
  steady -43 dBFS throughout. S/N stayed +22..+38 dB (link fine).

**Throughput, measured from the logs:**
- Downloads (BBS -> client): windows of 7 x 256-byte frames, one every
  2.0 s. Seven is the AX.25 maximum (MAXFRAME <= 7), so this direction
  already sends the most frames per window the protocol allows.
- Uploads (Winlink Express -> BBS): windows of 4 x 148-byte frames --
  Winlink Express's own packet length (~128) and max-frames (4) settings.
  ~512 bytes per round trip vs ~1,650 for downloads: over 3x as many
  turnarounds. A settings change in Winlink Express, not code (see
  QUICKSTART_GATEWAY.txt section 8).
- In each window, ~0.5 s per frame was a filled gap required by the
  receiver's post-decode cooldown.

**Change:** the receiver no longer goes deaf during the 0.35 s cooldown.
It keeps searching but only ACCEPTS a preamble with S/N >= 4 dB, and
stays silent about anything else -- as before. The cooldown exists for
squelch-tail noise bursts, which have no repeating structure: over 643
candidates of five noise kinds (white/radio hiss, clicks, hum, fill-tone
tails) the highest preamble S/N was -1.2 dB. Real frames repeat their
preamble exactly (field: +20..+40 dB; the weakest still-decodable QPSK
frames ~8 dB). A first threshold of 10 dB lost 3 of 28 weak-link frames,
so it was lowered to 4.

With that, the in-burst gap drops from 0.5 s to 0.2 s. Gap chosen by
measurement at the edge of usability (S/N ~9 dB, 336 frames each):
0.5 s 232, 0.3 s 250, 0.2 s 241, 0.12 s 223 decoded (spread ~+/-10),
and a check that the S/N rule itself caused none of the losses. A
7 x 256-byte QPSK window: 13.5 s -> 11.7 s on the air (~13%).

- ofdm_core.py: `COOLDOWN_ACCEPT_SNR_DB`; cooldown searches silently.
- audio_io.py: `BURST_GAP_S` 0.5 -> 0.2.
- test_offline.py: +3 checks (194 with a display).

## v0.7.3 — receiver edge-ringing fix; pings answered while bridged; graphical ping window

**Field results with v0.7.2** (two Winlink downloads via K6IRF-10): both
completed. The signal-anchored carrier sense worked: every long wait now
logged e.g. "channel read -13 dBFS vs busy above -23" -- real traffic
(DW1IRF's bursts) 10 dB over the threshold, no false busy. Session 2 lost
26 s to ONE lost frame: K6IRF missed the BBS's 95-byte proposal, polled,
and BPQ32 (which resends on its own FRACK timer, not on a poll) waited it
out.

**Why that frame was lost -- an artifact of the receiver itself.** At
that moment K6IRF's receiver was waiting on a noise candidate claiming a
plausible 382-byte BPSK frame (valid FEC length, under the 400-byte cap,
3.4 s -- just under the weak-signal rule's 4 s), and the real frame
arrived inside that wait. Investigation (not the first guess -- a
noise-relative gate raise was tried, measured, and dropped because it
hurt weak frames in band-limited noise while barely helping): the
receiver band-pass filters its whole buffer on every poll, and the filter
rings at the buffer's freshly trimmed oldest edge -- measured +10 dB in
the first 64 samples, gone by one symbol. Idle polling trims and
re-filters constantly, so that edge kept looking like a frame start: in
simulated white hiss (K6IRF's case: +31 dB RX gain on sound-card hiss)
EVERY noise candidate past the energy gate sat at buffer position 0, 12-15
dB above the true noise.

**Fix:** every buffer trim keeps one symbol of pre-roll before the point
it used to cut at, and after a trim the preamble search starts past it --
the same audio position as before, so no real preamble is missed or
misaligned (the very start of the audio stream, never trimmed, is still
searched from sample 0). Measured through the real engine receive path:
white hiss at -34 dBFS, noise candidates reaching header decode 44 -> 0
in 4 minutes; weak real frames decode exactly as before in both white and
band-limited noise.

**Pings answered while bridged to BPQ32**, like VARA FM. Recognising a
ping among AX.25 traffic must never misfire (a misread data frame would
silently drop out of a Winlink session); the batch format's first byte
equals MSG_PING, so `protocol.is_pingpong()` requires two genuine,
space-padded callsigns where a batch always has a 0x00/0x01 length byte.
Checked: 0 of 23,940 random AX.25 batches matched. Pings and pongs are
handled by SARA-PP and never forwarded to BPQ32; a ping is answered only
when no session data has moved for 20 s (otherwise logged as received,
not answered), and the PING / Auto-Tune buttons now work in bridge mode
under the same rule.

**Graphical ping window**, modelled on VARA FM's: two towers (you on the
left, the other station on the right), "You hear <them>" boxes (S/N,
level after RX gain) and "<They> hear you" boxes (S/N, their raw input,
from the two-way report), colour-coded with the same thresholds as the
text verdicts. Opens on PING / Auto-Tune, beside the main window; shows
round trip, "No reply", and Auto-Tune's advice; has its own Ping /
Auto-Tune / Close buttons.

Also: the PONG reply thread and the bridge's per-frame TX logging no
longer read Tk variables from worker threads (fragile in Tkinter).

- ofdm_core.py: `EDGE_GUARD`, pre-roll on every trim, guarded search;
  S/N in `fec_uncorrectable` diagnostics.
- protocol.py: `is_pingpong()`. ping_window.py: new. tuning.py: box
  colours.
- sara_pingpong.py: bridge ping handling, session courtesy, ping window,
  thread-safety fixes.
- test_offline.py: +15 checks (193 with a display, 191 without -- the
  window render test is skipped where no display exists).

## v0.7.2 — busy threshold anchored to the received signal

**Field results with v0.7.1** (three Winlink downloads via K6IRF-10):
runs 1 and 3 completed (5108 bytes in 1:56; 5064 bytes in 1:46, the
message itself at 5054 bytes/min, ~674 bps -- close to the v0.6.1 best),
each needing just one REJ. The v0.7.1 protections were visibly working:
no transmission larger than one 256-byte frame (cap enforced), 12
invalid-modulation and 10 implausible-length headers rejected instantly,
8 FEC repairs. Every long carrier-sense wait at K6IRF (9-11 s) lined up
with DW1IRF sending a full 6-8 frame burst -- burst mode holding the ack
off exactly as designed, no step-ons.

**Run 2 failed** with K6IRF sending 13 connect requests in ~56 s. BPQ32
answered every one with a UA, but DW1IRF's SARA-PP transmitted none of
them: its carrier sense held them for **26.4 s**, though only short
connect requests with ~3 s silent gaps were on the air. Both stations'
screenshots showed idle input 1-3 dB under the busy threshold (DW1IRF:
idle -50, busy above -49; K6IRF: idle -34, busy above -31).

Cause: v0.7.0's "busy = noise floor + 6 dB" measures the floor as the
QUIETEST second of the last minute. Real background noise is usually
steady a few dB above its quietest moments, so the threshold landed on
top of ordinary idle noise. Reproduced as a cliff: steady idle noise at
-50 dBFS over a -57 floor read busy 46% of the time; at -49, 96%.

**Fix:** once real frames have been received, the threshold sits midway
(in dB) between the noise floor and the WEAKEST recently received
station -- never closer than 6 dB to the noise, never closer than 10 dB
to that station (its fill tone, ~2.5 dB under its preamble, must still
be heard). With DW1IRF's numbers (-55 floor, -20 dBFS frames) that's
~-37 dBFS: ~18 dB of margin each side instead of ~1 dB over idle noise.
Same reproduction: idle noise from -50 up to -40 dBFS now reads busy 0%,
while a real keyed burst from the -20 dBFS station is heard 100%. Using
the weakest station means a loud own-transmission echo or a strong
neighbor can't push the threshold above a weaker one. Levels expire
after 10 minutes and shift with RX gain changes. Before any frame is
received it falls back to floor + 6 dB.

Long waits (3 s+) now say what the channel read, e.g.
`[waited 9.8s ...]  (channel read -14 dBFS vs busy above -37, noise
floor -55)`, so a log distinguishes real traffic from noise near the
threshold.

- audio_io.py: received-level history, `weakest_signal_dbfs()`,
  anchored `busy_threshold_rms()`, `_wait_clear()` diagnostics,
  `SIGNAL_MARGIN_DB`.
- sara_pingpong.py: long-wait log lines include the channel reading.
- test_offline.py: +8 checks (178 total), including the field
  reproduction.

## v0.7.1 — coalescing cap actually enforced; garbled headers rejected instantly

First BBS/gateway tests with v0.7.0 (Auto-Tune had both stations at
-12 dBFS, S/N +23..27 dB both ways) still showed long stalls. Logs from
both stations plus the BPQ32 monitor pinned down three causes:

**1. The coalescing cap was never enforced for mixed frame sizes (bug).**
`MAX_BATCH_BYTES` (250) was checked only AFTER appending a frame, so a
waiting small frame plus a full-size one went out together. Reproduced:
[130, 252] -> one 388-byte transmission, [236, 236] -> 478, [60, 180,
252] -> 500 -- matching field logs ("386 bytes (2 frames)", "510 bytes
(2 frames)"). The cap exists because ~510-byte transmissions failed
from clock drift in the field (v0.5.4/v0.5.5); long messages mix small
and large frames constantly, so they hit this most. Now flushes BEFORE
adding a frame that would exceed the cap; small frames still combine
(four acks -> one 70-byte transmission).

**2. A garbled header swallowed a real frame (session 1's long pause).**
The BBS sent its `;PM` proposal; at that moment K6IRF's receiver locked
onto a garbled header claiming 836 bytes of 8PSK, waited ~2.5 s for it,
and lost the real frame inside that span. The BBS then waited out its
FRACK before resending. New instant header checks, before committing to
wait:
- Only BPSK/QPSK are accepted. 8PSK hasn't been transmittable since
  v0.5.12, so an 8PSK (or unused value 3) header can only be garbage.
- Claims over `MAX_RX_DATA_BYTES` (400 on air) are implausible. The
  largest real frame is one maximal AX.25 frame alone (PACLEN 256 +
  8-digipeater header) at 382 bytes on air; a capped batch is ~322.
  Field bogus claims were 629-999 bytes.
- Lengths no FEC-encoded frame can have are rejected (field: "invalid
  FEC frame length 18" had only been caught after waiting).
A random garbled header now passes these checks ~17% of the time
instead of ~75%, before the existing confidence/energy checks.

**3. Duplicate connect requests reset the link (session 2's stall) --
a Winlink Express setting, not SARA-PP.** Winlink Express re-sent its
connect request (SABM) after ~3 s, before the BBS's UA could make the
round trip over the air. Each duplicate SABM made BPQ32 reset the link;
its first data frame ("Trying...") was lost in a reset; K6IRF sent
`REJ R0` asking for it; BPQ32 no longer had it. Deadlock. Fix: raise
Winlink Express's frame-acknowledge timeout / retry timer for the packet
session (see QUICKSTART_GATEWAY.txt).

- bpq_bridge.py: cap checked before appending.
- ofdm_core.py: `RX_MODULATIONS`, `MAX_RX_DATA_BYTES`, FEC-length check;
  all instance-overridable so the 8PSK DSP and the weak-signal rule are
  still tested directly.
- test_offline.py: +6 checks (170 total) using the field values; tests
  that used now-impossible claims updated (one 8PSK comparison had
  started passing vacuously and was fixed).

## v0.7.0 — level-independent operation, S/N, Auto-Tune and TUNE

**Field finding:** sharing a sound card with VARA FM, SARA-PP needed its
input >10 dB hotter than VARA could tolerate (VARA's VU into the red);
SARA-PP's level bar sat at maximum while "quality" barely reached 0.5;
too much RX gain made things worse; and the step-on came back with long
messages. All of it traced to the same design flaw: SARA-PP judged
signals against FIXED levels, while VARA judges them against the noise
(S/N).

Measured in simulation before changing anything:
- Carrier sense used a fixed -25.6 dBFS busy threshold. The fill tone
  arrives ~6 dB below the data, so with frames at -28 dBFS the far end
  heard **0%** of a keyed burst -- the step-on. With +30 dB RX gain to
  compensate, amplified noise read busy **100%** of quiet time, so every
  transmission waited up to 30 s.
- The receiver's own low-energy gate was a fixed -33 dBFS: quiet but
  clean frames were dropped before decoding.
- "quality" was a level reading: a frame at 1/10th volume read 0.09 with
  a 36 dB S/N. It pushed users to turn levels up for no benefit.
- The RX bar pinned at full scale by -12 dBFS.

**Fixes:**
1. **S/N on every frame**, from the repeated preamble (signal identical
   between repetitions, noise not; normalized correlation rho gives
   SNR = rho/(1-rho), skipping the edge-tapered first repetition).
   Within ~1-2 dB of true in-band S/N from 10 to ~37 dB, same at full
   and 1/20th level. Plus received level in dBFS. Shown on every RX line
   and as a bold "Last frame" readout with plain verdicts.
2. **Noise-relative carrier sense.** The engine tracks the noise floor
   (quietest 1-second average over the last minute; a burst is 14-23 s,
   so a minute always holds quiet) and "busy" means 6 dB above it.
   Same scenarios: frames at -28 dBFS -> burst heard 100%; +30 dB gain
   -> 0% false busy. Changing RX gain rescales the noise history at once.
3. **Receiver gate may be lowered, never raised**, to 12 dB over that
   floor (hard floor -60 dBFS). The project once tried an adaptive gate
   that sampled ambient audio next to transmissions and crept upward
   until real frames were rejected (reverted, documented in ofdm_core);
   this one uses the minimum-statistics floor and can only be more
   permissive than the old fixed gate. Clean frames now decode down to
   ~-58 dBFS; 80 s of pure noise at two levels produced no false frames.
4. **Long-claim guard by S/N too**: with high gain, amplified noise read
   above the old quality threshold and could claim a ~9 s frame; preamble
   S/N doesn't change with gain. Real frames top out at ~2.7 s.
5. **Fill tone +3.5 dB** (amplitude 0.3 -> 0.45): now at the data's own
   RMS, peaks still well below a frame's.
6. **RX meter in dBFS** (-60..0) with the target zone marked, red zone
   above -3 dBFS, noise floor and busy threshold shown, and a CLIP
   warning from raw (pre-gain) peaks -- gain can't undo clipping.
7. **Two-way ping report.** PONG carries the responder's S/N and RAW
   (pre-RX-gain) level of the received ping, like VARA's ping window.
   One ping shows how they hear you and how you hear them. 22-byte PONG;
   a 20-byte PONG from an older station still parses.
8. **Auto-Tune** (Ping/Pong mode): pings the Target a few times, sets
   RX gain so frames land at -12 dBFS (simulated: one step lands every
   case from -50 to -8 dBFS raw), then reports both directions with
   advice only where a gain setting can't help: their input clipping or
   very quiet (your TX level), poor S/N (the radio path, not a level),
   your own input clipping, gain range exhausted (radio volume), or noise
   too close to signals for reliable carrier sense.
9. **TUNE 10s**: a steady tone at the same RMS as real data, for setting
   levels while watching the other station's meter. It is the fill-tone
   frequency, so it is never mistaken for a frame (safe in bridge mode).

**Compatibility:** bridge traffic is unchanged from v0.6.x. Ping/Pong
and Auto-Tune need v0.7.0 on both stations (a v0.6.x station can't parse
the longer PONG).

- ofdm_core.py: `preamble_snr_db()`, `preamble_level_dbfs()`,
  `DecodedFrame.snr_db/level_dbfs`, `effective_min_energy()`,
  S/N condition on the long-claim guard.
- audio_io.py: noise-floor tracking, `busy_threshold_rms()`, rx_gain
  property, `raw_peak`, `transmit_tone()`, `FILL_AMPLITUDE` 0.45.
- protocol.py: optional PONG report. tuning.py: new.
- sara_pingpong.py: dBFS meter, S/N display, Auto-Tune, TUNE.
- test_offline.py: +20 checks (160 total).

## v0.6.5 — RX gain, TX level, and saved settings (sharing a sound card with VARA FM)

Field setup: SARA-PP and VARA FM on the same gateway, sharing one sound
card and radio interface. Both read the SAME Windows recording level:
VARA wanted it low (its VU showed 0 dB / red at the level SARA-PP had
been run at, and -41 dB when lowered), so there was no single setting
that suited both.

The fix is per-program gain, not a single shared level: set Windows for
VARA, then match SARA-PP with its own controls.

- **RX gain (dB)**, -20 to +40: a digital boost/cut applied the moment
  audio arrives, before the modem, the level meter, and carrier sense.
  Measured on the real receive path with a quiet, VARA-friendly input:
  at 0 dB the frame did not decode AND carrier sense did not notice the
  channel was busy (so SARA-PP would also have transmitted over other
  stations); at +24 dB it decoded at quality 0.87 with carrier sense
  working. Gain can't recover detail lost to a too-quiet or clipping
  sound card, only rescale what arrived.
- **TX level (%)**: replaces the fixed 80% transmit amplitude, so
  SARA-PP's drive can be matched without moving the shared Windows
  playback level VARA depends on. Applies to frames and the fill tone.

**Saved settings.** Previously nothing persisted: every start (and
every gateway reboot) meant re-selecting devices, PTT, GPIO, TX delay,
mode, modulation, and now levels. Saved to `sara_pp_settings.json` next
to the program (written on Start and on close, atomically), restored at
startup. Audio devices are matched by NAME, not list position, because
Windows often renumbers them after a reboot or USB replug; a missing
device is reported in the log rather than silently swapped. A corrupt
settings file falls back to defaults.

Also: the "No RA-Board detected" hint no longer suggests
`pip install hidapi` inside the standalone build, where it doesn't apply.

Steps for operators are in QUICKSTART_GATEWAY.txt, section 7.

- audio_io.py: `AudioEngine.rx_gain`, `AudioEngine.tx_level`,
  `DEFAULT_TX_LEVEL`; `transmit()`/`queue_transmit()` default to
  `tx_level`.
- sara_pingpong.py: RX gain / TX level controls (live), settings
  save/load with name-based device matching.
- test_offline.py: +8 checks (140 total).

## v0.6.4 — test-suite fix for Windows builds (no change to the program)

The first real Windows run of `build_exe.bat` (Python 3.11.9) passed
131 of 132 checks and stopped on one: the frozen-mode log-folder test.
SARA-PP itself was right -- it reported `C:\gateway\SARA-PP` -- but the
test, written on Linux, compared against a hard-coded path without a
drive letter. The expected value is now computed with the same path
functions the program uses, so it agrees on Windows and Linux. No
change to the modem, the GUI, or anything on the air.

## v0.6.3 — standalone Windows build for gateway rollout

Installing on a new PAREDN gateway stopped at "Python was not found."
Rather than install Python on every gateway, SARA-PP can now be built
into a standalone program: Python and every library bundled in one
folder, double-click `SARA-PP.exe`, nothing to install.

**Building (once per release, on any Windows PC with Python 3.12):**

    build_exe.bat

It installs the requirements and PyInstaller, runs the full test
suite (skip with `build_exe.bat notest`), builds `dist\SARA-PP\`,
self-tests the built program, and produces
`SARA-PP-<version>-win64.zip` -- the file to send to gateways. Volunteers
follow `QUICKSTART_GATEWAY.txt` inside it. ~200 MB unzipped (mostly
scipy), normal for a bundled scientific Python app.

**Fixed before shipping**, found by reviewing what changes when frozen
(both confirmed by building a real bundle and running its self-test):
- Logs were written "next to the script" -- inside the bundle's hidden
  internal folder when frozen. They now go next to `SARA-PP.exe`.
- ptt.py's hidapi self-repair runs `sys.executable -m pip ...`. Frozen,
  `sys.executable` is SARA-PP.exe itself, so a CM108 hiccup would have
  launched extra copies of the app. Skipped when frozen (hidapi is
  bundled).

**New for remote support:**
- `SARA-PP.exe --selftest` (or double-click `SARA-PP Selftest.bat`):
  checks bundled libraries, sound devices (fails if none -- e.g. the
  USB interface unplugged), and a full encode -> decode loopback in BPSK
  and QPSK including an FEC repair. No radio needed. Result saved to
  `selftest_result.txt`. Also works as `python sara_pingpong.py
  --selftest`.
- If the program fails to start, the error is saved to
  `sara_pp_crash.log` next to the program for a volunteer to send in.

**Also corrected:** `BPQ32.cfg.example` still carried the original
FRACK=8000 / SLOTTIME=100 / PERSIST=64 / MAXFRAME=4 values, contrary to
everything proven in the field. Now FRACK=20000, SLOTTIME=10,
PERSIST=255, MAXFRAME=7, with the reasons inline and an explicit
warning against KISSOPTIONS=ACKMODE.

- sara_pingpong.py: `app_dir()`, `selftest()`, `main()` with crash log.
- ptt.py: no pip self-repair when frozen.
- New: build_exe.bat, "SARA-PP Selftest.bat", QUICKSTART_GATEWAY.txt,
  .gitignore.
- test_offline.py: +3 checks (132 total) for the frozen-mode fixes.

## v0.6.2 — link speed meter, and the first speed benchmark vs VARA FM

**Field result with v0.6.1:** a Winlink download of 2796 bytes in 29
seconds -- 5727 bytes/minute, **~771 bps effective**. That is 5.1x the
first complete transfer earlier in this project (1120 bytes/min, ~149
bps), and ~1.36x the ~566 bps that PAREDN volunteers get from
unregistered VARA FM. The same log showed zero `fec_uncorrectable`,
zero CRC failures, the 635-byte post-collision phantom gone, and FEC
repairing 6 frames (1-3 bytes each) that would previously have cost a
retry each.

**Speed meter.** In bridge mode a bold line under the bridge controls
now shows, updated every second:

    Speed  RX 771 bps (last 30s)  ·  session 768 bps, 2.7 kB in 0:29     TX 110 bps  ·  0.4 kB

and when the KISS client disconnects, a summary goes into the log:

    Session summary (0:29):  RX 2.7 kB = 771 bps   TX 400 B = 110 bps

What's counted (see throughput.py): AX.25 frame bytes actually
delivered to BPQ32 or actually put on the air -- after FEC + CRC, after
batch unpacking. Not raw audio, not FEC parity, not failed attempts. It
includes AX.25 headers, so it reads a few percent above the
message-only figure Winlink Express prints at the end. Meters reset
when a KISS client connects (a new session). The session figure is the
one to compare between test runs and versions.

**Remaining BPQ32 setting (BBS station):** the v0.6.1 monitor log still
shows polls 8-11s after each 6-7 frame hand-off, while a full window
takes ~14s to air -- that port's FRACK is still ~8000. Setting it to
~20000 removes those mid-burst polls, a free speed gain.

- throughput.py: new `ThroughputMeter` (rolling window + session
  average, young sessions not diluted by the window length).
- sara_pingpong.py: RX/TX counting, live speed line, reset on KISS
  connect, session summary on disconnect.
- test_offline.py: +6 checks (129 total), including a replay of the
  real field session that must read ~771 bps.

## v0.6.1 — keep the channel audibly busy: fill tone + one key-up per burst

Field session (v0.6.0): the other station audibly stepped on the end of
DW1IRF's 256-byte frames, every burst. K6IRF's log showed the exact
pattern each time: two frames received, then
`[waited 1.6s for clear channel]`, then K6IRF transmitting an ack
MID-BURST, then `fec_uncorrectable` -- DW1IRF's next frame destroyed.
(Those were FEC correctly giving up on collision-garbled audio, not
repairs: the session had zero FEC repairs, i.e. the link was otherwise
clean.)

Cause: every frame was its own key-up with a 600ms lead-in of pure
SILENCE. On FM, a keyed transmitter sending silence is inaudible, so
between frames (tail + un-key + re-key + lead-in, ~0.75s) the channel
looked free to energy-based carrier sense. Winlink Express sends
mid-burst acks on its own response timer; K6IRF's carrier sense saw
"clear" in the gap and keyed up; DW1IRF, already committed to its next
frame, talked over it, and K6IRF (deaf while transmitting) lost it.
A different blind spot from v0.5.13's: not two stations deciding at the
same instant, but a keyed station being invisible for most of a second.

Two fixes, both standard packet-TNC practice:

1. **Occupancy fill tone.** Lead-in, tail, and inter-frame gaps carry a
   steady 1031.25 Hz tone instead of silence (real TNCs send flags
   during TXDELAY for the same reason), so a keyed station is audible
   to the far end's carrier sense from the moment it keys. The
   frequency is chosen, not arbitrary: the receiver detects frames by a
   signal repeating every 640 samples, and a tone with a whole number of
   cycles in 640 samples looks like an endless preamble -- verified,
   1200 Hz DID trigger false detections. 1031.25 Hz sits where that
   correlation is exactly zero: no false triggers in 6s of tone. Level
   0.3 x TX gain: ~4x the far end's busy threshold, yet below the data's
   own level (no extra deviation). Also makes VOX key immediately.

2. **Burst mode.** Frames BPQ32 hands over together (a MAXFRAME window)
   go out under ONE key-up, with tone-filled 0.5s gaps (longer than the
   receiver's post-decode cooldown, so no preamble is thrown away), so
   the channel never goes quiet mid-burst. Saves ~0.4s of dead air per
   frame as a side effect.

Carrier-sense give-up raised from 4s to 30s: a 7-frame window now
legitimately holds the channel ~14s (QPSK) / ~23s (BPSK), and a 4s cap
would make the waiting station give up mid-burst and transmit over it.

Verified end to end by driving the real burst transmitter and capturing
exactly the audio it sends: a 7-frame window keys once, the far end's
carrier sense sees zero clear moments anywhere in the keyed period, and
7/7 frames decode with no false candidates.

Compatibility: frames themselves are unchanged from v0.6.0, and a
v0.6.0 receiver decodes burst-mode audio fine. But each station only
protects its OWN transmissions this way, so both should run v0.6.1.

Recommended BPQ32 setting on the BBS side: BPQ32 starts its FRACK timer
when it hands frames to the KISS port, not when they reach the air, and
a full window now takes ~14s to transmit at QPSK. The v0.6.0 monitor log
shows polls 8s after each hand-off, i.e. mid-burst. A port FRACK of
about 20000 avoids those wasted early polls.

- audio_io.py: `FILL_TONE_HZ`, `FILL_AMPLITUDE`, `fill_tone()`;
  `transmit()` lead-in/tail use the fill; new `queue_transmit()` burst
  transmitter (single worker, one key-up per queued run, `BURST_GAP_S`,
  `BURST_MAX_FRAMES`); `CARRIER_SENSE_MAX_WAIT_S` 4 -> 30.
- sara_pingpong.py: bridge mode queues frames to the burst transmitter
  instead of a thread per frame; TX log lines unchanged.
- test_offline.py: +7 checks (123 total): fill tone produces no false
  frames, the 1200 Hz hazard is detected (proving test sensitivity),
  fill audibility margin, and the end-to-end burst checks above.

## v0.6.0 — Forward Error Correction: repair damaged frames instead of dropping them

**Protocol change: both stations must run v0.6.0.** A v0.5.x station
cannot decode v0.6.0 frames and vice versa.

Until now SARA-PP, like standard AX.25, was detect-and-retry only: a
frame with even one bad bit failed its CRC, was dropped, and BPQ32's
ARQ retransmitted it. Each retry costs a full round trip (often ~10s on
this link), and field measurement showed those round trips, not
modulation speed, are the real throughput bottleneck. FEC lets the
receiver REPAIR a frame with a limited number of damaged bytes.

Reed-Solomon over bytes, the same family FX.25 and IL2P add underneath
AX.25. Like those, it lives entirely in the modem below the KISS
boundary: BPQ32 and Winlink Express never see it, and BPQ32's ARQ
remains the recovery mechanism for anything FEC can't repair.

- 24 parity bytes per block (repairs up to 12 bad bytes per block),
  blocks of up to 231 data bytes, sized evenly.
- Byte interleaving across blocks: a burst of consecutive damaged bytes
  on the air is spread across all blocks rather than exhausting one, so
  a 2-block frame survives a contiguous burst twice what one block
  could repair.
- The CRC-16 stays, checked AFTER correction: a rare RS mis-correction
  is still caught rather than forwarded. Verified: randomized heavy
  corruption never produces an accepted wrong payload.
- Hand-written codec (`fec.py`), so no new package for PAREDN stations
  to install. Verified during development as byte-identical to the
  independent `reedsolo` library's encoder, with exact correction of
  every within-capacity error pattern tested.
- Decode costs ~1ms per frame, far inside the audio callback's ~21ms
  real-time budget.

Parity level chosen by measurement (256-byte QPSK frames, 30 trials per
condition; "old" = frames that would have survived without FEC):

| Damage | old | 16 parity | 24 parity | 32 parity |
|---|---|---|---|---|
| noise sigma=0.32 | 5/30 | 30/30 | 30/30 | 30/30 |
| noise sigma=0.40 | 0/30 | 23/30 | 28/30 | 30/30 |
| 4-symbol interference burst | 2/30 | 30/30 | 30/30 | 30/30 |
| 8-symbol interference burst | 0/30 | 30/30 | 30/30 | 30/30 |
| 22-symbol interference burst | 0/30 | 15/30 | 30/30 | 30/30 |

24 over 16 costs ~3% more airtime (~67ms on a 256-byte frame); one
rescued frame saves a ~10s retry, so it pays for itself rescuing even
~1 extra frame in 100. Overall FEC overhead: a 256-byte batch goes from
258 to 306 bytes on air, a short ack from 21 to 45 bytes.

What FEC does NOT fix, stated plainly:
- Half-duplex collisions at the receiving station. When a station keys
  up, its own receiver is muted for its entire transmission including
  the TX lead-in, wiping out far more of the other station's frame than
  any code can repair. v0.5.13's carrier-sense jitter addresses that.
- Clock drift past the ~90 degree cliff: the damage spans the whole
  remainder of the frame. The 250-byte coalescing cap still governs
  that, and was re-validated with FEC's longer frames (still 5/5
  through 150ppm in both modulations), so it stays unchanged.

On the air: any RX line ending in `[FEC repaired N bytes]` is a frame
that v0.5.x would have dropped, costing a retry. That count is the
direct field measure of what FEC is buying.

- fec.py: new module.
- ofdm_core.py: `frame_encode` FEC-encodes payload+CRC (the header's
  length field now carries the on-air encoded size); the receiver
  FEC-decodes before the CRC check; new `fec_uncorrectable` rejection;
  `DecodedFrame.fec_corrected`.
- sara_pingpong.py: `[FEC repaired N bytes]` on RX log lines, `fec=N`
  in the CSV note.
- test_offline.py: +6 checks (116 total): codec correctness, length
  inverse, interleaving, end-to-end gain through the real OFDM link.
  The old "corrupted frame is rejected" test now asserts the stronger,
  correct invariant (repaired or rejected, never a wrong payload), and
  two header-overlap tests were recalibrated for the new frame encoding.

## v0.5.13 — closed the TX-lead blind window that caused a directly-observed collision

A real collision was directly OBSERVED on the radio -- not inferred
from logs, watched happening on the monitor: K6IRF keyed up and
transmitted a 19-byte frame while DW1IRF was still mid-transmission on
a 256-byte frame, stepping on it. Cross-checking both stations' full
session logs confirmed a real, substantial effect: of 84 real 256-byte
frames DW1IRF sent in one session, only 50 showed up as successfully
received on K6IRF's side -- a ~40% miss rate, independent of any
logging/clock-offset question.

Root cause: carrier sense (v0.5.0) checks the channel once, before the
TX_LEAD silence (300-600ms, needed for PTT/relay settling) -- not
after it. During that silent lead-in, a station is committed to
transmitting but produces no audible signal yet. If the OTHER
station's own check happens to land in that exact window, the channel
still looks clear to it too, and it commits as well -- both stations
end up committed before either one's actual signal is audible to the
other. A real, structural gap in "check once, then go" carrier sense,
not a sensitivity problem -- the classic reason real AX.25 systems use
randomized backoff (this project's own BPQ32 configs already carry
PERSIST/SLOTTIME for exactly this) rather than a single check.

Added a short random jitter (`CSMA_JITTER_MAX_S`, up to 0.3s) placed
as close to PTT as the code gets, with a re-check of the channel
immediately after: two stations that both saw "clear" at the same
instant (e.g. both reacting to the same prior transmission ending) now
commit at slightly different, randomized moments instead of the
identical one, giving whichever jitter is shorter a real head start --
audible to the other before its own commit point, which the re-check
then correctly catches as busy.

Verified directly, not just reasoned about: a channel that's clear at
the initial check but becomes busy specifically during the jitter
window (simulating the other station starting its own transmission in
that gap) is caught by the re-check and waited out, confirmed with a
deterministic test forcing exactly that sequence -- not left to chance
timing in the test itself.

- audio_io.py: `CSMA_JITTER_MAX_S`; `AudioEngine.transmit()` now adds
  the jitter and re-checks the channel immediately before PTT, not
  just once at the top of the function.
- test_offline.py: +1 test (108 total) -- the blind-window collision
  scenario reproduced deterministically and caught, the common
  clear-channel case still proceeds to PTT without being blocked, and
  the jitter value's bounds are confirmed.

## v0.5.12 — 8-PSK confirmed non-functional on real hardware; retired from the UI

v0.5.11 shipped 8-PSK as a selectable, fully-tested option, with an
honest synthetic finding that it already had LESS drift margin than
QPSK, not more -- a loss on paper even before real-world testing. Real
hardware testing confirmed it outright: in Ping/Pong mode, zero Pong
replies ever came back; in BPQ32 bridge mode, real exchanges simply
stopped and the session disconnected. Not occasional unreliability --
apparently unable to survive this radio path's real, non-drift
impairments (limiting, compression, frequency-response rolloff, general
noise) at all, on top of the angular margin it was already short on.

Considered and declined building adaptive modulation (start robust,
step up once the link proves itself, the way VARA FM varies its speed)
specifically for 8-PSK: that architecture rescues a mode that works but
is merely riskier under some conditions. 8-PSK isn't that -- it appears
to fail every single time regardless of how good the link is, so
switching into it mid-session wouldn't trade some risk for more speed,
it would just break the link at that exact moment. Adaptive switching
can't rescue a mode that doesn't decode at all; it only delays finding
out.

Retired from the GUI's selectable choices so it can't be accidentally
picked again. The DSP core (`MOD_8PSK`, the Gray-coded constellation,
decode support) stays in place and tested -- a received 8-PSK frame,
however it got sent, is still decoded and labeled correctly -- it's
only no longer offered as something to transmit with.

- sara_pingpong.py: `8PSK` removed from the modulation dropdown's
  choices; `_MOD_NAME_TO_CODE` keeps the mapping (for correctly
  labeling a received frame), with the reasoning for the asymmetry
  documented at both.

## v0.5.11 — 8-PSK, implemented and tested, but not the throughput win hoped for

With the physical layer reliable, the next lever considered was higher-
order modulation: 8-PSK packs 3 bits/carrier (36 bits/symbol) against
QPSK's 2 (24 bits/symbol), and a denser constellation sends a given
payload in less time -- hypothesized to leave LESS time for clock drift
to accumulate, potentially allowing a larger safe coalescing cap than
QPSK's established 250 bytes, not just faster transmission at the same
size.

Implemented properly: `MOD_8PSK`, a Gray-coded 8-point constellation
(adjacent points differ by exactly one bit, so a small angular error
costs one bit, not more), and the header's modulation field widened
from 1 bit to 2 (three live modes now need 2 bits to select), which
required shrinking `MAX_PAYLOAD_LEN` from 2047 to 1023 bytes -- still
comfortably above this project's real ~250-byte coalescing cap. Clean
round-trip tests passed immediately.

Rigorous multi-trial drift testing -- the same methodology used to
validate every other drift-sensitive constant in this project -- did
not bear out the hypothesis. 8-PSK's constellation points are 45
degrees apart (vs QPSK's 90), roughly halving the angular margin before
a decision crosses into the wrong point, and that cost more than the
shorter transmission time saved. Measured directly: at the identical
254-byte payload, QPSK's drift cliff sits around 170ppm, 8-PSK's around
150ppm. At QPSK's own established 250-byte cap specifically, 8-PSK only
held reliably (5/5 multi-trial) through 100ppm, dropping to 1/5 by
130ppm -- a real, measured reliability loss, not a hypothetical one.
8-PSK's OWN genuinely safe cap (5/5 through 150ppm, the same rigor
QPSK's cap was held to) measured around 150 bytes -- smaller than
QPSK's, not larger. Net real-world throughput including realistic fixed
per-transmission overhead (TX lead + tail): QPSK @ 250B works out to
~129 bytes/sec per transmission against 8-PSK @ its own 150B cap at
~118 bytes/sec -- 8-PSK comes out slightly BEHIND, not ahead. And since
this project's actual observed real-world throughput (~18.7 bytes/sec,
from the first completed real transfer) sits far below either number,
the real bottleneck is protocol-level round trips, not modulation
speed -- meaning 8-PSK would not have meaningfully helped real transfers
even had it won the physical-layer comparison.

Kept available rather than discarded: fully implemented, tested, and
selectable in the GUI's modulation dropdown, since the math could favor
it on a cleaner link with less real drift than this project's hardware
has shown, and the hypothesis itself was reasonable to test. Not wired
as bpq_bridge.py's default, and `MAX_BATCH_BYTES` was not raised on the
strength of it -- an honest negative result, not a shipped "win."

Also fixed in passing: a real, previously-latent bug in the TEST SUITE
itself (`bytes(int64_array)` reads raw memory -- 8 bytes per element --
not element values, so several tests were silently testing payloads 8x
larger than their own comments claimed; masked until now because the
old, larger `MAX_PAYLOAD_LEN` happened to still fit the inflated sizes).
Fixed with the correct `.astype(np.uint8).tobytes()` pattern throughout,
and the header-corruption test's corruption-strength thresholds were
recalibrated against the now-correctly-sized payloads.

- ofdm_core.py: `MOD_8PSK`, Gray-coded constellation (`_bits_to_8psk`,
  `_8psk_values_to_bits`), `HEADER_MOD_BITS` (header's modulation field
  1 bit -> 2), `MAX_PAYLOAD_LEN` 2047 -> 1023 bytes.
- sara_pingpong.py: modulation dropdown gains "8PSK"; four scattered
  binary BPSK/QPSK name mappings consolidated into one
  `_mod_name()`/`_MOD_NAME_TO_CODE` pair that handles all three.
- test_offline.py: +1 test (105 total) -- clean 8-PSK round trip, the
  core finding (8-PSK's drift cliff measurably below QPSK's at the same
  payload size), and 8-PSK's own 150-byte cap validated at the same
  multi-trial rigor as every other constant. Fixed the latent
  8x-oversized-payload bug in three existing tests and recalibrated
  the header-corruption gain thresholds against the correction.

## v0.5.10 — a recurring weak false candidate cost 3+ minutes per session

With v0.5.9 on both stations, a real field session showed substantial,
genuine progress for the first time -- the AX.25 ack sequence wrapped
through R1-R7 repeatedly, meaning dozens of real frames got through,
not just the first one of each burst. Verbose RX diagnostics confirmed
v0.5.9's checks were firing in the field exactly as designed (7
low_header_confidence, 3 header_energy_mismatch catches). But the
transfer still didn't complete, and the remaining `crc_fail` entries
split cleanly into two very different categories:

- Four at quality 0.95-0.96, matching real traffic closely (one even
  exactly 256+2 bytes) -- genuinely real signal, occasional bit-level
  loss, exactly what BPQ32's own ARQ exists to retry. Not a problem.
- Fourteen at quality 0.035-0.051 -- real signals on this link have
  never measured below 0.18 in any field log this project has seen --
  all claiming the identical n_data_bytes=1659 at BPSK, a 14.84s wait.
  14 occurrences cost over 3 cumulative minutes of the receiver blind
  to every genuine frame arriving during each wait -- a bigger total
  drag on this session than anything v0.5.9 addressed.

v0.5.9's checks compare a frame's header against its OWN preamble (a
mismatch between the two); this is different -- both are uniformly
weak, consistent with plain noise self-correlating at the preamble lag
rather than a real signal's header being corrupted. A separate,
targeted check: a candidate this weak claiming a long wait is rejected
immediately rather than committed to. Calibrated with real margin on
both sides -- the lowest real-field quality this project has observed
(0.18) sits comfortably above the false-positive range (0.035-0.051)
this exists for, and the wait-duration threshold (4s) comfortably
exceeds a real full-size coalesced frame's own duration (~1.65-3.2s),
so only the combination of weak AND long gets the extra scrutiny.

- ofdm_core.py: `WEAK_SIGNAL_QUALITY_MAX`, `MAX_WAIT_FOR_WEAK_SIGNAL_S`;
  checked in `poll()` right after a candidate's implied wait duration is
  known, before the broader implausible_length check.
- test_offline.py: +1 test (100 total) -- the exact field scenario
  reconstructed directly from its numbers is caught immediately; a
  genuine weak-but-real signal at the project's lowest-ever observed
  field quality still decodes; a weak signal making only a short claim
  is correctly left alone.

## v0.5.9 — header-only corruption could blind the receiver for ~7 seconds

With v0.5.8 confirmed working (a full AX.25 monitor trace showed zero
self-echo instances), a new, cleaner pattern emerged: the first frame
of each rapid-fire burst decoded fine, every one after it vanished.
Verbose RX diagnostics caught the actual mechanism directly:

```
[rejected: crc_fail  n_data_bytes=768, modulation=0 (BPSK), quality=0.953]
```

DW1IRF's own log confirmed it only ever sent 256-byte QPSK frames --
768 (close to 3x256) at BPSK was never real. A brief overlap (most
likely the other station's own short transmission) landing specifically
on the header symbol -- not the rest of the frame, which stayed clean
enough to give that high 0.95 quality -- corrupted just enough to
produce a bogus but structurally-valid modulation+length. The existing
checks only reject claims that are out of range or exceed the buffer's
capacity; a plausible-looking wrong length sailed through them. The
receiver then committed to waiting out that claim's entire duration
(~7s for a BPSK claim that size) before even attempting a decode and
finally rejecting it -- and every genuine frame arriving during that
multi-second blind spot was missed entirely, which is exactly why only
the first frame of each burst got through.

Two complementary checks added, each verified against a direct,
reproducible simulation of the real mechanism (not just inferred from
the log):
- `_header_confidence`: a soft-decision check -- corruption strong
  enough to push a header bit decision ambiguously close to the BPSK
  boundary is caught here.
- `header_energy_ratio`: corruption strong enough to flip a bit
  CONFIDENTLY to the wrong value is invisible to the confidence check
  (a strong wrong decision sits just as far from the boundary as a
  strong right one) -- but an overlapping signal still shows up as
  extra energy at that one symbol relative to the clean preamble, which
  this catches instead.
Calibrated empirically: clean headers measure confidence ~0.9-0.98 and
energy ratio 0.48-1.32 across 60+ varied trials; the two failure modes
these exist for measured confidence 0.06 and energy ratio 2.38-3.54
respectively -- comfortable separation in both directions, with zero
false positives against clean, varied traffic in testing.

- ofdm_core.py: `OFDMReceiver._header_confidence()`,
  `HEADER_CONFIDENCE_MIN`, `HEADER_ENERGY_RATIO_MAX`; both checked in
  `poll()` right after the header is located, before committing to
  anything based on its claimed length.
- test_offline.py: +1 test (95 total) -- clean traffic never trips
  either check (60 varied trials), a direct reproduction of both real
  failure mechanisms (ambiguous and confidently-wrong corruption) is
  caught immediately rather than after a long wait, and a mild overlap
  too weak to actually corrupt the header is correctly left alone.

## v0.5.8 — self-echo was timestamped at the wrong moment entirely

A low-level AX.25 monitor trace from BPQ32 itself (not just our own
bridge log) settled a question v0.5.6 and v0.5.7 hadn't fully answered:
DW1IRF's own BPQ32 was still receiving exact copies of its own earlier
frames back -- 12+ seconds after they were originally sent, labeled as
if from the remote station. Both the self-echo window (v0.5.6) and its
thread-safety (v0.5.7) were real, legitimate fixes, but neither was the
full story.

Root cause: `record_sent()` was called the instant `_bridge_transmit`
started -- essentially when `on_air_frame` spawned each transmission's
thread, all at once as BPQ32 hands over a burst. The ACTUAL broadcast
(and thus the actual echo) only happens once that thread wins its turn
at `AudioEngine`'s shared `_tx_lock`. With the smaller coalescing cap
(v0.5.5), a full BPQ32 MAXFRAME=7 burst now sends each real ~256-byte
frame as its own transmission, each in its own thread, all queuing
behind one another. A frame near the end of that queue could have its
`record_sent()` call happen immediately, while its real transmission
(and echo) didn't happen until 10+ seconds later, once six other
transmissions had each taken their turn -- blowing past even the
widened window, because the window was measuring from the wrong
starting point the whole time.

Fixed by adding `AudioEngine.on_tx_start`, fired from inside
`transmit()` only once a thread actually holds `_tx_lock` and is about
to key PTT -- the real broadcast moment. `record_sent()` now happens
from that hook instead of before `transmit()` is even called.

- audio_io.py: `AudioEngine.on_tx_start` hook, fired at the real
  broadcast moment inside the `_tx_lock`-protected section.
- sara_pingpong.py: wires `engine.on_tx_start =
  self.self_echo_filter.record_sent`; `_bridge_transmit` no longer
  calls `record_sent` itself.
- test_offline.py: +1 test (91 total) -- confirms the hook fires once
  per transmission, correctly reflecting actual lock-acquisition order
  rather than thread-spawn order, when several transmissions are
  queued and serialized behind one another.

## v0.5.7 — the self-echo filter wasn't thread-safe

A field log with v0.5.6's wider window showed real progress again but
a new, more specific pattern: within each burst of 256-byte real data
frames, the first several were correctly tagged `[own TX heard
locally]`, but consistently the LAST one or two were not -- decoded and
forwarded to BPQ32 as if real. This pointed somewhere different from
the window itself.

`sara_pingpong.py`'s `on_air_frame` spawns a brand-new thread for every
single transmission from BPQ32. Once BPQ32 sends frames close together
(which real bursts do throughout, not rarely), multiple
`_bridge_transmit` calls run concurrently -- all sharing one
`SelfEchoFilter` instance that was never made thread-safe. Its
`_recent` list had a classic read-modify-write race: one thread's
`_prune()` computes a filtered snapshot, and if another thread's
`record_sent()` appends an entry before the first thread's delayed
reassignment lands, that fresh entry is silently discarded the moment
the stale snapshot overwrites it. Confirmed the exact mechanism with a
deliberately adversarial timing reproduction before trusting it as the
cause -- not just assumed from the pattern. The race is too narrow to
reliably trigger under the GIL's normal fast scheduling, which explains
why only the busiest bursts (more frames in flight at once) showed it,
and consistently near the end where overlap had accumulated.

Fixed by protecting `SelfEchoFilter`'s shared state with a lock, so
`record_sent()` and `is_echo()` from different threads correctly
serialize instead of interleaving.

- sara_pingpong.py: `SelfEchoFilter` now holds a `threading.Lock()`
  around all access to `_recent`.
- test_offline.py: +1 test (90 total) -- reaches into the real, now-
  locked method and injects the exact adversarial delay that caused
  loss in the unlocked version, confirming the lock forces correct
  serialization rather than relying on luck to avoid the race.

## v0.5.6 — the self-echo filter's window was shorter than real transmissions

A field log with v0.5.5 showed real, incremental progress (Winlink
Express reached "Receiving...", and audible collisions dropped to just
once per run instead of several) -- but also something new: every
19-63 byte self-heard echo was correctly tagged `[own TX heard
locally]`, while every single 256-byte one was not, decoded and
forwarded to the station's own BPQ32 as if it were real incoming data.

The cause: `SelfEchoFilter`'s window was 2.0s, validated against short
ping/pong-style traffic. A 256-byte frame's own transmission (lead-in +
burst + tail) takes ~1.96s on its own -- almost the entire window
consumed before the echo is even fully received and decoded, with zero
margin left for decode latency, let alone for carrier sense (v0.5.0)
potentially adding up to another 4s of wait before the burst even
starts. Small control frames transmit fast enough to fit comfortably
within the old window; real data frames, once coalescing and BPQ32
activity started producing them regularly, did not.

Resized to 10.0s -- comfortably above the worst realistic total delay
(a maximal coalesced batch at BPSK, the slower modulation, plus the
full carrier-sense wait, plus lead/tail), computed at under 8s.

- sara_pingpong.py: `SelfEchoFilter`'s default `window_s` 2.0 → 10.0,
  with the full timing math documented at the class itself.
- test_offline.py: +1 test (89 total) -- reproduces the bug directly
  with the old window (confirming it was real, not assumed) and
  confirms the new default survives the worst realistic delay.

## v0.5.5 — tighter margin, and real collisions confirmed separately

With both stations on v0.5.4, the attachment transfer still failed --
but this time the evidence split cleanly into two distinct, confirmed
problems, not one.

**Real over-the-air collisions, despite carrier sense.** K6IRF's log
showed `crc_fail` candidates claiming sizes (1008, 1633, 1231 bytes)
that DW1IRF's own log confirms it never actually transmitted (DW1IRF
only ever sent 510-byte batches this session) -- the signature of two
stations' audio mixing together, the garbled result occasionally
resembling a valid preamble+header with an essentially random claimed
length. This matches a field report earlier in the same session of
audibly hearing one station's TX step on the other's. Carrier sense
(v0.5.0) reduces this but can't eliminate it: it reacts to energy that
has already arrived, so a narrow window around the exact moment both
stations decide to transmit remains a real, inherent gap in any simple
energy-based carrier sense -- the same reason real AX.25 systems lean
on retry/ARQ rather than expecting zero collisions.

**Separately, genuine margin was still too thin.** A frame that *did*
match DW1IRF's real 510-byte transmission exactly (`n_data_bytes=512`
= 510 + the 2-byte frame CRC) still failed, with `drift_deg=-89.975` --
right on the same ~90° cliff v0.5.4 was built to stay clear of. v0.5.4's
500-byte cap was validated with a single deterministic trial per
ppm level; real crystal oscillators drift with temperature and warm-up
time, so a single clean trial isn't the same as a robust margin.

Re-validated this time with multiple trials per size/ppm combination,
each at a different sub-symbol timing offset (since one deterministic
resample() call can land luckily or unluckily right at a boundary).
`MAX_BATCH_BYTES` reduced from 500 to 250 -- passing every trial (5/5)
through 150ppm in both modulations, roughly double the ~80-100ppm the
second field test suggests this hardware can actually produce.

Honest trade-off: at 250 bytes, a full 236-byte BPQ32 frame barely
coalesces with anything else -- most individual real data frames will
now go out close to on their own. Coalescing still meaningfully helps
the many small control/handshake frames (15-65 bytes each) that
motivated it in the first place; the throughput gain for bulk transfers
specifically is much smaller than before. That's the right trade given
tonight's evidence -- reliability over squeezing out transmission
count, especially since the collision finding means some retries are
simply inherent to this link now, same as any other packet radio
system, and BPQ32's own ARQ (`RETRIES`, `FRACK`) is what's meant to
absorb them.

- bpq_bridge.py: `MAX_BATCH_BYTES` 500 → 250, full reasoning and both
  rounds of field evidence documented at the constant itself.
- test_offline.py: the drift-safety regression test now checks 100 and
  130ppm (above the second round's observed ~80-100ppm) rather than the
  original round's ~30-60ppm, and is multi-trial by construction
  (varies sub-symbol offset) rather than a single deterministic check.

## v0.5.4 — real clock drift exceeded correction once transmissions got long enough

v0.5.3 fixed the buffer being too small to even HOLD a full-MAXFRAME
coalesced transmission -- but with both stations confirmed running
v0.5.3, the attachment transfer still failed, and this time with
something genuinely new: Verbose RX diagnostics showed the 1780-byte
batch arriving and being fully captured, but failing CRC with large,
erratic `drift_deg` values across retries (-110°, 170°, 89°, 134°,
24°, 8°, -138°, -92°, 149°) despite excellent quality (~0.95) on every
attempt -- not noise, not a false lock, a real signal failing to
decode correctly.

Directly instrumented the per-symbol pilot tracking (v0.4.7) against
this exact scenario: it turned out to be measuring drift smoothly and
accurately the entire way through the transmission -- a clean, linear
phase trace from -0.7° to -94° across 580 symbols, tracking real
clock drift correctly symbol by symbol. The tracking was never broken.
The problem is more fundamental: once accumulated phase drift crosses
roughly 90° (where QPSK's constellation quadrants are decided), the
underlying bit decisions start flipping regardless of how accurately
that drift is being measured -- correction can follow the drift, but
can't prevent the decision boundary itself from being crossed once
total accumulated rotation gets that large. A transmission's maximum
safe duration is fundamentally bounded by how fast real drift
accumulates, not by how well it's tracked.

Confirmed empirically: at this transmission's actual length (~8s at
QPSK), reliable decoding broke down starting around just 30ppm of
clock drift -- a level this project's own hardware has now
demonstrably shown, and one that was comfortably fine at the ~1.2s
duration (85 symbols) this fix was originally validated against. The
same drift rate over a longer transmission accumulates proportionally
more total rotation -- exactly what real constant-rate clock mismatch
physics predicts.

Fixed in `bpq_bridge.py`, not `ofdm_core.py`: `MAX_BATCH_BYTES` reduced
from 1900 to 500 -- bounding how large a single coalesced transmission
is allowed to get, independent of `ofdm_core`'s receive buffer (which
stays large, sized to the full protocol maximum, since that's a
different concern: being ABLE to hold whatever legitimately arrives,
not choosing how much to send at once). 500 bytes keeps even BPSK (the
slower modulation, so the longer duration for a given byte count)
reliable through 80ppm in direct testing -- a real margin above the
~20-30ppm this hardware has actually shown, not just an untested
assumption like the previous cap's larger headroom.

- bpq_bridge.py: `MAX_BATCH_BYTES` 1900 → 500, with the full reasoning
  and field evidence documented at the constant itself.
- test_offline.py: +2 tests (87 total) -- a realistic maximum coalesced
  batch (bounded by the new cap, not the old one) survives 30ppm and
  60ppm drift in both modulations, and the bridge's own flush logic
  actually produces multiple smaller batches across a longer burst
  rather than one large one.

## v0.5.3 — coalescing + a full MAXFRAME window silently exceeded the buffer

Three-way log comparison (DW1IRF's bridge, K6IRF's bridge, and BPQ32's
own BBS session log, all from the same window) found something neither
log alone could show: DW1IRF repeatedly transmitted `1780 bytes (7
frames)` -- and K6IRF's log showed NOTHING corresponding to it. Not a
rejected candidate, not corruption -- no receive log entry at all. The
BPQ32.cfg SLOTTIME/PERSIST fix (recommended a few versions back) had
worked exactly as intended: BPQ32 was finally using its full MAXFRAME=7
window instead of capping around 4. But bpq_bridge.py's own frame
coalescing (v0.4.9) then bundled all 7 of those 236-byte AX.25 frames
into ONE OFDM transmission -- 1780 bytes, needing ~8s at QPSK, ~16s at
BPSK. The receive buffer at the time (MAX_BUF_SYMS, sized for "any
realistic BPQ32 PACLEN," ~700 bytes / 6.6s, on the theory that the full
2047-byte header maximum was a theoretical ceiling no real client would
approach) was too small to ever hold enough of this transmission to
attempt a decode -- the front was silently discarded before a complete
decode was even possible, every single time, hence zero receive log
entries across multiple retries spanning minutes.

That "no real client sends that much" assumption was the bug: frame
coalescing is specifically designed to combine several small frames
into one transmission, so once BPQ32 was sending a full window, hitting
close to the protocol's own header ceiling was inevitable, not
theoretical.

Fixed by sizing MAX_BUF_SYMS to the full MAX_PAYLOAD_LEN (2047 bytes,
the actual ceiling the 11-bit header length field can express) at BPSK
(the slower, longer-duration mode) with margin -- eliminating this
class of mismatch regardless of what bpq_bridge.py's own batching
limits are set to, rather than chasing today's specific 1780-byte
number. Benchmarked at this size: ~12-16ms per `sosfiltfilt` call,
comfortably inside the ~20ms real-time budget, and this size is only
reached transiently while genuinely receiving a very long frame, not as
a steady-state cost.

- ofdm_core.py: `MAX_BUF_SYMS` resized from a "realistic PACLEN" guess
  to the protocol's full theoretical maximum.
- test_offline.py: the old "claiming the max length gets rejected as
  implausible" test now (correctly) asserts the opposite -- that
  claiming the max is legitimately satisfiable, not implausible,
  because the buffer can now actually hold it. Added a direct
  end-to-end regression guard reproducing the real failure: a
  bpq_bridge-style coalesced batch at a full `MAX_BATCH_FRAMES` window
  (1906 bytes) decodes correctly in both modulations (82 tests total).

## v0.5.2 — bridge mode was forwarding its own echo to BPQ32

A field log from K6IRF's own BBS session revealed something distinct
from the carrier-sense question v0.5.1 was checking for: every single
`TX (BPQ32->air)` was immediately followed by an `RX (air->BPQ32)` of
the identical byte count, at a visibly lower quality (0.26) than
genuine remote traffic (0.96-0.97) -- local audio bleed-back of the
station's own transmission. Ping/Pong mode has always filtered exactly
this (comparing callsigns in the decoded ping/pong message), but
BPQ32/KISS Bridge mode never got the same protection -- it has no
callsign concept at all, since it only ever sees raw AX.25 bytes. Every
one of these self-heard echoes was being decoded successfully and
forwarded straight to the station's own local BPQ32, which would see
its own just-sent frame echoed back as if the other station had sent
it -- exactly the kind of thing that thoroughly confuses AX.25 session
state, independent of anything actually wrong with the over-air link.

Added `SelfEchoFilter`: protocol-agnostic, since Bridge mode has no
callsign to compare -- it works by comparing a decoded frame's raw
bytes against a short (2s) history of what this station itself just
transmitted. An echo is, by definition, an exact byte-for-byte copy of
something we just sent, so this catches it regardless of what protocol
is actually inside those bytes. A caught echo is logged distinctly
(`[own TX heard locally -- not forwarded to BPQ32]`) rather than being
silently dropped, so it's visible but clearly not mistaken for a
successful remote exchange.

- sara_pingpong.py: `SelfEchoFilter` class; `_bridge_transmit` records
  every sent payload, `_handle_air_frame_for_bridge` checks incoming
  frames against it before forwarding to the bridge.
- test_offline.py: +1 test (80 total) -- exact-match detection within
  the window, no false positives on different payloads or genuine
  remote traffic, and correct expiry once the window passes.

## v0.5.1 — carrier-sense wait is now visible in the log

Field report right after v0.5.0: downloading consistently failed while
sending worked, and the receiving station's bridge log showed a real,
apparently normal handshake followed by NO bulk data ever arriving --
just small frames trading back and forth until BPQ32 gave up and
disconnected. v0.5.0 added carrier sense with zero visibility into it:
if one station's local noise floor sits persistently above
`CARRIER_BUSY_RMS` (self-heard bleed, radio hiss, anything), every one
of ITS transmissions could be eating a meaningful chunk of the 4-second
wait before anything looked obviously wrong anywhere in the log -- the
receiving station would just never see the sender's data arrive, with
no way to tell why from its own side.

`AudioEngine.on_carrier_wait` now reports any wait over 0.3s (quiet on
the common, already-clear case so this doesn't spam normal operation),
logged directly in the GUI without needing Verbose RX diagnostics
turned on -- this is directly actionable regardless of verbose mode.

This doesn't yet confirm carrier sense IS the cause of the reported
download failures -- it makes it checkable. The next test will show
directly whether the sending station is burning real time waiting to
transmit, or whether this is something else entirely.

- audio_io.py: `AudioEngine.on_carrier_wait` hook; `transmit()` reports
  any wait over 0.3s.
- sara_pingpong.py: logs `[waited X.Xs for clear channel before
  transmitting]` whenever it fires.
- test_offline.py: +1 test (74 total) -- confirms the hook fires for a
  real wait and stays silent when the channel was already clear.

## v0.5.0 — carrier sense: stop stepping on the other station

Field report: with a real B2F handshake underway, one station's TX
audibly stepped on the other's from time to time. That pointed at a
real architectural gap, not a tuning issue -- the bridge had no carrier
sense at all. Whenever BPQ32 handed it a frame (after coalescing), it
keyed up and transmitted immediately, with no check for whether the
channel was already occupied by the other station. Two independently-
operating half-duplex stations with no coordination will eventually
transmit at the same moment; when that happens both signals garble each
other, forcing BPQ32 into an ARQ retry/timeout cycle -- costing far more
time than a brief wait ever would have. (Ping/pong mode never showed
this because one side's own transmit lock already prevents it from
colliding with itself; it's specifically a two-independent-stations
problem, exactly BPQ32's situation.)

Real AX.25 systems solve this with carrier sense -- and this project's
own BPQ32 config already carries `PERSIST`/`SLOTTIME` values meant for
exactly that, which the bridge had been ignoring entirely. Added a
simple RMS-level carrier sense in `audio_io.py` (closer to real-world
DCD than full AX.25 p-persistent CSMA): before every transmission,
`AudioEngine.transmit()` now waits for the recent RX level to drop
below `CARRIER_BUSY_RMS` (calibrated to quality ~0.12 -- comfortably
above the ambient-noise territory `ofdm_core`'s own energy gate guards
against, comfortably below any real signal this project has observed in
the field), polling briefly rather than keying up blind. Capped at
`CARRIER_SENSE_MAX_WAIT_S` (4s) so a stuck "busy" reading can't stall a
transmission forever.

The wait-loop logic (`wait_for_clear_channel`) is a free function
specifically so it's testable without any audio hardware -- a fake
busy-check and a fake sleep, no pyaudio or real device involved.

- audio_io.py: `CARRIER_BUSY_RMS`, `wait_for_clear_channel()`,
  `AudioEngine.is_channel_busy()`; `transmit()` now waits for a clear
  channel before keying up.
- test_offline.py: +2 tests (72 total) -- the wait-loop logic (waits the
  right number of cycles while busy, gives up at the cap rather than
  hanging forever, doesn't wait at all when already clear) and the
  threshold's calibration relative to both the noise floor and real
  field signal levels.

## v0.4.9 — frame coalescing for the BPQ32/Winlink handshake

With the physical layer now solid (messages decompressing correctly end
to end), real sessions still had a slow start: Winlink's own B2F
handshake sends roughly 20-30 small AX.25 frames back and forth before
real content transfer even begins, visible directly in bridge logs as
many separate `TX (BPQ32->air)` / `RX (air->BPQ32)` lines a second or
two apart, most only 15-60 bytes. Every one of those paid the same
fixed overhead (TX delay + burst + TX tail) regardless of how little
data it carried -- the real cost of this handshake was never the OFDM
data rate, it was how many separate times that fixed cost got paid.

Added frame coalescing in `bpq_bridge.py`: when BPQ32 hands the bridge
an AX.25 frame, it waits up to `COALESCE_WINDOW_S` (0.12s) to see if
another arrives right behind it (capped at `MAX_BATCH_FRAMES`=8 /
`MAX_BATCH_BYTES`=1900 so a sustained stream still flushes promptly)
before sending everything collected as ONE OFDM transmission, instead
of one per frame. The receiving station's bridge transparently splits
a batch back into individual KISS frames before handing them to its own
BPQ32 -- BPQ32 on both ends only ever sees normal frames; the batching
is purely an internal SARA-PP-to-SARA-PP optimization on the air link,
invisible to anything above it. An isolated frame (nothing else arrives
within the window) still goes out promptly on its own, so this only
helps bursts and never adds meaningful delay to a single frame.

Both ends need to be running this version for it to work correctly --
an older peer would misinterpret a batch's marker/length-prefix bytes
as raw AX.25 content.

- bpq_bridge.py: `pack_batch`/`unpack_batch` (the wire format, with a
  safe fallback to treating unrecognized input as a single frame), and
  `_client_loop` reworked to coalesce with a short socket timeout
  rather than process each KISS frame immediately as it arrives.
- sara_pingpong.py: TX/RX bridge log lines and CSV notes now show frame
  count alongside byte count when a transmission carries more than one.
- test_offline.py: +3 tests (batch pack/unpack round trip across
  several sizes, safe fallback on malformed/non-batch input, and an
  end-to-end real-socket test confirming frames sent close together
  arrive as one batch while an isolated frame still goes out on its
  own promptly).

## v0.4.8 — expose measured drift, instead of guessing whether it's enough

v0.4.7's pilot tracking measurably helped (QPSK ran noticeably longer
before failing in real testing), but real BPQ32-to-Winlink-Express
transfers were still occasionally hitting `crc_fail` on long frames,
and a real transfer log showed WHY this matters more than it might
seem: a message needing only ~12 real frames (PACLEN=236) still failed
to decompress. Even a meaningfully improved per-frame success rate
isn't good enough for a protocol with zero tolerance for a single
corrupted byte anywhere in a multi-frame message -- at, say, 90-95%
per-frame reliability, a 12-frame message has a real chance of hitting
at least one bad frame.

Rather than guess at another tuning pass, `DecodedFrame.drift_deg` and
the `crc_fail` rejection's `drift_deg` field expose the actual
pilot-measured channel drift (in degrees, accumulated from the preamble
to the last data symbol) on every long frame, success or failure.
Synthetic testing shows this is a meaningful, monotonic number: QPSK
decoding starts failing once drift approaches ~90° (a quarter-turn --
enough to cross into the wrong constellation quadrant), climbing
smoothly from there as simulated clock mismatch increases (50ppm →
~28°, 100ppm → ~50°, 150ppm → ~71°, 200ppm+ → crosses 90° and fails).

This turns "is it still failing?" into "how many degrees of drift does
this specific link actually have, and how close to the ~90° cliff is
it?" -- the next real field log will show directly whether the
remaining failures are a magnitude problem (real drift exceeds what one
common pilot correction can track, which would call for per-subcarrier
tracking or a different correction strategy) or something else the
number would reveal by NOT being large at the moment of a failure.

## v0.4.7 — real BPQ32/Winlink traffic exposed a long-frame-only bug

With v0.4.6 holding up well for ping/pong, real BPQ32-to-Winlink-Express
traffic (actual file transfers, not test frames) started hitting a
different problem: `crc_fail` on frames that were, in every other
respect, perfect -- `n_data_bytes=254` (exactly BPQ32's real PACLEN),
quality 0.87-0.95 (the link's completely normal, strong quality). Not
noise, not a false lock -- a genuine real frame, cleanly received,
decoding to the wrong bits.

The difference from every ping/pong test this project ever ran: those
frames are 22 bytes, needing only ~8 QPSK symbols (~107ms of data).
BPQ32's real 254-byte frames need ~85 QPSK symbols (over a full second)
or ~176 BPSK symbols (over 2+ seconds). The receiver's channel estimate
is a single snapshot taken from the preamble at the very start of a
frame, then reused unchanged for every data symbol after it. Over
~100ms that staleness is negligible. Over a full second, two
independent, unsynchronized sound card clocks drift against each other
enough to flip bits in the later symbols -- a mechanism that literally
cannot show up on a 107ms frame, no matter how long you test with one.

Reproduced directly (not guessed): resampling a 252-byte test burst by
80+ ppm -- a realistic mismatch between two different sound cards --
broke decoding with the exact same signature (crc_fail, n_data_bytes
matching the real payload, quality in the normal range). Fixed with
per-symbol pilot-based channel tracking: the pilot carriers already
present in every symbol (previously transmitted but never read back)
now measure how far the channel has drifted since the last estimate,
and that correction carries forward symbol-by-symbol through the whole
frame -- the standard real-world OFDM technique for exactly this
problem. Verified: reliable decoding pushed from ~80ppm to 150ppm+ for
both modulations, confirmed on 252-byte (real BPQ32-scale) frames.

## v0.4.6 — the real culprit wasn't our own signal at all

v0.4.5's bigger residual-tail margin did not fix the pattern -- a
second real field log (same K6IRF<->DW1IRF link) still showed an
`implausible_length` or `crc_fail` rejection right after nearly every
successful decode, pass rate essentially unchanged (75% vs 70%). But
this log revealed something v0.4.4's first log didn't make obvious:
the "bad" decoded lengths were different and essentially random every
single time (1403, 1657, 1914, 1617, 1473...) -- not what you'd expect
from a deterministic residual of our *own* just-decoded signal, which
would look similar each time. That pattern points somewhere else
entirely: something external arriving in a narrow, consistent window
right after the remote station's transmission ends. The likely source
is a squelch-tail/PTT-release noise burst from the remote radio -- a
common FM artifact, and nothing about our own trim margin could ever
fix noise that isn't our own signal.

Added a post-decode cooldown: for `POST_DECODE_COOLDOWN_S` (0.35s)
after any successful decode, the receiver doesn't search for a new
preamble at all, and actively discards whatever arrives during that
window rather than merely ignoring it (an artifact that just sits in
the buffer would otherwise be found the instant the cooldown lifts, as
if it had arrived later). This costs nothing against genuine traffic:
this system's own TX chain (TX_LEAD_MS + burst + TX_TAIL_MS, plus any
reply delay) always leaves far more than 350ms between two distinct
real transmissions.

As a side effect, the v0.4.3 realistic-noise-floor test improved from
1.0% to 0.0% missed -- the cooldown also rides through the brief
window right after a decode where a stray noise correlation is most
likely in general, not just the specific squelch-tail case that
motivated it.

## v0.4.5 — found via real field data: residual-tail margin was too small

The v0.4.4 diagnostics worked exactly as intended: a real K6IRF-to-
DW1IRF log showed a near-perfectly consistent pattern -- almost every
single successful `RX PONG ... PASS` was immediately followed by an
`implausible_length` or `crc_fail` rejection, with substantial real
signal energy (0.7-2.3, far above the noise floor -- this is not noise,
it's real leftover signal). This is the residual-tail-corrupts-next-
candidate mechanism from v0.4.2, still happening: the margin added then
(one cyclic prefix, N_CP = 128 samples) was evidently not enough to
reliably clear whatever real-world residual (likely accumulated timing
drift between two independent, unsynchronized sound card clocks over a
1-2 second QPSK burst, possibly combined with analog PTT-release
transients) survives past the computed end of a real over-air frame.

Increased the margin to a full extra symbol (N_SYM = 640 samples,
~13ms) -- about 5x more headroom. Verified against a simulated
post-burst analog transient: insufficient under the old margin, fully
cleared under the new one. Could not be reproduced with a perfectly
clean synthetic burst alone (no clock drift, no analog imperfections,
by construction) -- which is exactly why this took real field data to
surface rather than more synthetic testing.

## v0.4.4 — verbose RX diagnostics, for data instead of more guessing

v0.4.3's fix (stricter sustain check + fixed energy floor) was tuned
against synthetic Gaussian noise models. Field testing afterward showed
a far higher miss rate (30-45%) than those synthetic tests predicted,
with a telling detail: every *successful* frame showed strong, healthy
quality (0.75-0.87) — ruling out a weak/marginal-signal explanation.
Pings would go out (confirmed by their own locally-heard echo) and
simply get no reply at all, sometimes on two independent pings in a
row, seconds apart — consistent with the receiver getting stuck on
something for an extended stretch, not a one-off fluke. Likely real
noise has more structure (hum, switching supply noise, USB audio
artifacts, faint cross-talk between the two stations' own radios) than
simple white Gaussian noise ever modeled.

Rather than continue tuning detection parameters against more guesses
about what real noise looks like, `OFDMReceiver.on_reject` is a new
diagnostic hook: set it to a callback and every rejected candidate
(low energy, invalid length, CRC failure, etc) is reported with its
reason and details (energy, decoded length, quality) — never altering
decoding behavior itself, and never able to crash the receiver even if
the callback raises. The GUI exposes this as a **"Verbose RX
diagnostics"** checkbox: enable it, run a test, and every rejection
shows up inline in the log, right next to the TIMEOUT it likely
caused. That turns the next test session into real data about this
specific link's actual noise characteristics, instead of another round
of parameter guesses.

## v0.4.3 — real ambient noise was never actually tested until now

Every offline test through v0.4.2, including the "realistic pacing"
ones, used literal zeros for silence between frames. No real microphone
ever produces true digital silence -- room noise, hum, and self-noise
are always present, even when quiet. Pure ratio-based preamble
detection (the v0.3.0 approach, restored in v0.4.2) can occasionally
lock onto that noise by chance, strongly enough to clear the
correlation threshold despite carrying no real signal.

Two changes, together:
- The "sustain" check (requiring the correlation to stay high, not just
  spike once) now requires a full symbol's worth of points at a
  stricter level, not half a symbol at a looser one. A genuine
  preamble's plateau is wide, so this costs it nothing; a brief noise
  correlation is measurably less likely to sustain that long.
- A fixed absolute energy floor is back (MIN_ENERGY, equivalent to
  quality ~0.05 -- comfortably below the lowest real quality this
  project has observed working, 0.18, with margin). An *adaptive*
  version of this (calibrating to each session's own measured noise
  floor) was tried first and reverted: it sampled "ambient" readings
  from the live buffer, which can accidentally capture real signal
  energy right at the edge of a transmission, contaminating the
  estimate upward over a session until genuine signals could no longer
  clear it. A fixed, conservative floor is less clever but safer.

Tested against sessions with actual injected noise (not pure silence)
across several noise levels and seeds: ~1% of frames missed overall,
down from severe, systemic failure. Not zero -- occasional single-frame
misses on a real link are normal and are what retry logic above this
layer (a KISS/AX.25 stack's own ARQ, or simply re-pinging) is meant to
absorb. If real-world testing still shows a much higher miss rate than
this, that points to something specific to that link's actual noise
characteristics worth sharing in detail (quality numbers from the log,
whether misses cluster around particular conditions) rather than
further guessing at parameters in the abstract.

## v0.4.2 — three more receiver bugs found and fixed the same day

After v0.4.0/v0.4.1, real ping/pong testing still failed completely.
Investigating that surfaced three distinct, real bugs — two pre-existing
(exposed, not caused, by the v0.4.0 buffer-size change) and one in a
v0.4.0 safety check that turned out to be a no-op:

1. **Residual tail corrupts the next frame's header.** The preamble
   detector's reported position can be off by up to ~1 cyclic prefix's
   worth of samples (harmless for demodulation, which the CP is there to
   absorb) — but that same imprecise position was used to decide exactly
   where to trim the buffer after a successful decode, leaving a small
   real leftover of the just-decoded frame sitting in the buffer. That
   leftover could be mistaken for the start of the *next* frame,
   corrupting its header (wrong modulation bit, nonsense length). Fixed
   by trimming a bit further past the computed end.

2. **The v0.4.0 "stale candidate" safety check was a no-op.** It
   compared accumulated data against the same cap push() itself
   enforces, so it could never actually fire once the buffer filled —
   meaning a candidate whose decoded header claimed an implausibly large
   length (which does happen: random signal content can occasionally
   self-correlate at lag N_SYM by chance, especially with QPSK's denser
   constellation) would wait forever for data that could never fully
   arrive, silently blocking every real frame afterward for the rest of
   the session, with no error or crash. Fixed with a direct check: once
   a header's claimed length is known, if it exceeds what the buffer
   could ever hold, abandon that candidate immediately.

3. **Rejecting a candidate only skipped one symbol, not past the whole
   preamble block.** The repeated preamble reps are each self-similar by
   design — skipping just one symbol after rejecting a candidate lands
   exactly on the *next* repetition, re-triggering the same false
   detection and crawling through an entire bogus block one symbol at a
   time instead of clearing it in one step. Fixed by skipping a full
   `PREAMBLE_REPS` worth of symbols on rejection.

**Testing before shipping this time:** a realistic-pacing stress test
(30 mixed BPSK/QPSK frames per run, 1.5–3s gaps matching actual
round-trip timing) across 30 different random seeds — all 30 clean,
0 missing frames. A separate, deliberately unrealistic dense-packing
stress test (frames 30–100ms apart) still occasionally drops frames to
transient false locks; this is a known, lower-priority edge case, not
something this system can actually produce between two real stations —
our own TX chain enforces several hundred ms to seconds between any two
of *our own* transmissions (TX delay + burst + tail), so frames this
close together can't occur in practice here.

## Receiver buffer sizing (fixed in v0.4.0 — read this if upgrading)

Versions through v0.3.0 sized the receiver's internal buffer only for
ping/pong-length payloads (22 bytes). The first real BPQ32 traffic
exposed this: the AX.25 link connected fine (short control frames like
SABM/UA are small enough to fit), but no actual data frame ever got
through — a real 254-byte AX.25 I-frame needs over a second of audio,
far more than the old ~320ms buffer retained, so the front of every
such frame was silently discarded before it could ever be decoded.
Fixed by sizing the buffer from `MAX_PAYLOAD_LEN` at BPSK (the
longer-duration mode) instead of an arbitrary small constant, and by
switching the bandpass filter from re-processing the whole buffer every
~20ms audio callback to an incremental streaming filter with saved
state — necessary once the buffer is multi-second, or filtering alone
would fall behind real-time. A second, related bug (a spurious
low-energy preamble-detector hit — filter-ringing right after a burst
ends, not independent noise — could pass the normalized correlation
check and then block every subsequent frame forever) is fixed with an
absolute energy gate alongside the ratio check. Both are covered by
dedicated regression tests in `test_offline.py`
(`test_long_bpq_style_frame`, `test_spurious_hit_does_not_block_next_frame`).

## Known limitations / next steps

- No FEC, no ARQ, no retransmission — a corrupted frame is just
  dropped. That's intentional for now; it keeps a failed test
  unambiguous (bad link, not a bug in retry logic).
- No CFO (frequency offset) correction beyond what the CP guard
  interval tolerates naturally. Offline testing shows this is robust
  to at least 500 ppm of sample-clock drift between two independent
  sound cards — well beyond what typical consumer audio hardware
  exhibits — so this likely isn't worth adding until real testing
  shows otherwise.
- `audio_io.py`'s lead-in silence (300 ms) has no squelch-opening tone,
  unlike the old code's dedicated 500 ms pre-tone. If squelch-tail
  clipping turns out to be a real problem on your radios, the right
  fix is a short tone added to the silence gap in `audio_io.py` —
  never inside `ofdm_core.py`.
- The BPQ32 bridge carries one KISS port (PORTNUM=1) and doesn't
  multiplex multiple logical ports over one audio link — matching the
  original project's config, which also used a single port.
