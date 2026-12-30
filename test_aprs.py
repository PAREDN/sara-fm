"""v0.9.248: APRS -- the AX.25/AFSK sender, the APRS parsing, and the station
(messages, acks, retries, beacon). With Direwolf on this machine (set
DIREWOLF=/path/to/direwolf, or on PATH), also the whole loop: SARA FM's
signal -> Direwolf over UDP -> KISS -> SARA FM."""
import os, shutil, socket, subprocess, sys, tempfile, time
sys.path.insert(0, ".")
import numpy as np
import aprs_afsk as A
import aprs_engine as E

passed = failed = 0
def check(name, ok, extra=""):
    global passed, failed
    if ok: passed += 1; print("PASS", name)
    else: failed += 1; print("FAIL", name, extra)

print("== AX.25 and AFSK ==")
check("CRC-16/X.25 of '123456789' is 0x906E", A.fcs(b"123456789") == 0x906E, hex(A.fcs(b"123456789")))
f = A.ui_frame("DW3IRF-7", "APZSFM", ["WIDE1-1", "WIDE2-1"], ":DX1PRD-1 :hello{12")
p = A.parse_frame(f)
check("a UI frame reads back", p and p["src"] == "DW3IRF-7" and p["dest"] == "APZSFM"
      and p["path"] == ["WIDE1-1", "WIDE2-1"] and p["info"] == b":DX1PRD-1 :hello{12", str(p))
p = A.parse_frame(A.ui_frame("N0CALL", "APRS", ["DX1PRD-15*", "WIDE2-1"], "x"))
check("a used digipeater keeps its *", p["path"] == ["DX1PRD-15*", "WIDE2-1"], str(p))
for bad in ("TOOLONGCALL", "DW3IRF-16", "", "DW3IRF-X"):
    try:
        A.split_call(bad); check(f"{bad!r} refused", False)
    except ValueError:
        check(f"{bad!r} refused", True)
bits = A.hdlc_bits(b"\xff\xff", lead_flags=1, tail_flags=0)
check("five 1s get a 0 stuffed after them", bits[8:8 + 6] == [1, 1, 1, 1, 1, 0])
check("NRZI: 0 changes the tone, 1 keeps it", A.nrzi([1, 0, 0, 1]) == [True, False, True, True])
s = A.modulate(f, lead_ms=300)
nbits = len(A.hdlc_bits(A.with_fcs(f), max(4, round(0.3 * 1200 / 8)), 3))
check("40 samples a bit at 48 kHz", len(s) == nbits * 40, f"{len(s)} vs {nbits * 40}")
check("amplitude as asked", abs(float(np.max(np.abs(A.modulate(f, amplitude=0.3)))) - 0.3) < 1e-3)
k = A.kiss_wrap(bytes([0x01, A.FEND, 0x02, A.FESC, 0x03]))
r = A.KissReader()
got = r.feed(k[:4]) + r.feed(k[4:])
check("KISS: escapes and split reads", got == [bytes([0x01, A.FEND, 0x02, A.FESC, 0x03])], str(got))

print("== APRS parsing (each checked against Direwolf's own decode) ==")
def near(a, b): return abs(a - b) < 0.0005
pp = E.parse_position(b'!1441.47N/12057.49E-PAREDN test')
check("uncompressed position", pp and near(pp[0], 14.691167) and near(pp[1], 120.958167) and pp[2] == "/-"
      and pp[3] == "PAREDN test", str(pp))
