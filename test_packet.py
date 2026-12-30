"""v0.9.255: packet 1200 / 2400 on KISS TCP ports (packet_kiss.py).

Run: python test_packet.py   (DIREWOLF=/path/to/direwolf for the over-the-air loop)"""
from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aprs_afsk as A
import aprs_engine as E
import packet_kiss as P

passed = failed = 0


def check(name, ok, info=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"[PASS] {name}")
    else:
        failed += 1
        print(f"[FAIL] {name}  {info}")


def free_port():
    # (below 49141, so +10 still fits) Direwolf takes ports 1024..49151 only (a higher KISSPORT quietly becomes
    # 8001), so not the system's ephemeral range above that
    import random
    for _ in range(200):
        p = random.randint(20000, 49000)
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            s = socket.socket(socket.AF_INET, kind)
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                p = None
            finally:
                s.close()
            if p is None:
                break
        if p:
            return p
    raise RuntimeError("no free port")


def addr(call, last=False, cmd=False):
    return A.encode_address(call, last, command=cmd)


def sabm(src, dst):
    return addr(dst, cmd=True) + addr(src, last=True) + bytes([0x3F])


def iframe(src, dst, ns, nr, text):
    return addr(dst, cmd=True) + addr(src, last=True) + bytes([(nr << 5) | (ns << 1), 0xF0]) + text


print("== tones and frames ==")
check("2400 tones: UZ7HO's 1805 Hz shift around 1700", A.tones_for(2400, 1700) == (797.5, 2602.5))
check("1200 tones: Bell 202", A.tones_for(1200) == (1200.0, 2200.0))
one = A.modulate_frames([sabm("DW3IRF", "K6IRF-10")], lead_ms=0, baud=1200)
two = A.modulate_frames([sabm("DW3IRF", "K6IRF-10")] * 3, lead_ms=0, baud=1200)
check("several frames in one transmission, one lead", len(one) < len(two) < 3 * len(one), f"{len(one)} {len(two)}")
half = A.modulate_frames([sabm("DW3IRF", "K6IRF-10")], lead_ms=0, baud=2400)
check("2400 is about half as long as 1200", 0.4 < len(half) / len(one) < 0.6, f"{len(half) / len(one):.2f}")
check("modulate (APRS) still the same signal", np.array_equal(A.modulate(b"x" * 20), A.modulate_frames([b"x" * 20])))
r = A.KissReader()
got = r.feed_all(A.kiss_wrap(b"\xc0ab\xdb", 1) + bytes([0xC0, 0x01, 40, 0xC0]))
check("KISS: port, command and escapes", got == [(1, 0, b"\xc0ab\xdb"), (0, 1, bytes([40]))], str(got))
check("monitor text: SABM", P.describe(sabm("DW3IRF", "K6IRF-10")) == "DW3IRF>K6IRF-10 SABM",
      P.describe(sabm("DW3IRF", "K6IRF-10")))
check("monitor text: I-frame with its text", P.describe(iframe("K6IRF-10", "DW3IRF", 2, 5, b"[WL2K-5.0]"))
      == "K6IRF-10>DW3IRF I25 [WL2K-5.0]", P.describe(iframe("K6IRF-10", "DW3IRF", 2, 5, b"[WL2K-5.0]")))
conf = E.direwolf_conf(8725, 8726, centre_2400=1700)
check("Direwolf: two channels, 1200 and UZ7HO 2400", "ACHANNELS 2" in conf and "MODEM 1200" in conf
      and "MODEM 2400 798:2602" in conf.replace("2603", "2602"), conf)
check("Direwolf: one channel without 2400", "ACHANNELS 1" in E.direwolf_conf(8725, 8726)
      and "2400" not in E.direwolf_conf(8725, 8726))

