"""v0.9.239: the far station sets our level (link_adapt.LevelLoop), after
Aether FM's ADR-0117 (KK4ODA). Formats and compatibility, the control law,
and the loop closed over the simulated FM channel with a mic limiter: from
too hot and from too quiet it settles near the same best level."""
import os
import sys
import tempfile
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(tempfile.mkdtemp())
import ofdm_core as ofdm       # noqa: E402
import fm_channel as fc        # noqa: E402
import link_adapt as la        # noqa: E402
import bpq_bridge as bb        # noqa: E402

pas, fail = [0], []


def ok(name, cond, detail=""):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name}  {detail}")


print("-- on the air: the tag and the report")
batch = bb.pack_batch([b"\x96" * 20, b"\x40" * 30])
rep = la.Report(la.ofdm.MOD_QPSK_WIDE, 3, 0, 26, 12, 4, la.MY_CAPS, 20, level_delta_q=-6, level_n=(2, 3))
both = la.attach_level_tag(la.attach_report(batch, rep), 1)
r2 = la.split_report(both)
ok("report + tag: the report reads back whole, level fields included",
   r2 == rep and r2.level_delta_q == -6 and r2.level_n == (2, 3), str(r2))
ok("...and the tag says louder", la.split_level_tag(both) == 1)
ok("a tag alone (no report yet) reads as quieter, and no report", la.split_level_tag(la.attach_level_tag(batch, 0)) == 0
   and la.split_report(la.attach_level_tag(batch, 0)) is None)
ok("the AX.25 frames are untouched (BPQ32 never sees the tag)",
   bb.unpack_batch(both) == bb.unpack_batch(batch))
old_rx = la.parse_report(both[la._frames_end(both):])          # how a pre-0.9.239 receiver reads it
ok("a receiver older than this reads its report exactly as before",
   old_rx.mode == rep.mode and old_rx.snr_db == 26 and old_rx.caps == la.MY_CAPS and old_rx.carrier_snr_db == 20)
old_report = batch + rep.pack()[:la.REPORT_LEN + 2]              # what an older sender sends
ok("an older sender's report: no tag, no level fields",
   la.split_level_tag(old_report) is None and la.split_report(old_report).level_delta_q is None)
ok("a non-batch (a ping) never gets a tag", la.attach_level_tag(b"PING DW1IRF", 1) == b"PING DW1IRF")
ok("this station says it measures (CAP_LEVEL)", la.my_caps() & la.CAP_LEVEL and la.MY_CAPS & la.CAP_LEVEL)

print("\n-- the receiver's measurement")
rs = la.RxStats()
for q, lo in ((20.0, 1), (18.0, 0), (21.0, 1)):
    rs.on_frame("K6IRF", ofdm.MOD_QPSK_WIDE, 28, 0, 100, carrier_snr_db=q, louder=lo)
r = rs.take_report("K6IRF")
ok("fewer than 2 of each level: no verdict yet", r.level_delta_q is None and r.level_n == (1, 2), str(r))
rs.on_frame("K6IRF", ofdm.MOD_QPSK_WIDE, 28, 0, 100, carrier_snr_db=17.0, louder=0)
r = rs.take_report("K6IRF")
ok("...kept until there are: louder 20.5 vs quieter 17.5 -> +3.0 dB", r.level_delta_q == 12, str(r))
rs.on_frame("K6IRF", ofdm.MOD_QPSK_WIDE, 28, 0, 100, carrier_snr_db=20.0, louder=1)
rs.on_frame("K6IRF", ofdm.MOD_QAM16_WIDE, 28, 0, 100, carrier_snr_db=20.0, louder=0)
ok("a mode change starts the measurement again", rs.peers["K6IRF"].lv == ([20.0], []))

print("\n-- the control law")
L = la.LevelLoop()
mk = lambda dq, mode=ofdm.MOD_QPSK_WIDE, caps=la.MY_CAPS: la.Report(mode, 4, 0, 25, 5, 2, caps, 20, dq, (2, 2))
ok("no CAP_LEVEL from them: no dither, no tag", L.next_frame("DV1UK-10") is None)
L.on_report("DV1UK-10", mk(None, caps=la.CAP_QAM16))
ok("...an older SARA FM is left exactly as before", L.next_frame("DV1UK-10") is None)
L.on_report("DV1UK-10", mk(None))
a, b = L.next_frame("DV1UK-10"), L.next_frame("DV1UK-10")
ok("with it: alternate frames 1.5 dB under and over the level",
   {a[0], b[0]} == {0, 1} and abs(20 * np.log10(max(a[1], b[1]) / min(a[1], b[1])) - 3.0) < 1e-6, (a, b))