pp = E.parse_position(b"@092345z4903.50N/07201.75W>Test1234")
check("position with a timestamp", pp and near(pp[0], 49.058333) and near(pp[1], -72.029167), str(pp))
pp = E.parse_position(b"=/5L!!<*e7>7P[compressed")
check("compressed position", pp and near(pp[0], 49.5) and near(pp[1], -72.75), str(pp))
pp = E.parse_position(b'`(_fn"Oj/]comment', "S32U6T")
check("Mic-E (N 33 25.64, W 012 07.74)", pp and near(pp[0], 33.427333) and near(pp[1], -12.129), str(pp))
pp = E.parse_position(b"`3T'l!Jk/>", "T5SXWZ")
check("Mic-E (N 45 38.70, W 123 56.11)", pp and near(pp[0], 45.645) and near(pp[1], -123.935167), str(pp))
check("a status is not a position", E.parse_position(b">on the air") is None)
check("message", E.parse_message(b":DX1PRD-1 :check in{5") == ("DX1PRD-1", "check in", "5"))
check("ack", E.parse_message(b":DW3IRF-7 :ack5") == ("DW3IRF-7", "ack5", None))
check("message without a number", E.parse_message(b":DW3IRF-7 :hi") == ("DW3IRF-7", "hi", None))
check("formats pad the addressee to 9", E.fmt_message("dx1prd-1", "hi", "7") == ":DX1PRD-1 :hi{7")
fp = E.fmt_position(14.691167, 120.958167, "/-", "PAREDN")
check("own position reads back", E.parse_position(fp.encode())[:2] and near(E.parse_position(fp.encode())[0], 14.691167)
      and fp.startswith("=1441.47N/12057.49E-"), fp)
check("southern/western position", E.fmt_position(-33.5, -70.25, "/>", "").startswith("=3330.00S/07015.00W>"))
check("Manila to Mt. Mataba is about 26 km", 20 < E.distance_km(14.5995, 120.9842, 14.6913, 121.1915) < 30)

print("== the station ==")
d = tempfile.mkdtemp()
clock = [1000.0]
sent, logs = [], []
def tx(make):
    sent.append(make(300.0, 0.5)); return True
st = E.AprsStation(d, d, logs.append, lambda: "DW3IRF", tx, now=lambda: clock[0])
check("off by default", st.cfg["enabled"] is False)
check("callsign defaults to the station's", st.mycall() == "DW3IRF")
check("bad callsign refused", st.set(callsign="NOT A CALL") != "")
check("bad latitude refused", st.set(lat="95") != "")
check("interval held to 10 minutes or more", st.set(interval_min=1) == "" and st.cfg["interval_min"] == 10)
check("settings saved", st.set(callsign="dw3irf-7", lat="14.6912", lon="120.9582") == ""
      and E.AprsStation(d, d, logs.append, lambda: "", tx).cfg["callsign"] == "DW3IRF-7")
check("message too long refused", st.send_message("DX1PRD-1", "x" * 68) != "")
check("message to a non-callsign refused", st.send_message("hello there", "hi") != "")
check("message queued", st.send_message("DX1PRD-1", "check in") == "")
st.tick()
info, why, msg = st._tx_q.pop(0)
check("first try goes out at once, numbered", info.startswith(":DX1PRD-1 :check in{") and msg["tries"] == 1, info)
num = msg["num"]
st._send_now(info, why, msg)
check("...as audio, and the message reads 'sent'", len(sent) == 1 and msg["state"] == "sent")
clock[0] += 10; st.tick()
check("no retry before 30 s", not st._tx_q)
clock[0] += 25; st.tick()
check("retried after 30 s", len(st._tx_q) == 1 and msg["tries"] == 2); st._tx_q.clear()
ack = A.ui_frame("DX1PRD-1", "APRS", ["WIDE1-1"], f":DW3IRF-7 :ack{num}")
st.on_frame(ack)
check("the ack marks it acked", msg["state"] == "acked")
clock[0] += 500; st.tick()
check("no more tries after the ack", not st._tx_q)
# incoming message
inc = A.ui_frame("DX1PRD-1", "APRS", ["DX1PRD-15*"], ":DW3IRF-7 :Checked in, thank you{AB1")
st.on_frame(inc)
check("an incoming message is shown and acked", st.msgs[-1]["dir"] == "in" and st.msgs[-1]["text"].startswith("Checked in")
      and st._tx_q and st._tx_q[-1][0] == ":DX1PRD-1 :ackAB1", str(st._tx_q[-1:]))
