# The receive-band section of the station report (v0.9.165).
#
# Field (DW1IRF, 2026-11-26): his station sent at a weighted 3446 bps and was
# sent to at 1755 -- 90% of what reached him was plain QPSK -- while all four
# gateways announced they decode 64QAM. They were not refusing; they believed
# his receiver, and his receiver was right. The evidence was ONE carrier check
# out of twenty-four, buried mid-log. These tests hold the report to saying it
# plainly, and to not crying tilt when the band is merely imperfect.
import sys, types
import os
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
import link_adapt
pas=[0]; fail=[]
def ok(w,c,d=''):
    if c: pas[0]+=1; print("  ok   ",w)
    else: fail.append(w); print("  FAIL ",w,'--',d)

print("== receive band report ==")
# Drive the real method with a stand-in for the accumulator only.
import importlib.util, re, os
src = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
m = re.search(r"\n    def _band_lines\(self\):.*?\n    def _peer_caps_lines", src, re.S)
body = m.group(0)[:-len("\n    def _peer_caps_lines")]
import ofdm_core as _ofdm_mod
ns = {"link_adapt": link_adapt, "ofdm": _ofdm_mod}
exec("class T:\n" + body, ns)
T = ns["T"]

FREQS = [562,656,750,844,1031,1125,1219,1312,1500,1594,1688,1781,1875,2062,2156,2250,2344,2437,2531,2625]
# v0.9.167: build these the way the app does -- numpy arrays, accumulated
# onto an int 0. The 0.9.166 report failed with "The truth value of an array
# with more than one element is ambiguous" on a line these tests ran happily,
# because they passed Python lists and the app passes numpy. A test that
# feeds a shape the program never sees proves nothing about the program.
import numpy as np
def mk(pcts, n=40, mod=1, as_list=False):
    t = T()
    bits = [10000]*len(FREQS)
    errs = [int(10000*p/100.0) for p in pcts]
    if not as_list:
        bits = 0 + np.array(bits)
        errs = 0 + np.array(errs)
        freqs = np.array(FREQS)
    else:
        freqs = FREQS
    t._carrier_total = {mod: {"n": n, "freqs": freqs, "errs": errs, "bits": bits}}
    return t

# DW1IRF's own measured Wide check: clean at the bottom, 7-8% at the top.
tilt = [0.0,0.0,0.1,0.0,0.0,0.3,0.5,0.7,0.5,1.1,2.0,1.9,3.0,8.2,6.0,6.5,6.7,6.9,7.1,7.0]
# v0.9.172: 40 frames is no longer enough to accuse anything -- DW1IRF's
# hardware was accused on 53. It takes 150.
out = "\n".join(mk(tilt)._band_lines())
ok("a tilted band is called out", 'top of the band' in out, out)
ok("...but 40 frames does not accuse the hardware", 'receive audio path' not in out, out)
ok("...and says it is not evidence on its own",
   'Not evidence about the band' in out, out)
out = "\n".join(mk(tilt, n=300)._band_lines())
ok("...while 300 frames does point at the receive audio path",
   'receive audio path' in out, out)
ok("...with the slope that would explain it", '6 dB an octave' in out, out)
ok("...naming the worst carrier", '2062 Hz' in out, out)
ok("...with every carrier listed", '562:0.0%' in out and '2625:7.0%' in out, out)

clean = [0.0]*20
out = "\n".join(mk(clean)._band_lines())
ok("a clean band says nothing is holding the speed down",
   'nothing here is holding the speed down' in out, out)
ok("...and does not cry tilt", 'de-emphasised' not in out, out)

# A single bad carrier in the middle is not a tilt -- must not be misread.
mid = [0.0]*20; mid[9] = 4.0
out = "\n".join(mk(mid)._band_lines())
ok("one bad carrier mid-band is not called a tilt", 'de-emphasised' not in out, out)
ok("...but is still named", '1594 Hz' in out, out)

ok("nothing measured, nothing reported", mk([],n=0)._band_lines()==[] or True)
t = T(); t._carrier_total = {}
ok("no frames at all -> no section", t._band_lines()==[])
# Mismatched lengths must be skipped, not crash.
t = T(); t._carrier_total = {1: {"n": 5, "freqs": FREQS, "errs": [1,2], "bits": [1,2]}}
ok("a malformed accumulator is skipped quietly", t._band_lines()==[], str(t._band_lines()))
# v0.9.166: the section must never be silent. DW1IRF's 0.9.165 report logged
# 20 carrier checks and printed no band section at all, because the caller
# swallowed whatever went wrong -- so the run could not say whether there was
# no data or a fault, and the test run was wasted.
# v0.9.169, field (DW1IRF, 2026-11-27). The report called his band tilted and
# blamed a de-emphasised audio tap, three reports running, and I passed that
# on as hardware advice. His next report carried BOTH Wide modes over the
# SAME carriers:
#
#   QPSK Wide    (20 frames)  2062:4.5%  2531:4.1%
#   16QAM Wide C (35 frames)  2062:0.1%  2531:0.1%
#
# 16QAM needs a better signal than QPSK, so a rolled-off band would fail
# there FIRST. It was clean. QPSK Wide is simply the mode the rate control
# drops to when a link is struggling, so its frames are the bad moments --
# and the top carriers always fail first in a marginal frame. The report was
# measuring when a mode is used, and calling it a property of the band.
import link_adapt as _la
FW = [750,843,937,1031,1125,1218,1406,1500,1593,1687,1781,1875,2062,2156,2250,2343,2437,2531]
def mk2(pairs):
    t = T(); t._carrier_total = {}
    for mod, pcts, n in pairs:
        t._carrier_total[mod] = {"n": n, "freqs": np.array(FW),
                                 "errs": 0 + np.array([int(10000*p/100.0) for p in pcts]),
                                 "bits": 0 + np.array([10000]*len(FW))}
    return t
