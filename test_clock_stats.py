# Per-station sound-card clock offset (v0.9.163) -- see clock_stats.py.
#
# The point of the module is that one frame's estimate is worthless (+-100
# ppm) and the average of many is not. These tests hold it to that: the
# per-frame scatter stays wide while the mean lands on the real offset, and
# nothing is called "settled" until there is enough agreeing evidence to act
# on -- because acting on a wrong figure is what made DW3TDJ and DV1UK go
# deaf in the field.
import sys, os, random
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
import clock_stats

pas=[0]; fail=[]
def ok(w,c,d=''):
    if c: pas[0]+=1; print("  ok   ",w)
    else: fail.append(w); print("  FAIL ",w,'--',d)

print("== per-station clock offset ==")
t=[0.0]
cs = clock_stats.ClockStats(clock=lambda: t[0])

# Nothing measured yet.
ok("no stations, no report", cs.report_lines()==[])
ok("an unknown station has no record", cs.get("4I1JKA") is None)

# Junk must never become a record: a diagnostic may not cost a frame.
for bad in [(None,160),("4I1JKA",None),("",160),("4I1JKA","abc"),
            ("4I1JKA",float("nan")),("4I1JKA",float("inf")),("4I1JKA",99999)]:
    cs.note(*bad)
ok("nothing unusable is filed", cs.report_lines()==[], str(cs.peers))

# DW1IRF's own pair: the log showed clock_ppm_est=160 on a rejected frame,
# and one frame is only good to about +-100 ppm. Simulate that scatter
# around a true 160 ppm and check the MEAN is what settles, not the frames.
random.seed(1)
TRUE=160.0
for i in range(60):
    t[0]=i*1.5
    cs.note("4I1JKA", TRUE + random.gauss(0, 30))
p=cs.get("4I1JKA")
ok("the frames themselves scatter widely", p.spread > 15, f"{p.spread:.0f}")
ok("...but the mean lands on the real offset", abs(p.mean-TRUE) < 12, f"{p.mean:.0f}")
ok("...known far better than one frame's +-100 ppm", p.stderr < 20, f"{p.stderr:.0f}")
ok("...and it is reported as settled", p.settled)
ok("...the verdict names what it limits", 'limits transmission length' in p.verdict(), p.verdict())
ok("...and states the slip per second", 'samples of slip' in p.verdict(), p.verdict())

# Too few frames must NOT be called settled: this is the figure a correction
# would act on, and the field incidents (DW3TDJ, DV1UK) were wrong corrections.
cs2 = clock_stats.ClockStats(clock=lambda: t[0])
for i in range(clock_stats.MIN_SAMPLES-1):
    cs2.note("DV1UK", 160.0)
q=cs2.get("DV1UK")
ok("a handful of frames is never settled, however tidy", not q.settled, f"n={q.n}")
ok("...and says so plainly", 'too few frames' in q.verdict(), q.verdict())
cs2.note("DV1UK", 160.0)
ok("...and settles on the next one", cs2.get("DV1UK").settled)

# Wild disagreement means the MEASUREMENT is noisy, not the clock: a sound
# card's rate does not wander. Must refuse to be trusted.
cs3 = clock_stats.ClockStats(clock=lambda: t[0])
random.seed(2)
for i in range(60): cs3.note("DX1FLR", random.gauss(0, 400))
r=cs3.get("DX1FLR")
ok("scattered figures are not trusted", not r.settled, f"spread {r.spread:.0f}")
ok("...and are blamed on reception, not the clock",
   'wrong with reception' in r.verdict() and 'not with the clock' in r.verdict(),
   r.verdict())

# Two cards that agree: say long transmissions are not drift-limited, because
# that is the actionable conclusion.
cs4 = clock_stats.ClockStats(clock=lambda: t[0])
for i in range(40): cs4.note("DU3FS", 3.0)
ok("agreeing cards are reported as not drift-limited",
   'not drift-limited' in cs4.get("DU3FS").verdict(), cs4.get("DU3FS").verdict())

# A later day is a different measurement -- a different radio or interface.
cs5 = clock_stats.ClockStats(clock=lambda: t[0])
t[0]=0.0
for i in range(40): cs5.note("DX1PAR", 500.0)
t[0]=clock_stats.SESSION_GAP_S + 10
cs5.note("DX1PAR", -20.0)
ok("a stale session is not averaged into a new one",
   cs5.get("DX1PAR").n == 1 and abs(cs5.get("DX1PAR").mean + 20) < 1,
   f"n={cs5.get('DX1PAR').n} mean={cs5.get('DX1PAR').mean:.0f}")

# The report is ordered by how much evidence each station has.
cs6 = clock_stats.ClockStats(clock=lambda: t[0])
for i in range(5): cs6.note("AAA", 10)
for i in range(30): cs6.note("BBB", 10)
ok("the best-measured station is reported first",
   cs6.report_lines()[0].strip().startswith("BBB"), str(cs6.report_lines()))
ok("every station appears", len(cs6.report_lines())==2)

# Case and whitespace must not split one station into two records.
cs7 = clock_stats.ClockStats(clock=lambda: t[0])
cs7.note(" 4i1jka ", 100); cs7.note("4I1JKA", 100)
ok("one station, however its call is written", cs7.get("4I1JKA").n == 2, str(cs7.peers))

# v0.9.167: the field case that 0.9.163 got wrong. DW1IRF's three gateways
# came back at spreads of 73-94 ppm over 43-294 frames and were ALL dismissed
# as "disagree too much to trust" -- but one frame is only good to about
# +-100 ppm by design, so a spread near 100 is the healthy reading and the
# old rule could never pass. What a correction acts on is the mean.
for call, mean, spread, n in [("4I1JKA", -19, 91, 294), ("DV1UK", -27, 94, 195),
                              ("DX1FLR", 63, 73, 43)]:
    q = clock_stats.PeerClock(call); q.n = n; q._sum = mean * n
    q._sumsq = spread * spread * (n - 1) + q._sum * q._sum / n
    q.lo, q.hi = mean - 200, mean + 200
    ok(f"{call}: a ~{spread} ppm spread over {n} frames IS settled",
       q.settled, q.verdict())
    ok(f"{call}: ...because the mean is known to +-{q.stderr:.0f} ppm",
       q.stderr <= clock_stats.TRUSTWORTHY_STDERR_PPM, f"{q.stderr:.0f}")
# But 25 frames of pure noise must still not settle.
q = clock_stats.PeerClock("NOISE"); q.n = 30; q._sum = 0
q._sumsq = 600.0 * 600.0 * 29
ok("a 600 ppm scatter is still refused", not q.settled, q.verdict())

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