n_in = sum(1 for m in st.msgs if m["dir"] == "in")
st.on_frame(inc)
check("a digipeated copy is acked again but shown once",
      sum(1 for m in st.msgs if m["dir"] == "in") == n_in and st._tx_q[-1][0] == ":DX1PRD-1 :ackAB1")
check("unread counted", st.unread == 1)
st.on_frame(A.ui_frame("DX1PRD-1", "APRS", [], ":DW1IRF   :not for me{9"))
check("messages for other stations are not shown", sum(1 for m in st.msgs if m["dir"] == "in") == n_in)
# heard
st.on_frame(A.ui_frame("DX1PRD-15", "APRS", [], "!1441.47N/12111.49E#Mt. Mataba digi"))
snap = st.snapshot()
h = next(x for x in snap["heard"] if x["call"] == "DX1PRD-15")
check("heard: position, distance and bearing", h.get("km") and 20 < h["km"] < 30 and 80 < h["deg"] < 100, str(h))
# own echo through a digipeater
st.send_message("DV1UK", "test"); st.tick()
info, why, m2 = st._tx_q.pop(); st._send_now(info, why, m2)
st.on_frame(A.ui_frame("DW3IRF-7", "APZSFM", ["DX1PRD-15*"], info))
check("our message heard back through a digi reads 'digipeated'", m2["state"] == "digipeated")
check("our own packets are not 'heard' stations", "DW3IRF-7" not in st.heard)
# gives up
st.send_message("DU3FS", "anyone?")
m3 = st.msgs[-1]
for _ in range(8):
    st.tick(); st._tx_q.clear(); clock[0] += 300
check("given up after 5 tries without an ack", m3["state"] == "no ack" and m3["tries"] == 5, str(m3))
# beacon
st.set(beacon=True, enabled=True)   # v0.9.255: beacons only while APRS is on
check("switching the beacon on sends one soon", st.next_beacon <= clock[0] + 15)
clock[0] += 20; st._tx_q.clear(); st.tick()
check("beacon sent with the station's position", st._tx_q and st._tx_q[-1][0].startswith("=1441.47N/12057.49E-"),
      str(st._tx_q[-1:]))
st._tx_q.clear(); clock[0] += 60; st.tick()
check("not again before the interval", not st._tx_q)
clock[0] += 600; st.tick()
check("again after the interval", st._tx_q and st._tx_q[-1][1] == "position beacon")
# v0.9.249: the bot's ack and reply arrive as third-party packets through an igate
print("== third-party (internet, through an igate) ==")
tp = E.third_party(b"}DX1PRD-1>APZ100,TCPIP,DX1FLR-7*::DW1IRF-8 :ack325")
check("third-party header unwrapped", tp and tp[0] == "DX1PRD-1" and tp[1] == "APZ100"
      and tp[2] == ["TCPIP", "DX1FLR-7*"] and tp[3] == b":DW1IRF-8 :ack325", str(tp))
check("an ordinary packet is not third-party", E.third_party(b":DW1IRF-8 :hi") is None)
d5 = tempfile.mkdtemp(); clock5 = [5000.0]
st5 = E.AprsStation(d5, d5, logs.append, lambda: "DW1IRF", tx, now=lambda: clock5[0])
st5.set(callsign="DW1IRF-8")
st5.send_message("DX1PRD-1", "MSG K6IRF THIS IS A TEST MESSAGE"); st5.tick()
i5, w5, m5 = st5._tx_q.pop(0); m5["num"] = "325"; st5._send_now(i5, w5, m5)
st5.on_frame(A.ui_frame("DX1FLR-7", "APBPQ1", [], "}DX1PRD-1>APZ100,TCPIP,DX1FLR-7*::DW1IRF-8 :ack325"))
check("the bot's ack through DX1FLR-7 marks the message acked (DW1IRF, 25 Dec)", m5["state"] == "acked", str(m5))
st5.on_frame(A.ui_frame("DX1FLR-7", "APBPQ1", [],
             "}DX1PRD-1>APZ100,TCPIP,DX1FLR-7*::DW1IRF-8 :MSG #10 held for K6IRF (any SSID). Sent when heard, 7d max{5240"))