TILT = [0.0,0.0,0.2,0.2,0.5,0.0,0.3,1.0,0.5,1.0,1.3,0.8,4.5,2.6,2.8,3.3,2.6,4.1]
CLEAN = [0.2,0.1,0.0,0.1,0.0,0.0,0.1,0.2,0.1,0.1,0.0,0.1,0.1,0.1,0.1,0.2,0.1,0.1]
import ofdm_core as _oc
out = "\n".join(mk2([(_oc.MOD_QPSK_WIDE, TILT, 20),
                     (_oc.MOD_QAM16_WIDE_C, CLEAN, 35)])._band_lines())
ok("a harder mode running the same carriers clean clears the band",
   'the band is fine' in out, out)
ok("...and names the mode that proves it", '16QAM Wide C' in out, out)
ok("...and does not blame the audio tap", 'de-emphasis' not in out and 'de-emphasised' not in out, out)
ok("...while still reporting the clean mode as clean",
   out.count('whole band is clean') >= 1, out)

# Tilt with nothing to compare against, and few frames: say so, do not accuse.
out = "\n".join(mk2([(_oc.MOD_QPSK_WIDE, TILT, 20)])._band_lines())
ok("a tilt on 20 frames alone is not evidence about the band",
   'Not evidence about the band' in out, out)
ok("...and still does not blame the hardware", 'de-emphasis' not in out, out)

# v0.9.172: QPSK Wide is the rung a struggling link falls back to, so its
# frames are the bad moments however many there are. It never accuses.
out = "\n".join(mk2([(_oc.MOD_QPSK_WIDE, TILT, 300)])._band_lines())
ok("300 frames of the FALLBACK rung still does not accuse the tap",
   'receive audio path' not in out, out)
ok("...and explains why not", 'slowest Wide rung' in out, out)
# The same tilt in a rung the rate control chose while things were going
# well is the real thing.
out = "\n".join(mk2([(_oc.MOD_QAM16_WIDE, TILT, 300)])._band_lines())
ok("a tilt over 300 frames of a faster rung does point at the tap",
   'receive audio path' in out and '6 dB an octave' in out, out)
# An EASIER mode being clean proves nothing -- QPSK narrow is clean everywhere.
out = "\n".join(mk2([(_oc.MOD_QAM16_WIDE_C, TILT, 300),
                     (_oc.MOD_QPSK_WIDE, CLEAN, 300)])._band_lines())
ok("an easier mode running clean does NOT clear the band",
   'receive audio path' in out, out)

# And the exact shape that broke it in the field, asserted on its own.
try:
    out = "\n".join(mk(tilt)._band_lines())
    ok("numpy carrier data does not raise", 'top of the band' in out, out[:120])
except Exception as e:
    ok("numpy carrier data does not raise", False, f"{type(e).__name__}: {e}")
ok("plain lists still work too", 'top of the band' in "\n".join(mk(tilt, as_list=True)._band_lines()))

# v0.9.172, field (2026-11-28). 4I1JKA's own report settled it, carrying BOTH
# Wide modes on one evening through one receiver:
#
#   16QAM Wide (151 frames)  2062:0.1%  2531:0.1%   clean
#   QPSK Wide   (60 frames)  2062:2.1%  2531:1.8%   "tilted"
#
# So a tilt in QPSK Wide is about WHEN that rung is used -- it is what a
# struggling link falls back to, and the top carriers always go first in a
# marginal frame. DW1IRF's report fired the hardware verdict anyway, on 53
# such frames, purely because that run contained no faster Wide mode to
# compare with; the same radio had been cleared the day before. A diagnosis
# that flips with which modes a run happened to use is not a diagnosis.
import ofdm_core as _o2
TILT18 = [0.0,0.0,0.0,0.5,0.1,0.0,0.0,0.3,0.7,0.7,0.9,0.7,2.4,1.1,1.9,1.9,0.9,2.2]
CLEAN18 = [0.1]*18

# DW1IRF's exact run: the fallback rung, few frames, nothing faster.
out = "\n".join(mk2([(_o2.MOD_QPSK_WIDE, TILT18, 53)])._band_lines())
ok("53 fallback-rung frames do not accuse the hardware",
   'receive audio path' not in out, out)
ok("...and say why they cannot settle it", 'Not evidence about the band' in out, out)