st0 = E.AprsStation(tempfile.mkdtemp(), tempfile.mkdtemp(), print, lambda: "", lambda m: False)
st0._dw_centre = 1700.0
sig24 = A.modulate_frames([sabm("DW3IRF", "K6IRF-10")] * 4, 0, 3, baud=2400, amplitude=0.05)
st0._note_activity((np.random.default_rng(2).normal(0, 0.01, 2048)).astype(np.float32))
st0._note_activity(sig24[:2048])
check("a 2400 packet on the air reads as a busy channel", st0.channel_busy())

print("== the phone page ==")
import re
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_ui.py"), encoding="utf-8").read()
page = src[src.index('PAGE = r"""'):]
names = set()
for first in re.findall(r"\bact\(([^,)]*)", page):         # act('x'...) and act(on?'a_off':'a_on',...)
    names |= set(re.findall(r"'([a-z0-9_]+)'", first))
names.discard("")
a0 = src.index("ACTIONS = {")
acts = set(re.findall(r'"([a-z0-9_]+)"', src[a0:src.index("}", a0)]))
check("packet's buttons are allowed actions (0.9.255's Switch on was refused)",
      {"packet_on", "packet_off", "packet_save"} <= acts, str(sorted(acts)))
check("the page's act() calls were found", {"packet_on", "packet_off", "packet_save", "aprs_on"} <= names, str(sorted(names)))
missing = sorted(n for n in names if n not in acts)
check("every act('...') on the phone page is an allowed action", not missing, str(missing))

print("== two copies on one PC (0.9.259) ==")
hold_u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); hold_u.bind(("0.0.0.0", 0))
hu = hold_u.getsockname()[1]
if hu + 10 <= 49151:
    got_u, got_k = E.free_direwolf_ports(hu, free_port())
    check("Direwolf's UDP port taken by the other copy: the next pair up", got_u == hu + 10, f"{hu} -> {got_u}")
hold_u.close()
fu, fk = free_port(), free_port()
check("free ports stay as they are", E.free_direwolf_ports(fu, fk) == (fu, fk))

print("== settings ==")
logs = []
sent = []
pk = P.PacketPorts(tempfile.mkdtemp(), logs.append, lambda make: sent.append(make) or True)
check("off until switched on", not pk.enabled() and pk.centre_2400() is None)
check("ports must differ", "different" in pk.set(port_1200=9000, port_2400=9000))
check("centre in range", "centre" in pk.set(centre_2400=3000))
check("level clamped", pk.set(tx_level_db=40) == "" and pk.cfg["tx_level_db"] == 12.0)
check("a good save", pk.set(enabled=True, port_1200=free_port(), port_2400=free_port(), centre_2400="1700",
                            tx_level_db=6) == "")
check("2400 asked of Direwolf when on", pk.centre_2400() == 1700.0)
pk2 = P.PacketPorts(pk.folder, logs.append, lambda m: True)
check("settings kept", pk2.cfg["centre_2400"] == 1700 and pk2.cfg["enabled"])
check("APRS off + packet on: Direwolf is needed",
      (lambda st: (setattr(pk, "decoder", st), setattr(st, "packet", pk), st.needed())[2])(
          E.AprsStation(tempfile.mkdtemp(), tempfile.mkdtemp(), logs.append, lambda: "", lambda m: False)))

print("== a gateway's ports (0.9.258) ==")
gd = tempfile.mkdtemp()
g = P.PacketPorts(gd, logs.append, lambda m: True)
check("a gateway takes BPQ32's UZ7HO ports while none are chosen", g.use_ports(8100, 8200)
      and (g.cfg["port_1200"], g.cfg["port_2400"]) == (8100, 8200))
g.set(enabled=True)
import json as _json
check("...and doesn't write them down as chosen", "port_1200" not in _json.load(open(os.path.join(gd, "packet.json"))))
g2 = P.PacketPorts(gd, logs.append, lambda m: True)
check("so the next start takes them again", g2.use_ports(8500, 8600) and g2.cfg["port_1200"] == 8500)
g2.set(port_1200=9100, port_2400=9200)
g3 = P.PacketPorts(gd, logs.append, lambda m: True)
check("ports the operator saved stay his", not g3.use_ports(8100, 8200) and g3.cfg["port_1200"] == 9100)