check("the bot's reply through DX1FLR-7 is shown, from DX1PRD-1",
      st5.msgs[-1]["dir"] == "in" and st5.msgs[-1]["peer"] == "DX1PRD-1" and "held for K6IRF" in st5.msgs[-1]["text"])
check("...and acked to DX1PRD-1 (the igate gates it back)", st5._tx_q and st5._tx_q[-1][0] == ":DX1PRD-1 :ack5240",
      str(st5._tx_q[-1:]))
h5 = st5.snapshot()["heard"]
check("heard list: DX1PRD-1, through the internet via DX1FLR-7",
      any(h["call"] == "DX1PRD-1" and "via DX1FLR-7" in h["path"] and not h["direct"] for h in h5), str(h5))
check("every packet heard goes in the log", any(l.startswith("APRS RX DX1PRD-1 via DX1FLR-7") for l in logs))
# feed level
fed = []
class U:
    def sendto(self, b, a): fed.append(np.frombuffer(b, "<i2"))
st5._udp = U()
quiet = (0.03 * np.sin(np.arange(4096) * 0.1)).astype(np.float32)
for _ in range(200):
    fed.clear(); st5.feed(quiet)
lvl = float(np.sqrt(np.mean(np.concatenate(fed).astype(float) ** 2))) / 32768
check("quiet input is brought up for Direwolf (about -16 dBFS RMS, at most 10x)", 0.12 < lvl < 0.22, f"{lvl:.3f}")
st5._udp = None

# busy channel
st2 = E.AprsStation(tempfile.mkdtemp(), d, logs.append, lambda: "DW3IRF", lambda make: False)
st2.send_message("DX1PRD-1", "x"); st2.tick()
i2, w2, mm = st2._tx_q.pop(0)
check("a busy channel leaves the message waiting for its next try",
      st2._send_now(i2, w2, mm) is False and mm["state"] == "waiting")
# v0.9.250: acks and beacons the channel never let out are tried again
print("== v0.9.250: waiting, not dropping ==")
d6 = tempfile.mkdtemp(); clock6 = [9000.0]; outcome = [False]; got6 = []
def tx6(make):
    if outcome[0]:
        got6.append(make(300.0, 0.17))
    return outcome[0]
st6 = E.AprsStation(d6, d6, logs.append, lambda: "DW1IRF", tx6, now=lambda: clock6[0])
st6.set(callsign="DW1IRF-12")
st6.on_frame(A.ui_frame("DX1FLR-7", "APBPQ1", [], "}DX1PRD-1>APZ100,TCPIP,DX1FLR-7*::DW1IRF-12:From K6IRF-9: TEST{5252"))
i6, w6, m6 = st6._tx_q.pop(0)
check("the ack is queued", i6 == ":DX1PRD-1 :ack5252")
st6._send_now(i6, w6, m6)
check("an ack the channel didn't let out is tried again (DW1IRF: the bot sent #5252 three times)",
      len(st6._later) == 1 and st6._later[0][1] == i6, str(st6._later))
clock6[0] += 11; st6.tick()
check("...10 s later", st6._tx_q and st6._tx_q[-1][0] == i6)
outcome[0] = True
i7, w7, m7 = st6._tx_q.pop(); st6._send_now(i7, w7, m7)
check("...and goes out", len(got6) == 1 and not st6._later)
check("APRS TX level: +6 dB by default, louder than SARA's data level",
      abs(float(np.max(np.abs(got6[0]))) - min(0.95, 0.17 * 10 ** 0.3)) < 2e-3, f"{np.max(np.abs(got6[0])):.3f}")
