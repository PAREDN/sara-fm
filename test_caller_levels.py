# A gateway's RX gain, judged against everyone who calls it (v0.9.171).
#
# Field (DW1IRF, 2026-11-27): "do we again auto tune to just one other
# Gateway and then it auto tunes per the stations that connects as it
# remembers?" It does not and cannot -- a gateway has ONE gain for all
# callers, set today from a single ping against a single partner, for ever.
#
# TX level is fine that way: it is where this station clips its own
# modulator, which does not depend on who listens. RX gain is not: it depends
# on how loud the CALLERS arrive. And the asymmetry runs the wrong way for an
# emergency network -- too much gain clips the strong, too little loses the
# weak, and the weak ones are the portable stations that need a gateway most.
import sys, os
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1
                else os.path.dirname(os.path.abspath(__file__)))
import caller_levels as cl, tuning

pas=[0]; fail=[]
def ok(w,c,d=''):
    if c: pas[0]+=1; print("  ok   ",w)
    else: fail.append(w); print("  FAIL ",w,'--',d)

T=[1000.0]
def mk(stations, gain=24):
    c = cl.CallerLevels(clock=lambda: T[0])
    for call, raw, n in stations:
        for i in range(n):
            c.note(call, raw + gain, gain)      # level AFTER gain is what a frame carries
    return c

print("== the gain that suits the callers ==")
# Nothing yet: say so, recommend nothing.
rec, lines = cl.CallerLevels(clock=lambda: T[0]).advice(24)
ok("with no callers it recommends nothing", rec is None)
ok("...and says what it still needs", 'Needs 2 stations' in "\n".join(lines), lines)

# One loud neighbour must not set the gain for the whole network.
rec, lines = mk([("DV1UK", -40, 60)]).advice(24)
ok("one station alone is not enough", rec is None, str(rec))

# His own shape: a loud local gateway and a weak portable.
rec, lines = mk([("DV1UK", -18, 40), ("4I1JKA", -34, 40), ("DU3FS", -52, 40)], gain=24).advice(24)
out = "\n".join(lines)
ok("every caller is listed", all(s in out for s in ("DV1UK", "4I1JKA", "DU3FS")), out)
ok("...loudest first", out.index("DV1UK") < out.index("DU3FS"), out)
ok("...and it recommends dropping the gain off the ceiling", rec is not None and rec < 24, str(rec))
ok("...to put the loudest at the top of the window, not above it",
   rec is not None and abs((-18 + rec) - cl.CEILING_DBFS) <= 1, f"{-18+rec}")
ok("...naming what the quiet station pays for it", 'the price of not clipping' in out, out)
ok("...and changes nothing by itself", 'yours to set' in out, out)

# Clipping must be called out in plain terms.
c = mk([("DV1UK", -18, 40), ("DU3FS", -52, 40)], gain=24)
c.callers["DV1UK"].hi = -2 + 24      # a frame that peaked near full scale
rec, lines = c.advice(24)
ok("a caller that peaked into clipping is named",
   'that is clipping' in "\n".join(lines), lines)
ok("...and said to be lost, not merely loud",
   'lost however strong' in "\n".join(lines), lines)

# A gateway whose gain already suits everyone must be left alone.
rec, lines = mk([("A", -24, 40), ("B", -28, 40)], gain=16).advice(16)
ok("a gain that already fits recommends no change", rec is None, str(rec))
ok("...and says so", 'Nothing to change' in "\n".join(lines), lines)

# Too QUIET: lift the weak callers as far as the loud one allows.
rec, lines = mk([("A", -60, 40), ("B", -70, 40)], gain=5).advice(5)
out = "\n".join(lines)
ok("a gateway set too quiet is told to come up", rec is not None and rec > 5, str(rec))
ok("...in terms of the weakest caller", 'quietest caller' in out, out)
ok("...and the gain stays inside what the control can do",
   rec is None or tuning.RX_GAIN_MIN_DB <= rec <= tuning.RX_GAIN_MAX_DB, str(rec))

# What is stored is the level BEFORE gain, so changing the gain does not
# rewrite history -- the same station at the same distance reads the same.
a = mk([("A", -40, 10)], gain=10).callers["A"].mean
b = mk([("A", -40, 10)], gain=30).callers["A"].mean
ok("a caller's level is recorded independently of our own gain", abs(a - b) < 0.01, f"{a} {b}")

# Rubbish must never become a caller.
c = cl.CallerLevels(clock=lambda: T[0])
for bad in [(None,-12,24), ("A",None,24), ("A",-12,None), ("", -12, 24), ("A","x",24), ("A",-400,24)]:
    c.note(*bad)
ok("nothing unusable is filed", not c.callers, str(c.callers))

# A station last heard a month ago says nothing about today.
c = mk([("OLD", -30, 40), ("NEW", -30, 40)])
c.callers["OLD"].last_s = T[0] - cl.STALE_S - 1
rec, lines = c.advice(24)
ok("a stale caller is left out of the judgement", "OLD" not in "\n".join(lines), lines)

# ---- v0.9.173: the noise floor caps the advice -------------------------
# 4I1JKA, 2026-11-29: floor -4 dBFS at +27 dB gain (raw -31), while its two
# callers arrived at -39 and -41 dBFS raw. v0.9.171 recommended +31 dB, which
# would have put that floor at 0 dBFS -- clipping on hiss alone.
jka = mk([("DV1UK", -39, 27)] * 2 + [("DW1IRF", -41, 27)] * 2, gain=27)
rec, lines = jka.advice(27, -4)
out = "\n".join(lines)
ok("a floor louder than the callers blocks any gain advice", rec is None, str(rec))
ok("...and says the receiver is hearing its own noise", "own noise" in out, out)
ok("...and gives the raw floor, not the post-gain one", "-31 dBFS before gain" in out, out)
ok("...and names what to actually change", "squelch" in out and "volume" in out, out)
ok("...and never suggests raising the gain", "+31" not in out, out)

# A healthy floor must not change the old behaviour at all.
uk = mk([("4I1JKA", -30, 19)] * 3 + [("DW1IRF", -36, 19)] * 3 + [("DU3GT", -47, 19)], gain=19)
rec_f, _ = uk.advice(19, -60)
rec_n, _ = uk.advice(19)
ok("a quiet floor leaves the recommendation untouched", rec_f == rec_n and rec_f is not None,
   f"{rec_f} vs {rec_n}")

# A floor below the callers but still high caps the rise instead of blocking.
cap = mk([("A", -30, 10)] * 3 + [("B", -34, 10)] * 3, gain=10)
rec_c, lines_c = cap.advice(10, -25)      # raw floor -35, just under B
rec_u, _ = cap.advice(10)
ok("a high-but-usable floor caps the rise rather than blocking it",
   rec_c is not None and rec_u is not None and rec_c < rec_u, f"{rec_c} vs {rec_u}")
ok("...and says the noise is what held it down",
   "held down by the noise" in "\n".join(lines_c), lines_c)

# A missing or unusable floor must behave exactly as before.
for bad in (None, "x", float("nan")):
    try:
        r, _ = uk.advice(19, bad)
    except Exception as ex:
        r = f"raised {ex!r}"
    ok(f"an unusable floor ({bad!r}) is ignored, not fatal", r == rec_n, str(r))

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
