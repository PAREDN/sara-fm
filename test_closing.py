"""v0.9.181 -- teardown must not poison what the next connection resumes from.

Field (DV1UK -> DW1IRF, 2026-12-01). A session ran its whole length in
16QAM Wide C, FEC 0%, nothing lost, sent its disconnect, and one second
later a straggling report stepped it down:

    12:46:50  TX  [16QAM Wide C]  {DISCp}
    12:46:51  16QAM Wide C -> QPSK Wide  (they report S/N 20 dB)
    12:51:16  QPSK Wide -> QPSK  (new connection: starting fresh)

The next two messages ran their entire length in narrow QPSK -- 61 and 81
frames -- at roughly half the throughput of the message before them.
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


C16 = o.MOD_QAM16_WIDE_C


def R(mode, snr, car, fec=0, bad=0):
    return la.Report(mode, 7, bad, snr, fec, fec, caps=la.my_caps(), carrier_snr_db=car)


def climb(c, peer, t=100.0):
    for _ in range(40):
        m = c.mode_for(peer, now=t)
        if m == C16:
            return t
        c.on_report(peer, R(m, 32, 20), now=t)
        t += 20.0
    return t


# ---- the field sequence -------------------------------------------------
c = la.SpeedController(on_change=lambda *a: None)
t = climb(c, "DV1UK")
ok("the session reaches 16QAM Wide C", c.mode_for("DV1UK", now=t) == C16)

c.session_closing("DV1UK")                       # the DISC goes out
# The field report: carriers under the floor, FEC used but below the "heavy"
# threshold, nothing lost -- which is why its reason read "S/N 20 dB". The
# figure must sit above CLEAN_PROBE_FEC_PCT (v0.9.183) for the predictive
# step down to fire at all, which is what made it poison the resume state.
c.on_report("DV1UK", R(C16, 20, 6, fec=la.CLEAN_PROBE_FEC_PCT + 8), now=t + 1)
ok("a report after the DISC does not move the rung",
   c.mode_for("DV1UK", now=t + 2) == C16, c.mode_for("DV1UK", now=t + 2))

nxt = c.new_connection("DV1UK", now=t + 270)     # the 4m31s gap in the field
ok("...so the next connection resumes high, not at narrow QPSK",
   nxt not in (o.MOD_QPSK, o.MOD_BPSK), la.NAMES.get(nxt))
ok("...and specifically not two rungs down", nxt != o.MOD_QPSK, la.NAMES.get(nxt))

# ---- without the fix this is what happened ------------------------------
c2 = la.SpeedController(on_change=lambda *a: None)
t2 = climb(c2, "OLD")
c2.on_report("OLD", R(C16, 20, 6, fec=la.CLEAN_PROBE_FEC_PCT + 8), now=t2 + 1)   # no session_closing() call
nxt2 = c2.new_connection("OLD", now=t2 + 270)
ok("(the unfixed path really does fall to narrow QPSK, so the test bites)",
   nxt2 == o.MOD_QPSK, la.NAMES.get(nxt2))

# ---- the freeze must not outlive the session ----------------------------
c3 = la.SpeedController(on_change=lambda *a: None)
t3 = climb(c3, "P")
c3.session_closing("P")
c3.new_connection("P", now=t3 + 100)
c3.on_report("P", R(c3.mode_for("P", now=t3 + 101), 10, 2, bad=5), now=t3 + 102)
ok("after a new connection the ladder adapts again",
   c3.mode_for("P", now=t3 + 103) != C16, c3.mode_for("P", now=t3 + 103))

# ---- during teardown real trouble is still ignored, by design -----------
c4 = la.SpeedController(on_change=lambda *a: None)
t4 = climb(c4, "Q")
c4.session_closing("Q")
c4.on_report("Q", R(C16, 10, 2, fec=90, bad=9), now=t4 + 1)
ok("even a bad report during teardown leaves the rung alone",
   c4.mode_for("Q", now=t4 + 2) == C16)

# ---- robustness ----------------------------------------------------------
c5 = la.SpeedController(on_change=lambda *a: None)
for bad in (None, "", "NEVER-HEARD"):
    try:
        c5.session_closing(bad)
        raised = False
    except Exception as ex:
        raised = repr(ex)
    ok(f"session_closing({bad!r}) is safe", raised is False, raised)
c6 = la.SpeedController(on_change=lambda *a: None)
t6 = climb(c6, "SSID")
c6.session_closing("SSID-10")
c6.on_report("SSID", R(C16, 20, 6, fec=la.CLEAN_PROBE_FEC_PCT + 8), now=t6 + 1)
ok("the SSID does not matter for the freeze", c6.mode_for("SSID", now=t6 + 2) == C16)

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