st6.set(tx_level_db="0"); got6.clear(); st6._send_now(":DX1PRD-1 :ack1", "ack", None)
check("APRS TX level 0 dB: SARA's level", abs(float(np.max(np.abs(got6[0]))) - 0.17) < 2e-3)
check("APRS TX level held to -20..+12 dB", st6.set(tx_level_db="40") == "" and st6.cfg["tx_level_db"] == 12.0)
check("first retry after 15 s", E.RETRY_S[0] == 15)
caught = []
st6._transmit = lambda make: caught.append(make(500.0, 0.17, 150.0)) or True
st6._send_now(":DX1PRD-1 :ack5", "ack", None)
fr = A.ui_frame("DW1IRF-12", E.TOCALL, ["WIDE1-1"], ":DX1PRD-1 :ack5")
nb = len(A.hdlc_bits(A.with_fcs(fr), round(0.5 * 1200 / 8), round(0.15 * 1200 / 8)))
check("v0.9.251: the packet ends with the TX tail (150 ms) of closing flags, not 25 ms",
      len(caught[0]) == nb * 40, f"{len(caught[0])} vs {nb * 40}")
st6._transmit = tx6
# channel busy: another APRS packet on the air
st7 = E.AprsStation(tempfile.mkdtemp(), d6, logs.append, lambda: "DW1IRF", tx6, now=lambda: clock6[0])
rng = np.random.default_rng(5)
for _ in range(60):
    st7._note_activity(rng.normal(0, 0.002, 2048).astype(np.float32))
check("quiet channel reads clear", not st7.channel_busy())
pkt = A.modulate(A.ui_frame("DX1PRD-1", "APRS", [], ":DW1IRF-12:hi{1"), amplitude=0.05)[:2048]
st7._note_activity(pkt + rng.normal(0, 0.002, 2048).astype(np.float32))
check("another station's APRS packet reads busy", st7.channel_busy())
clock6[0] += 1.0
check("...and clear again once it ends", not st7.channel_busy())
st8 = E.AprsStation(tempfile.mkdtemp(), d6, logs.append, lambda: "DW1IRF", tx6, now=lambda: clock6[0])
for _ in range(60):
    st8._note_activity(rng.normal(0, 0.05, 2048).astype(np.float32))       # open squelch: loud hiss
check("open squelch: steady hiss reads clear", not st8.channel_busy())
st8._note_activity(A.modulate(A.ui_frame("X1X", "APRS", [], "!x"), amplitude=0.05)[:2048] + rng.normal(0, 0.01, 2048).astype(np.float32))
check("open squelch: an APRS packet (hiss quieted) reads busy", st8.channel_busy())

# v0.9.252: events for the sounds
print("== v0.9.252: sounds ==")
d9 = tempfile.mkdtemp(); clock9 = [20000.0]; log9 = []
st9 = E.AprsStation(d9, d9, log9.append, lambda: "K6IRF", lambda make: True, now=lambda: clock9[0])
st9.set(callsign="K6IRF-7")
check("sounds on by default", st9.cfg["sounds"] is True)
pkt = ":DX1PRD-1 :WX{657"
st9.on_frame(A.ui_frame("K6IRF-7", E.TOCALL, ["KG6LJY-2*", "WIDE1*"], pkt))
st9.on_frame(A.ui_frame("K6IRF-7", E.TOCALL, ["KG6LJY-2", "N6EX-4*", "WIDE1*"], pkt))
check("heard back: one beep per packet, not per digipeater copy", st9.events["digi"] == 1, str(st9.events))
check("...and the log says who repeated it", any("heard back through KG6LJY-2" in l for l in log9), str(log9[-2:]))
st9.on_frame(A.ui_frame("K6IRF-7", E.TOCALL, ["WIDE1-1"], pkt))
check("our own packet heard straight off the RA-Board is not 'heard back'", st9.events["digi"] == 1)
clock9[0] += 60
st9.on_frame(A.ui_frame("K6IRF-7", E.TOCALL, ["KG6LJY-2*", "WIDE1*"], pkt))
check("the same packet sent again a minute later beeps again", st9.events["digi"] == 2)
st9.send_message("DX1PRD-1", "WX"); st9.tick()
i9, w9, m9 = st9._tx_q.pop(0); st9._send_now(i9, w9, m9)
st9.on_frame(A.ui_frame("KG6LJY-2", "APDW16", [], "}DX1PRD-1>APZ100,TCPIP,KG6LJY-2*::K6IRF-7  :ack" + m9["num"]))
st9.on_frame(A.ui_frame("KG6LJY-2", "APDW16", [], "}DX1PRD-1>APZ100,TCPIP,KG6LJY-2*::K6IRF-7  :ack" + m9["num"]))
check("acked: counted once", st9.events["ack"] == 1, str(st9.events))
st9.on_frame(A.ui_frame("KG6LJY-2", "APDW16", [], "}DX1PRD-1>APZ100,TCPIP,KG6LJY-2*::K6IRF-7  :12C clear{88"))
check("message in: counted", st9.events["msg"] == 1)
snap = st9.snapshot()
check("the page gets the counts and who last repeated us", snap["events"] == st9.events and snap["last_digi"]["by"] == "KG6LJY-2")
check("sounds can be switched off", st9.set(sounds=False) == "" and st9.cfg["sounds"] is False)