L.on_report("DV1UK-10", mk(1))
ok("a 0.25 dB difference is inside the deadband", L.offset("DV1UK-10") == 0.0)
L.on_report("DV1UK-10", mk(-12))
ok("quieter better by 3 dB: down 1 dB", abs(L.offset("DV1UK-10") + 1.0) < 1e-9, L.offset("DV1UK-10"))
L.on_report("DV1UK-10", mk(-40))
ok("quieter better by 10 dB (clipping): down 2 dB at once", abs(L.offset("DV1UK-10") + 3.0) < 1e-9)
L.on_report("DV1UK-10", mk(4))
ok("louder better by 1 dB: up 0.5 dB", abs(L.offset("DV1UK-10") + 2.5) < 1e-9)
L.on_report("DV1UK-10", mk(12))
ok("louder better by 3 dB: up 1 dB", abs(L.offset("DV1UK-10") + 1.5) < 1e-9)
L.on_report("DV1UK-10", mk(-40, mode=ofdm.MOD_QAM16_WIDE))
ok("a report on a new mode is not a level verdict", abs(L.offset("DV1UK-10") + 1.5) < 1e-9)
for _ in range(30):
    L.on_report("DV1UK-10", mk(-60, mode=ofdm.MOD_QAM16_WIDE))
ok("never below -12 dB", L.offset("DV1UK-10") == L.MIN_DB)
for _ in range(60):
    L.on_report("DV1UK-10", mk(60, mode=ofdm.MOD_QAM16_WIDE))
ok("never above +6 dB", L.offset("DV1UK-10") == L.MAX_DB)
L.enabled = False
ok("turned off: the TX level setting as it is", L.next_frame("DV1UK-10") is None
   and L.on_report("DV1UK-10", mk(-40, mode=ofdm.MOD_QAM16_WIDE)) is None and L.offset("DV1UK-10") == L.MAX_DB)
L.enabled = True
d = L.to_dict()
L2 = la.LevelLoop()
L2.load(d)
ok("each station's level is kept for next time", L2.offset("DV1UK-10") == L.MAX_DB, d)
L2.forget("DV1UK")
ok("Auto-Tune for a station starts it from its new TX level", L2.offset("DV1UK-10") == 0.0)

print("\n-- v0.9.241: one of the two levels doesn't get through at all (DW1IRF -> DX1FLR-10)")
L = la.LevelLoop()
L.load({"DX1FLR-10": -6.8})
lost = lambda lo, hi: la.Report(ofdm.MOD_QAM16_WIDE, 3, 0, 29, 0, 0, la.MY_CAPS, 22, None, (lo, hi))
ok("two louder frames and no quieter ones: not enough to say yet",
   L.on_report("DX1FLR-10", lost(0, 2)) is None and L.offset("DX1FLR-10") == -6.8)
m = L.on_report("DX1FLR-10", lost(0, 3))
ok("three louder, none quieter: up the whole dither span (3 dB) and say why",
   abs(L.offset("DX1FLR-10") + 3.8) < 1e-9 and m and "only our louder frames" in m, (L.offset("DX1FLR-10"), m))
ok("...the same evidence isn't counted twice", L.on_report("DX1FLR-10", lost(0, 4)) is None
   and abs(L.offset("DX1FLR-10") + 3.8) < 1e-9)
ok("...but more of it is", L.on_report("DX1FLR-10", lost(0, 6)) is not None and abs(L.offset("DX1FLR-10") + 0.8) < 1e-9)
L2 = la.LevelLoop()
L2.on_report("X", lost(0, 0))
L2.on_report("X", lost(4, 0))
ok("only the quieter ones arriving (louder clipped beyond decoding): down 3 dB", abs(L2.offset("X") + 3.0) < 1e-9)

print("\n-- v0.9.242: and it remembers where that level vanished (DW1IRF -> DX1FLR-10, 3 stalls in 8 min)")
L = la.LevelLoop()
L.load({"DX1FLR-10": -6.8})
L.on_report("DX1FLR-10", lost(0, 3))
ok("after the rescue (-6.8 -> -3.8), a floor 0.5 dB above where the quieter frames vanished: -4.8",
   L.floors() == {"DX1FLR-10": -4.8}, L.floors())
for _ in range(10):
    L.on_report("DX1FLR-10", la.Report(ofdm.MOD_QAM16_WIDE, 4, 0, 25, 0, 0, la.MY_CAPS, 20, -16, (2, 2)))
ok("quieter keeps measuring better (as at DX1FLR), but the level stops at the floor, not the cliff",
   L.offset("DX1FLR-10") == -4.8, L.offset("DX1FLR-10"))
L2 = la.LevelLoop()
L2.load(L.to_dict())
L2.load_floors(L.floors())
ok("the floor is kept for next time", L2.floors() == {"DX1FLR-10": -4.8})
L2.forget("DX1FLR")
ok("Auto-Tune / Save for the station clears it", L2.floors() == {} and L2.offset("DX1FLR-10") == 0.0)

