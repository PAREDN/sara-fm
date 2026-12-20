"""v0.9.246: VARA Tune goes below -20 when the quietest step wins, says when the
far station's level doesn't follow the drive, and forgets runs over an hour old.
From DW3IRF, 19 Dec 2026."""
import sys
import time
import vara_ping as vp

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  ok    {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}  {extra}")


class Link:
    """VerityRF's host port, played by a model of the far station:
    snr(drive) and vu(drive) say how it hears each drive level."""
    def __init__(self, snr, vu):
        self.snr, self.vu = snr, vu
        self.drive = -5
        self.q = []
        self.drives = []

    def start(self, cancel):
        return None

    def send(self, t):
        u = t.upper()
        if u.startswith("DRIVELEVEL"):
            self.drive = int(t.split()[1])
            self.q.append("OK")
        elif u.startswith("PING"):
            self.drives.append(self.drive)
            self.q += ["OK", f"PINGACK X {self.snr(self.drive):.1f} {self.vu(self.drive)} 20.0 -10"]
        elif u.startswith("MYCALL"):
            self.q.append("OK")

    def get(self, timeout):
        return self.q.pop(0) if self.q else ""

    def close(self):
        pass


def tune(link, prior=None):
    t = vp.VaraTune(0, "DW3IRF-10", "K6IRF-10", link=link, gap_s=0, prior=prior)
    return t, t.run()


print("== going lower ==")
# DW3IRF after the reseat: overdriven above -15, flat from -15 down, a little better at -25
snr = {0: 2.6, -5: 9.7, -10: 20.8, -15: 25.5, -20: 25.5, -25: 26.5, -30: 24.0}
lk = Link(lambda d: snr[d], lambda d: -32 + (d + 20))
t, r = tune(lk)
check("the quietest step winning sends the Tune lower", lk.drives == [-20, -15, -10, -5, 0, -25, -30], str(lk.drives))
check("...and it picks the better quieter level", r["ok"] and r["best"] == -25, str(r.get("best")))
check("...said in the summary", any(x.startswith("drive -25 dB") for x in r["summary"]))

lk = Link(lambda d: {0: 10.8, -5: 21.9, -10: 20.8, -15: 7.7, -20: 7.0}[d], lambda d: -20 + d)
t, r = tune(lk)
check("a best in the middle doesn't go lower", lk.drives == [-20, -15, -10, -5, 0] and r["best"] == -5,
      str((lk.drives, r.get("best"))))

snr2 = {0: 2.0, -5: 8.0, -10: 18.0, -15: 22.0, -20: 25.0, -25: 23.0, -30: 30.0}
lk = Link(lambda d: snr2[d], lambda d: -32 + (d + 20))
t, r = tune(lk)
check("going lower stops once quieter is no longer better", lk.drives == [-20, -15, -10, -5, 0, -25]
      and r["best"] == -20, str((lk.drives, r.get("best"))))

print("== the far station's level doesn't follow the drive ==")
# DW3IRF before the reseat: K6IRF-10's VU sat at -16 whatever was sent
lk = Link(lambda d: {0: 10.5, -5: 14.6, -10: 19.6, -15: 10.6, -20: 11.1}[d], lambda d: -16)
t, r = tune(lk)
check("a flat VU over 20 dB of drive is called out", "isn't following the drive level" in (r.get("hint") or ""),
      str(r.get("hint")))
check("...pointing at the plug and the cable first", "reseat the interface's USB plug" in r["hint"])
lk = Link(lambda d: snr[d], lambda d: -32 + (d + 20))
t, r = tune(lk)
check("a VU that follows the drive says nothing", not r.get("hint"), str(r.get("hint")))
ds = vp.DriveStats()
for d in (-10, -5):
    ds.add(d, {"ok": True, "method": "ping", "their_snr": 10, "their_vu": -16})
check("too few levels to tell: nothing said", vp.flat_vu_hint(ds) == "")

print("== earlier runs ==")
prior = vp.DriveStats()
prior.add(-15, {"ok": True, "method": "ping", "their_snr": 7.7, "their_vu": -25})
lk = Link(lambda d: snr[d], lambda d: -32 + (d + 20))
t, r = tune(lk, prior=prior)
check("a run from minutes ago still adds up", "average of 2 pings" in t.stats.line(-15), t.stats.line(-15))
old = vp.DriveStats()
old.by_drive[-15] = [(7.7, -25, 10.0, time.time() - 3 * 3600)]
lk = Link(lambda d: snr[d], lambda d: -32 + (d + 20))
t, r = tune(lk, prior=old)
check("a run from three hours ago is left out", "average of 1 ping" in t.stats.line(-15), t.stats.line(-15))
legacy = vp.DriveStats()
legacy.by_drive[-15] = [(7.7, -25, 10.0)]
lk = Link(lambda d: snr[d], lambda d: -32 + (d + 20))
t, r = tune(lk, prior=legacy)
check("results kept by an older version (no time) are left out too", "average of 1 ping" in t.stats.line(-15))

src = open("sara_pingpong.py").read()
check("SARA FM logs the hint after the Tune's summary", 'if r.get("hint"):' in src)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
