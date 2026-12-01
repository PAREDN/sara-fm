"""v0.9.180 -- telling a third station apart from the one being worked.

Field (DW1IRF, 2026-11-30): 52 carrier-sense hold-offs totalling 228 s, and
zero of them within 8 s of any DV1UK transmission. Four minutes of a
twelve-minute test lost to a station outside the exchange, invisible in the
report until two stations' logs were cross-referenced by hand.
"""
import sys

import channel_share as cs

pas = [0]
fail = []


def ok(name, cond, got=None):
    if cond:
        pas[0] += 1
        print(f"[PASS] {name}")
    else:
        fail.append(name)
        print(f"[FAIL] {name} -- {got}")


# ---- the field case ------------------------------------------------------
c = cs.ChannelShare(clock=lambda: 1000.0)
for _ in range(52):
    c.note_hold(4.4, last_peer_rx_s=None, level_dbfs=-12.0, now=1000.0)
out = "\n".join(c.report_lines(session_s=720.0, peer_name="DV1UK"))
ok("a third station is counted separately", c.other_n == 52 and c.peer_n == 0,
   f"{c.other_n}/{c.peer_n}")
ok("...and its total time is reported", f"{c.other_s:.0f}" == "229", c.other_s)
ok("...and it says the peer was not transmitting", "did not coincide" in out)
ok("...and gives the share of the run", "32%" in out, out)
ok("...and flags a strong local signal", "strong local signal" in out)

# ---- ordinary half-duplex must not be accused ---------------------------
c2 = cs.ChannelShare(clock=lambda: 1000.0)
for _ in range(20):
    c2.note_hold(0.8, last_peer_rx_s=998.0, level_dbfs=-9.0, now=1000.0)
out2 = "\n".join(c2.report_lines(session_s=720.0, peer_name="DV1UK"))
ok("waiting for the peer is attributed to the peer", c2.peer_n == 20 and c2.other_n == 0)
ok("...and explicitly says nothing is wrong", "nothing to fix" in out2)
ok("...and does not accuse anyone", "SOMEBODY ELSE" not in out2, out2)

# ---- the boundary --------------------------------------------------------
c3 = cs.ChannelShare(clock=lambda: 1000.0)
c3.note_hold(2.0, last_peer_rx_s=1000.0 - cs.PEER_WINDOW_S + 0.1, now=1000.0)
ok("a hold just inside the window is the peer's", c3.peer_n == 1 and c3.other_n == 0)
c3.note_hold(2.0, last_peer_rx_s=1000.0 - cs.PEER_WINDOW_S - 0.1, now=1000.0)
ok("...and just outside it is somebody else's", c3.other_n == 1)

# A peer frame decoded in the FUTURE (clock jump) must not be trusted as an
# excuse; it falls to "other", which is the safe side only if it is rare --
# but it must never raise.
c4 = cs.ChannelShare(clock=lambda: 1000.0)
c4.note_hold(2.0, last_peer_rx_s=2000.0, now=1000.0)
ok("a peer timestamp in the future does not crash", c4.peer_n + c4.other_n == 1)

# ---- short holds are turnaround, not occupancy --------------------------
c5 = cs.ChannelShare(clock=lambda: 1000.0)
for _ in range(50):
    c5.note_hold(0.05, last_peer_rx_s=None, now=1000.0)
ok("sub-threshold holds are ignored entirely", c5.peer_n == 0 and c5.other_n == 0)
ok("...so a quiet run reports nothing at all", c5.report_lines() == [], c5.report_lines())

# ---- rubbish in, nothing out --------------------------------------------
c6 = cs.ChannelShare(clock=lambda: 1000.0)
for bad in (None, "x", float("nan"), -1.0):
    try:
        c6.note_hold(bad, last_peer_rx_s=None, now=1000.0)
        raised = False
    except Exception as ex:
        raised = repr(ex)
    ok(f"an unusable duration ({bad!r}) is ignored, not fatal", raised is False, raised)
ok("...and nothing was counted from any of it", c6.other_n == 0, c6.other_n)
c7 = cs.ChannelShare(clock=lambda: 1000.0)
for bad in (None, "x", float("nan"), 999.0, -999.0):
    try:
        c7.note_hold(2.0, last_peer_rx_s=None, level_dbfs=bad, now=1000.0)
        raised = False
    except Exception as ex:
        raised = repr(ex)
    ok(f"an unusable level ({bad!r}) is ignored, not fatal", raised is False, raised)
ok("...and an implausible level is not averaged in", c7.other_level_n == 0, c7.other_level_n)
ok("...while the holds themselves still counted", c7.other_n == 5, c7.other_n)

print(f"\n{pas[0]} passed, {len(fail)} failed")
if fail:
    sys.exit(1)