print("\n-- in SARA FM: the TX side and the reports")
import sara_pingpong as sp   # noqa: E402
st = types.SimpleNamespace(bridge=object(), link_stats=la.RxStats(), level_loop=la.LevelLoop(), _verbose_rx=False)
logged = []
st._log, st._save_settings = logged.append, lambda: None
frame = bytes([0x96, 0x70, 0x9a, 0x9a, 0x9e, 0x40, 0xe0, 0x88, 0x84, 0x86, 0x8a, 0x8c, 0x40, 0x61, 0x00, 0xf0]) + b"hi"
pl = bb.pack_batch([frame])
hop = la.first_frame_hops(pl)[0]
out = sp.App._finalize_payload(st, pl, ofdm.MOD_QPSK_WIDE)
ok("to a station that hasn't said it measures: the batch goes out as before", out == pl, out)
sp.App._level_report(st, hop, mk(None))
out = sp.App._finalize_payload(st, pl, ofdm.MOD_QPSK_WIDE)
ok("once it has: tagged, with this frame's level", isinstance(out, tuple) and la.split_level_tag(out[0]) in (0, 1)
   and abs(abs(20 * np.log10(out[1])) - 1.5) < 1e-9, out)
sp.App._level_report(st, hop, mk(-40))
ok("a big step is logged and kept", any("Auto level to" in m for m in logged) and st.level_loop.offset(hop) == -2.0,
   logged)
ok("the station report line names it", "-2.0 dB" in sp.App._level_summary(st), sp.App._level_summary(st))
st.level_loop.peers[hop].floor_db = -3.0
st.level_loop.peers[hop].offset_db = -3.0
ok("...with its floor", "(not below -3.0)" in sp.App._level_summary(st), sp.App._level_summary(st))

print("\n-- closed over the simulated FM channel (mic limiter, QPSK Wide)")
rng = np.random.default_rng(7)
KNEE, BASE = 0.35, 0.4
MOD = ofdm.MOD_QPSK_WIDE
_b = ofdm.frame_encode(bb.pack_batch([b"y" * 100]), modulation=MOD)
_a = np.concatenate([np.zeros(9600), np.clip(_b * BASE, -KNEE, KNEE)])
_y = fc.receive(_a, np.ones(len(_a), bool), 60, rng, out_gain=1.0)
RXG = 10 ** (-12 / 20) / np.sqrt(np.mean(_y[9600:] ** 2))      # the far station's RX level, set once


def decode_all(audio, chunk=960):
    rx, out = ofdm.OFDMReceiver(), []
    for i in range(0, len(audio), chunk):
        rx.push(audio[i:i + chunk])
        f = rx.poll()
        while f is not None:
            out.append(f)
            f = rx.poll()
    return out


def run(start_db, rounds, cliff_db=None):
    ll, rs = la.LevelLoop(), la.RxStats()
    ll.load({"B": start_db})
    ll.peers["B"].can = True
    for _ in range(rounds):
        for _k in range(4):
            payload = bb.pack_batch([bytes(rng.integers(0, 256, 120, dtype=np.uint8))])
            louder, mult = ll.next_frame("B")
            if cliff_db is not None and 20 * np.log10(mult) < cliff_db:
                continue                         # below the cliff: lost on the air, as at DX1FLR
            b = ofdm.frame_encode(la.attach_level_tag(payload, louder), modulation=MOD)
            a = np.concatenate([np.zeros(9600), np.clip(b * min(1.0, BASE * mult), -KNEE, KNEE), np.zeros(9600)])
            y = fc.receive(a, np.ones(len(a), bool), 40, rng, out_gain=1.0).astype(np.float64) * RXG
            y += rng.normal(0, 10 ** (-65 / 20), len(y))
            for f in decode_all(y.astype(np.float32)):
                rs.on_frame("A", f.modulation, la.link_snr_db(f), f.fec_corrected, len(f.payload),
                            carrier_snr_db=la.carrier_snr_db(f), louder=la.split_level_tag(f.payload))
        r = rs.take_report("A")
        if r is not None:
            ll.on_report("B", r)
    return ll.offset("B")


hot = run(6.0, 8)
ok("from 6 dB too hot (the limiter clipping): settles near the best level (-4..0 dB)", -4.0 <= hot <= 0.0, hot)
cold = run(-10.0, 12)
ok("from 10 dB too quiet: climbs to the same place", -4.0 <= cold <= 0.5, cold)

cl = run(-9.0, 10, cliff_db=-8.0)
ok("frames below a level cliff are simply lost (DX1FLR): it climbs out and keeps both levels above it",
   cl - la.LevelLoop.DITHER_DB >= -8.0 and cl <= 0.5, cl)

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
