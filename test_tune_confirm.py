# Confirming the level Auto-Tune kept (v0.9.170).
#
# Field (DW1IRF, 2026-11-27): "during the tuning process there are times we
# see a good result but at the end of the auto tune process, it will leave it
# with a result where some maybe yellow or even red status, then saves it at
# the end... for those stations that should have a good result but due to our
# existing tuning process gets a bad result then it would be bad for that
# station."
#
# The CHOICE was never wrong -- txtune_choose takes the best mean of several
# pings per level. The last word was: ONE confirming ping, a single sample of
# something that varies by several dB, and under Auto it went out as BPSK
# while the sweep measured QPSK Wide. So the figure left on screen was neither
# as reliable as the decision nor in the same units.
import sys, os, re
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1
                else os.path.dirname(os.path.abspath(__file__)))
import tuning

pas=[0]; fail=[]
def ok(w,c,d=''):
    if c: pas[0]+=1; print("  ok   ",w)
    else: fail.append(w); print("  FAIL ",w,'--',d)

src = open(os.path.join(sys.path[0], "sara_pingpong.py")).read()
m = re.search(r"\n    @staticmethod\n    def tune_confirm_lines.*?\n(?=    def |\Z)", src, re.S)
ns = {"tuning": tuning}
exec("class App:\n    TUNE_CONFIRM_DISAGREE_DB = 4.0\n" + m.group(0), ns)
App = ns["App"]
L = lambda **k: "\n".join(App.tune_confirm_lines(k))

print("== confirming the level that was kept ==")
# The ordinary case: confirmation agrees with the sweep.
out = L(target="DV1UK-10", pct=28, expect=13.0, got=[13.0, 12.0, 14.0])
ok("it reports the AVERAGE of the check pings", "13 dB" in out, out)
ok("...says how many it used", "3 check pings" in out, out)
ok("...and that it matches the sweep", "matches the 13 dB" in out, out)
ok("...with a verdict word, not just a number",
   tuning.carrier_verdict(13.0) in out, out)

# His case, exactly. A single confirming ping that happened to read 5 dB
# would have left a RED box as the last thing on screen, on a level that is
# genuinely fine. Averaging three is what stops that.
out = L(target="DV1UK-10", pct=28, expect=13.0, got=[13.0, 5.0, 14.0])
ok("one poor sample among good ones does not decide the verdict",
   "11 dB" in out and "matches" in out, out)
ok("...and that single sample alone WOULD have looked bad",
   tuning.carrier_colors(5.0) == tuning.RED
   and tuning.carrier_colors(11.0) != tuning.RED,
   f"{tuning.carrier_colors(5.0)} vs {tuning.carrier_colors(11.0)}")

# Genuinely worse than the sweep: say so, and say the level is still the best
# of those tried -- the operator must not think the tuning failed.
out = L(target="DV1UK-10", pct=28, expect=14.0, got=[6.0, 5.0, 7.0])
ok("a real disagreement is reported", "against 14 dB" in out, out)
ok("...without implying the wrong level was kept",
   "still the best of those tried" in out, out)
ok("...and suggests what it means", "busy" in out or "worse since the sweep" in out, out)

# Better than the sweep -- also worth saying, and not alarming.
out = L(target="DV1UK-10", pct=28, expect=6.0, got=[14.0, 15.0])
ok("an improvement is reported as such", "better than the 6 dB" in out, out)

# No replies at all: the level stands, and the operator is told it is
# unverified rather than being shown nothing.
out = L(target="DV1UK-10", pct=28, expect=13.0, got=[])
ok("no replies says the level was kept", "level was kept" in out, out)
ok("...and that it is unverified", "verified" in out, out)
ok("...naming what to do", "while DV1UK-10 is idle" in out, out)

# Plumbing: the confirmation must use the sweep's own mode, several pings.
ok("the confirmation pings in the mode the sweep used",
   'self._send_ping(modulation=c.get("mod"), want_carrier=True)' in src)
ok("...more than once", "TUNE_CONFIRM_PINGS = 3" in src)
ok("...and does not hang when a pong goes missing", "_tune_confirm_nudge" in src)
ok("...reading state from __dict__, never getattr on a Tk subclass",
   'self.__dict__.get("_tune_confirm")' in src)

print(f"\n{pas[0]} passed, {len(fail)} failed")
sys.exit(1 if fail else 0)