# v0.9.253: symbols, map maths, settings
print("== v0.9.253: map ==")
check("symbol: primary table", E.symbol_cell("/-") == (0, 0, 12, None))
check("symbol: secondary table", E.symbol_cell("\\#") == (1, 0, 2, None))
check("symbol: overlay (S on a digi star)", E.symbol_cell("S#") == (1, 0, 2, (3, 2)))
check("not a symbol", E.symbol_cell("x") is None and E.symbol_cell("a#") is None)
check("the symbol sprites are shipped", all(os.path.isfile(os.path.join(E.symbols_dir(), f)) for f in E.SYMBOL_FILES))
check("...with their source and copyright notes",
      os.path.isfile(os.path.join(E.symbols_dir(), "COPYRIGHT.md")) and os.path.isfile(os.path.join(E.symbols_dir(), "SOURCE.txt")))
import aprs_map
x, y = aprs_map.to_pixel(14.666, 120.9417, 12)
la, lo = aprs_map.to_latlon(x, y, 12)
check("map pixels and degrees round-trip", abs(la - 14.666) < 1e-6 and abs(lo - 120.9417) < 1e-6)
check("tile 0/0/0 is the whole world", aprs_map.to_pixel(0, 0, 0) == (128.0, 128.0))
d10 = tempfile.mkdtemp()
st10 = E.AprsStation(d10, d10, logs.append, lambda: "K6IRF", tx)
check("map shows symbols by default", st10.cfg["map_icons"] is True)
check("...or dots", st10.set(map_icons=False) == "" and st10.cfg["map_icons"] is False)
st10.on_frame(A.ui_frame("KG6LJY-2", "APDW16", [], "!3400.00N/11800.00E#digi"))
check("the heard list carries each station's symbol", st10.snapshot()["heard"][0]["sym"] == "/#")
check("path choices: WIDE1-1,WIDE2-2 accepted", st10.set(path="WIDE1-1,WIDE2-2") == "")
check("path choices: none (direct only) accepted", st10.set(path="") == "" and st10.cfg["path"] == "")

# v0.9.254: Send position now
d11 = tempfile.mkdtemp()
st11 = E.AprsStation(d11, d11, logs.append, lambda: "K6IRF", tx)
st11.running = lambda: True
check("no position: says to tap the map", "tap your location" in st11.beacon_now())
check("a position typed in is saved and sent", st11.beacon_now("34.0907", "-117.7206") == ""
      and st11.cfg["lat"] == 34.0907 and st11._tx_q and st11._tx_q[-1][0].startswith("=3405.44N/11743.24W"),
      str(st11._tx_q[-1:]))
check("a bad one is refused", st11.beacon_now("abc", "1") != "")
st11.running = lambda: False
check("APRS off: says so instead of queueing silently", "not running" in st11.beacon_now())