try:
    import sara_pingpong as SP
    import gateway_role as GR

    class Fake:
        DIREWOLF_PORTS = SP.App.DIREWOLF_PORTS
        GATEWAY_PACKET_PORTS = SP.App.GATEWAY_PACKET_PORTS

        def after(self, ms, fn):
            pass

        def _log(self, m):
            logs.append(m)
    f = Fake()
    f.radio_number, f.station_role = 2, GR.ROLE_GATEWAY
    f.aprs = E.AprsStation(tempfile.mkdtemp(), tempfile.mkdtemp(), logs.append, lambda: "", lambda m: False)
    f.packet = P.PacketPorts(tempfile.mkdtemp(), logs.append, lambda m: True)
    SP.App._packet_role(f)
    check("gateway radio 2: packet on 8500 / 8600 (its UZ7HO UHF ports)",
          (f.packet.cfg["port_1200"], f.packet.cfg["port_2400"]) == (8500, 8600))
    check("radio 2: its own Direwolf ports beside radio 1's",
          (f.aprs.cfg["udp_port"], f.aprs.cfg["kiss_port"]) == (8735, 8736))
    v = Fake()
    v.radio_number, v.station_role = 1, GR.ROLE_VOLUNTEER
    v.aprs = E.AprsStation(tempfile.mkdtemp(), tempfile.mkdtemp(), logs.append, lambda: "", lambda m: False)
    v.packet = P.PacketPorts(tempfile.mkdtemp(), logs.append, lambda m: True)
    SP.App._packet_role(v)
    check("a volunteer keeps 8101 / 8102", (v.packet.cfg["port_1200"], v.packet.cfg["port_2400"]) == (8101, 8102))

    class Live:
        def __init__(self, st):
            self.st = st

        def fresh(self):
            return self.st

    class W:
        def __init__(self, st):
            self.live = Live(st)
    f._gw_watch = W({"state": "linked", "peer": "DU3FS-10"})
    check("a VARA session on BPQ32's VerityRF holds packet back", SP.App._vara_linked(f))
    f._gw_watch = W({"state": "listen", "ptt": False})
    check("...and an idle VerityRF doesn't", not SP.App._vara_linked(f))
    f._gw_watch = W({"state": "listen", "ptt": True})
    check("...nor does packet go while VerityRF is keyed", SP.App._vara_linked(f))
except ImportError as ex:
    print("(sara_pingpong not importable here: gateway checks skipped)", ex)

print("== KISS TCP ports ==")
check("ports open", pk.start() == "" and pk.listening())
c12 = socket.create_connection(("127.0.0.1", pk.cfg["port_1200"]), timeout=3)
c24 = socket.create_connection(("127.0.0.1", pk.cfg["port_2400"]), timeout=3)
time.sleep(0.3)
snap = pk.snapshot()
check("each program seen on its port", snap["ports"]["1200"]["clients"] == 1 and snap["ports"]["2400"]["clients"] == 1,
      str(snap["ports"]))
frames = [iframe("DW3IRF", "K6IRF-10", n, 0, b"hello %d" % n) for n in range(3)]
c12.sendall(b"".join(A.kiss_wrap(f) for f in frames) + bytes([0xC0, 0x01, 30, 0xC0]))
for _ in range(30):
    if sent:
        break
    time.sleep(0.05)
time.sleep(0.3)
check("a window of 3 frames goes out in one key-up", len(sent) == 1, str(len(sent)))
aud = sent[0](300, 0.4, 150) if sent else np.zeros(0)
check("...as 1200 audio of the right length", 0.9 < len(aud) / len(A.modulate_frames(frames, 300, 3, baud=1200,
                                                                                     amplitude=0.4)) < 1.2)