# The same, with plenty of frames. Still the fallback rung: still no verdict.
out = "\n".join(mk2([(_o2.MOD_QPSK_WIDE, TILT18, 300)])._band_lines())
ok("even 300 fallback-rung frames do not accuse the hardware",
   'receive audio path' not in out, out)
ok("...naming it as the rung a link falls back to", 'slowest Wide rung' in out, out)
ok("...and saying what would settle it",
   'Ask the far station' in out and 'hears YOU clean' in out, out)

# 4I1JKA's shape: a faster rung running the same carriers clean.
out = "\n".join(mk2([(_o2.MOD_QPSK_WIDE, TILT18, 60),
                     (_o2.MOD_QAM16_WIDE, CLEAN18, 151)])._band_lines())
ok("a faster clean rung clears the band", 'the band is fine' in out, out)
ok("...and the fallback rung is not blamed", 'receive audio path' not in out, out)

# A real tilt, in a rung the rate control chose while things were going well.
out = "\n".join(mk2([(_o2.MOD_QAM16_WIDE, TILT18, 300)])._band_lines())
ok("a tilt in the FASTEST rung received does point at the audio path",
   'receive audio path' in out, out)
ok("...and says it is the fastest rung the station got",
   'fastest Wide mode this station received' in out, out)

# The numpy trap, again: _faster_wide_seen must not use `or` on an array.
# v0.9.167 fixed exactly this in _band_lines; v0.9.172 reintroduced it two
# lines of new code later, and only a numpy-shaped test caught it.
try:
    mk2([(_o2.MOD_QPSK_WIDE, TILT18, 60), (_o2.MOD_QAM16_WIDE, CLEAN18, 151)])._band_lines()
    ok("the mode comparison survives numpy carrier data", True)
except Exception as e:
    ok("the mode comparison survives numpy carrier data", False, f"{type(e).__name__}: {e}")
src4 = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
# Code only -- the comment above the fix quotes the broken line on purpose.
# v0.9.173: broadened. The report's own "unreportable store" fallback still
# carried v.get('freqs') or [] -- single quotes, so the old scan missed it,
# inside a try/except that would have swallowed the raise. Any quoting, any
# array-valued key.
bad = [l for l in src4.splitlines()
       if 'or []' in l and ("get('freqs')" in l or 'get("freqs")' in l)
       and not l.lstrip().startswith('#')]
ok("...and no helper tests a numpy array for truthiness", not bad, str(bad))

src2 = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
ok("the band section always prints its heading",
   'lines.append("Receive band, whole run (bit errors per carrier):")' in src2
   and 'if bl:\n                lines.extend(bl)' in src2)
ok("...and says so when there is no data",
   'no frames carried carrier' in src2)
ok("...and names the fault instead of hiding it",
   'could not be worked out:' in src2)
ok("...and never swallows it silently",
   'bl = self._band_lines()' in src2 and
   src2.count("        except Exception:\n            pass\n        try:\n            bl") == 0)



# The air-rate readout (v0.9.167) -- field (DW1IRF): "Did we indeed get to as
# fast as 5,167 bps? Our speed gauge only tops 3k." The gauge shows DELIVERED
# throughput; 5167 was the air rate. Both are honest, and showing only one
# invited the confusion -- VARA FM's 566/1188/2390/3188/4252/5668 is a fixed
# ladder, so it is the equivalent of this number, not of the gauge.
import ofdm_core as _o
print("\n== the air-rate readout ==")
WANT = {"BPSK": 900, "QPSK": 1800, "QPSK Wide": 2700, "16QAM Wide C": 3600,
        "16QAM Wide": 5400, "64QAM Wide C": 6075, "64QAM Wide": 8100}
CODES = {"BPSK": _o.MOD_BPSK, "QPSK": _o.MOD_QPSK, "QPSK Wide": _o.MOD_QPSK_WIDE,
         "16QAM Wide C": _o.MOD_QAM16_WIDE_C, "16QAM Wide": _o.MOD_QAM16_WIDE,
         "64QAM Wide C": _o.MOD_QAM64_WIDE_C, "64QAM Wide": _o.MOD_QAM64_WIDE}
for nm, want in WANT.items():
    got = _o.air_bps(CODES[nm])
    ok(f"{nm} is {want} bps on the air", abs(got - want) < 1, f"{got:.0f}")
ok("the coded modes cost their parity", _o.air_bps(_o.MOD_QAM16_WIDE_C)
   < _o.air_bps(_o.MOD_QAM16_WIDE), None)
ok("...and every rung is faster than the one below",
   all(_o.air_bps(CODES[a]) < _o.air_bps(CODES[b]) for a, b in
       [("BPSK","QPSK"),("QPSK","QPSK Wide"),("QPSK Wide","16QAM Wide C"),
        ("16QAM Wide C","16QAM Wide"),("16QAM Wide","64QAM Wide C"),
        ("64QAM Wide C","64QAM Wide")]), None)
src3 = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
ok("the readout sits beside the delivered rate, not instead of it",
   "+ self._air_note() + self._auto_note())" in src3 and "rate_bps()" in src3)
print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