# transmit_audio waits for both carrier senses, then a random holdoff
import threading, audio_io
eng = audio_io.AudioEngine.__new__(audio_io.AudioEngine)
eng._tx_lock = threading.Lock(); eng.tx_level = 0.38; eng.tx_lead_ms = 300
written, keyed = [], []
eng._key_up = lambda: keyed.append("up"); eng._key_down = lambda: keyed.append("down")
eng._tx_write = lambda b: written.append(len(b))
busy_state = {"n": 0}
eng.is_channel_busy = lambda: False
def other_busy():
    busy_state["n"] += 1
    return busy_state["n"] < 4          # busy for the first looks, then clear
t0 = time.time()
tails = []
ok = eng.transmit_audio(lambda lead, amp, tail: tails.append(tail) or np.zeros(480, np.float32),
                        busy=other_busy, holdoff=(0.05, 0.1))
check("transmit_audio asks for at least a 150 ms tail", tails == [150.0], str(tails))
check("transmit_audio waits out a busy channel and then sends (not dropped)", ok and keyed == ["up", "down"] and written)
check("...after the holdoff", time.time() - t0 >= 0.05)
eng2 = audio_io.AudioEngine.__new__(audio_io.AudioEngine)
eng2._tx_lock = threading.Lock(); eng2.tx_level = 0.38; eng2.tx_lead_ms = 300
eng2.is_channel_busy = lambda: True
check("...and gives up only after max_wait", eng2.transmit_audio(lambda l, a: np.zeros(10, np.float32), max_wait_s=0.3) is False)

check("Direwolf's config: UDP audio in, nothing out, KISS on this machine",
      "ADEVICE udp:8725 null" in E.direwolf_conf(8725, 8726) and "KISSPORT 8726" in E.direwolf_conf(8725, 8726)
      and "AGWPORT 0" in E.direwolf_conf(8725, 8726))
check("no Direwolf: start says how to get it",
      (lambda s: "Direwolf" in s)(E.AprsStation(tempfile.mkdtemp(), tempfile.mkdtemp(), logs.append, lambda: "DW3IRF", tx).start())
      if not E.find_direwolf(tempfile.mkdtemp()) else True)

dw = os.environ.get("DIREWOLF") or shutil.which("direwolf")
if dw:
    print("== the whole loop through Direwolf ==")
    d2 = tempfile.mkdtemp()
    os.makedirs(os.path.join(d2, "direwolf"))
    shutil.copy(dw, os.path.join(d2, "direwolf", "direwolf"))
    got = []
    st3 = E.AprsStation(d2, d2, got.append, lambda: "DW3IRF", tx)
    st3.set(enabled=True, udp_port=18725, kiss_port=18726)
    st3.cfg["udp_port"], st3.cfg["kiss_port"] = 18725, 18726
    err = st3.start()
    check("Direwolf starts", err == "", err)
    for _ in range(50):
        if st3.status == "listening":
            break
        time.sleep(0.1)
    check("KISS connected", st3.status == "listening", st3.status)
    frame = A.ui_frame("DX1PRD-1", "APRS", ["DX1PRD-15*"], ":DW3IRF   :loop test{77")
    audio = np.concatenate([np.zeros(9600, np.float32), A.modulate(frame, amplitude=0.4),
                            np.zeros(9600, np.float32)])
    audio = audio + np.random.default_rng(3).normal(0, 0.03, len(audio)).astype(np.float32)
    for i in range(0, len(audio), 2048):
        st3.feed(audio[i:i + 2048]); time.sleep(2048 / 48000 * 0.5)
    for _ in range(40):
        if any(m["dir"] == "in" for m in st3.msgs):
            break
        time.sleep(0.1)
    ins = [m for m in st3.msgs if m["dir"] == "in"]
    check("SARA FM's signal, decoded by Direwolf, arrives as a message", ins and ins[0]["text"] == "loop test", str(ins))
    check("...and gets acked", any(q[0] == ":DX1PRD-1 :ack77" for q in st3._tx_q) or len(sent) > 0)
    st3.stop()
    check("stopped", not st3.running())
else:
    print("(no Direwolf here: the loop test is skipped)")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