check("the program's TXDELAY is noted", pk.ports[1200].kiss.get("txdelay") == 30)
check("monitor shows what was sent", any(m["dir"] == "TX" and "hello 0" in m["text"] for m in pk.snapshot()["monitor"]))
sent.clear()
c24.sendall(A.kiss_wrap(sabm("DW3IRF", "K6IRF-10")))
for _ in range(30):
    if sent:
        break
    time.sleep(0.05)
a24 = sent[0](300, 0.4, 150) if sent else np.zeros(0)
a12 = A.modulate_frames([sabm("DW3IRF", "K6IRF-10")], 300, 15, baud=1200)
check("the 2400 port sends 2400 (same lead and tail time, half the data time)",
      sent and len(a24) < len(a12), f"{len(a24)} {len(a12)}")
# receive
c12.settimeout(2)
heard = iframe("K6IRF-10", "DW3IRF", 0, 1, b"*** Connected")
pk.on_frame(0, heard)
d = c12.recv(1000)
check("a frame Direwolf heard at 1200 goes to the 1200 program", A.KissReader().feed(d) == [heard])
c24.settimeout(0.5)
try:
    c24.recv(1000)
    leaked = True
except socket.timeout:
    leaked = False
check("...and not to the 2400 program", not leaked)
pk.on_frame(0, frames[0])
c12.settimeout(0.5)
try:
    c12.recv(1000)
    echo = True
except socket.timeout:
    echo = False
check("our own frame decoded back is not handed back", not echo)
sent.clear()
c12.settimeout(3)
c12.sendall(bytes([0xC0, 0x0C, 0x12, 0x34]) + frames[1] + bytes([0xC0]))
d = c12.recv(100)
check("BPQ ACKMODE: the tag comes back once sent", d == bytes([0xC0, 0x0C, 0x12, 0x34, 0xC0]) and len(sent) == 1, d.hex())
# v0.9.258: BPQ32's CHANNEL=B talks KISS port 1 -- frames go back to it on port 1
cb = socket.create_connection(("127.0.0.1", pk.cfg["port_1200"]), timeout=3)
cb.settimeout(3)
time.sleep(0.2)
cb.sendall(bytes([0xC0, 0x11, 35, 0xC0]))                    # TXDELAY on port 1, as BPQ32 sends first
time.sleep(0.2)
pk.on_frame(0, iframe("DU3FS-10", "DX1PRD-10", 0, 0, b"channel B"))
d = cb.recv(1000)
check("a program on KISS port 1 (BPQ32 CHANNEL=B) gets its frames on port 1",
      d[:2] == bytes([0xC0, 0x10]), d[:4].hex())
sent.clear()
cb.sendall(bytes([0xC0, 0x1C, 0x00, 0x07]) + frames[2] + bytes([0xC0]))
d = cb.recv(100)
check("...and its ACKMODE answer on port 1", d == bytes([0xC0, 0x1C, 0x00, 0x07, 0xC0]), d.hex())
c12.settimeout(1)
try:
    while True:
        c12.recv(1000)        # c12 got the channel-B frame too, on its own port 0
except socket.timeout:
    pass
cb.close()

other = P.PacketPorts(tempfile.mkdtemp(), logs.append, lambda m: True)
other.set(port_1200=pk.cfg["port_1200"], use_2400=False)
e2 = other.start()
check("a second copy can't take a port already in use (0.9.257)", "in use" in e2 or "1200" in e2, e2)
other.stop()
pk.stop()
c12.close(); c24.close()
check("ports closed", not pk.listening())
busy = P.PacketPorts(tempfile.mkdtemp(), logs.append, lambda m: False)
busy.why_not = "SARA FM's modem is not started (press Start)"
busy._send(busy.ports[1200], [(frames[0], None)])
check("not sent: the log says why (0.9.257)", any("not sent -- SARA FM's modem is not started" in l for l in logs),
      str(logs[-2:]))

