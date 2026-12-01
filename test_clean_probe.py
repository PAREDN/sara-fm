"""v0.9.182 -- the clean probe must be reachable on a real link.

Field (DV1UK -> DW1IRF, 2026-12-01, and every receive test for months).
DW1IRF reports S/N 20 dB; UP_SNR_TO[QPSK Wide] is 21. One decibel short of
the normal step up -- which is exactly the case v0.9.17's clean probe was
written for. It never fired, because CLEAN_PROBE_FEC_PCT was 4 and one
repaired byte of a twelve-byte-correcting block is 8.3%.
"""
import sys

import link_adapt as la
import ofdm_core as o

pas = [0]
fail = []


def ok(name, cond, got=None):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name} -- {got}")


ONE_BYTE = round(100 / 12)      # 8  -- the smallest FEC a frame can report
TWO_BYTES = round(200 / 12)     # 17
THREE_BYTES = round(300 / 12)   # 25

ok("one repaired byte used to exceed the spotless bar", ONE_BYTE > 4)
ok("...and now does not", ONE_BYTE <= la.CLEAN_PROBE_FEC_PCT)
ok("two repaired bytes are still spotless", TWO_BYTES <= la.CLEAN_PROBE_FEC_PCT)
ok("three are not", THREE_BYTES > la.CLEAN_PROBE_FEC_PCT, THREE_BYTES)
ok("the probe stays stricter than the normal step up",
   la.CLEAN_PROBE_FEC_PCT < la.UP_FEC_MAX_PCT)


def R(mode, snr, fec):
    return la.Report(mode, 7, 0, snr, fec, fec, caps=la.my_caps(), carrier_snr_db=20)


def run(fec_pct, reports=12, snr=20):
    """The field case: narrow QPSK, S/N one dB under the step up."""
    c = la.SpeedController(on_change=lambda *a: None)
    t = 1000.0
    c.new_connection("DW1IRF", now=t)
    start = c.mode_for("DW1IRF", now=t)
    for _ in range(reports):
        t += 20.0
        c.on_report("DW1IRF", R(c.mode_for("DW1IRF", now=t), snr, fec_pct), now=t)
    return start, c.mode_for("DW1IRF", now=t + 1)


start, got = run(ONE_BYTE)
ok("a link at S/N 20 dB using one FEC byte now climbs out of narrow QPSK",
   got != start, f"{la.NAMES.get(start)} -> {la.NAMES.get(got)}")
ok("...and reaches at least QPSK Wide",
   la.LADDER.index(got) >= la.LADDER.index(o.MOD_QPSK_WIDE), la.NAMES.get(got))

_, got2 = run(TWO_BYTES)
ok("two FEC bytes also climb", got2 != start, la.NAMES.get(got2))

# Heavy FEC must still hold it down: the probe is for links with margin.
_, got3 = run(THREE_BYTES + 20)
ok("a link burning most of its FEC does not probe up",
   got3 == start, la.NAMES.get(got3))

# And a genuinely weak signal must not be dragged up by this path.
# A weak signal must not be dragged UP by this path; stepping down is right.
_, got4 = run(ONE_BYTE, snr=10)
ok("a weak signal is never probed upward",
   la.LADDER.index(got4) <= la.LADDER.index(start),
   f"{la.NAMES.get(start)} -> {la.NAMES.get(got4)}")

# ---- v0.9.183: promote and demote on the same standard ------------------
# Field (DV1UK -> DW1IRF, 2026-12-01): four climb/drop round trips in one
# run, each promotion citing a spotless report and each demotion citing a
# report of the same quality.
C16 = o.MOD_QAM16_WIDE_C
W = o.MOD_QPSK_WIDE


def Rc(mode, snr, car, fec=0, bad=0):
    return la.Report(mode, 7, bad, snr, fec, fec, caps=la.my_caps(), carrier_snr_db=car)


def climb_to(c, peer, target, t=1000.0):
    for _ in range(60):
        if c.mode_for(peer, now=t) == target:
            return t
        c.on_report(peer, Rc(c.mode_for(peer, now=t), 32, 22), now=t)
        t += 20.0
    return t


c = la.SpeedController(on_change=lambda *a: None)
t = climb_to(c, "A", C16)
ok("reaches 16QAM Wide C", c.mode_for("A", now=t) == C16)
# The exact field report: carriers under the floor, a little FEC, nothing lost.
c.on_report("A", Rc(C16, 19, 6, fec=la.CLEAN_PROBE_FEC_PCT), now=t + 10)
ok("a report that is spotless by the probe's own bar does not demote it",
   c.mode_for("A", now=t + 11) == C16, la.NAMES.get(c.mode_for("A", now=t + 11)))

c2 = la.SpeedController(on_change=lambda *a: None)
t2 = climb_to(c2, "B", C16)
c2.on_report("B", Rc(C16, 19, 6, fec=la.CLEAN_PROBE_FEC_PCT + 8), now=t2 + 10)
ok("...while a dirtier report still demotes", c2.mode_for("B", now=t2 + 11) != C16)

c3 = la.SpeedController(on_change=lambda *a: None)
t3 = climb_to(c3, "C", C16)
c3.on_report("C", Rc(C16, 19, 6, fec=62), now=t3 + 10)
ok("the field's real 'FEC 62% used' demotion still fires",
   c3.mode_for("C", now=t3 + 11) != C16)

c4 = la.SpeedController(on_change=lambda *a: None)
t4 = climb_to(c4, "D", C16)
c4.on_report("D", Rc(C16, 19, 6, fec=2, bad=1), now=t4 + 10)
ok("a lost frame still demotes however clean the FEC", c4.mode_for("D", now=t4 + 11) != C16)

c5 = la.SpeedController(on_change=lambda *a: None)
t5 = climb_to(c5, "E", C16)
c5.on_report("E", Rc(C16, 12, 6, fec=2), now=t5 + 10)   # under DOWN_SNR_DB
ok("a fading preamble S/N still demotes", c5.mode_for("E", now=t5 + 11) != C16)

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