dw = os.environ.get("DIREWOLF") or shutil.which("direwolf")
if dw:
    print("== over the air through Direwolf: 1200 and 2400 together ==")
    d2 = tempfile.mkdtemp()
    os.makedirs(os.path.join(d2, "direwolf"))
    shutil.copy(dw, os.path.join(d2, "direwolf", "direwolf"))
    st = E.AprsStation(d2, d2, logs.append, lambda: "", lambda m: False)
    st.cfg["udp_port"], st.cfg["kiss_port"] = free_port(), free_port()
    got = []

    class Hook:
        def enabled(self):
            return True

        def centre_2400(self):
            return 1700.0

        def on_frame(self, port, frame):
            got.append((port, frame))
    st.packet = Hook()
    check("Direwolf starts for packet alone (APRS off, no callsign)", st.needed() and st.start() == "")
    for _ in range(150):
        if st.status == "listening":
            break
        time.sleep(0.1)
    if st.status != "listening":
        for root, _d, fs in os.walk(d2):
            for f in fs:
                if f.endswith(".log") or f.endswith(".txt") or f.endswith(".conf"):
                    print("---", f); print(open(os.path.join(root, f), errors="replace").read()[-800:])
        print("logs:", logs[-6:])
    check("Direwolf's KISS port connected", st.status == "listening", st.status)
    for _ in range(25):                      # a second of quiet first, while Direwolf settles
        st.feed(np.zeros(2048, np.float32))
        time.sleep(0.04)
    f1 = iframe("K6IRF-10", "DW3IRF", 1, 2, b"over the air at 1200")
    f2 = iframe("DX1PRD-10", "DW3IRF", 3, 4, b"over the air at 2400, UZ7HO style")
    rng = np.random.default_rng(5)
    sig = np.concatenate([np.zeros(9600, np.float32),
                          A.modulate_frames([f1], 300, 3, baud=1200, amplitude=0.4), np.zeros(9600, np.float32),
                          A.modulate_frames([f2], 300, 3, baud=2400, centre_hz=1700, amplitude=0.4),
                          np.zeros(9600, np.float32)])
    sig = sig + rng.normal(0, 0.03, len(sig)).astype(np.float32)
    for i in range(0, len(sig), 2048):
        st.feed(sig[i:i + 2048])
        time.sleep(2048 / 48000 * 0.5)
    for _ in range(50):
        if len(got) >= 2:
            break
        time.sleep(0.1)
    check("the 1200 frame arrives on port 0", (0, f1) in got, str(got))
    check("the 2400 frame arrives on port 1", (1, f2) in got, str(got))
    # v0.9.259: a second copy on the same PC, same ports in its settings
    d3 = tempfile.mkdtemp()
    os.makedirs(os.path.join(d3, "direwolf"))
    shutil.copy(dw, os.path.join(d3, "direwolf", "direwolf"))
    st2 = E.AprsStation(d3, d3, logs.append, lambda: "", lambda m: False)
    st2.cfg["udp_port"], st2.cfg["kiss_port"] = st.cfg["udp_port"], st.cfg["kiss_port"]
    st2.packet = Hook()
    st2.start()
    for _ in range(150):
        if st2.status == "listening":
            break
        time.sleep(0.1)
    check("a second copy's Direwolf moves to its own ports",
          (st2.cfg["udp_port"], st2.cfg["kiss_port"]) == (st.cfg["udp_port"] + 10, st.cfg["kiss_port"] + 10),
          str((st2.cfg["udp_port"], st.cfg["udp_port"])))
    check("...and both run", st.running() and st2.running() and st2.status == "listening", st2.status)
    st2.stop()
    st.stop()
    check("stopped", not st.running())
else:
    print("(no Direwolf here: the over-the-air loop is skipped)")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
