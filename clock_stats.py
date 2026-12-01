"""Per-station sound-card clock offset, averaged over a session (v0.9.163).

Field (DW1IRF, 2026-11-25): a 10 kB message to 4I1JKA took 1:41 on a clear
channel -- 971 bps delivered where 16QAM Wide C carries 3600 bps on the air.
Of those 101 seconds only 32 were spent sending data; 30 went in keying
silence across 40 separate transmissions, because MAX_BATCH_BYTES is 250.

That cap is not arbitrary and it is not buffer capacity. It is DURATION, and
the reason is written at length above MAX_BATCH_BYTES in bpq_bridge.py: a
1780-byte burst failed CRC again and again with drift swinging -110 to +170
degrees at excellent quality, because the two stations' sound cards run at
genuinely different rates. 500 bytes was tried and also failed, at
drift_deg=-89.975 -- right on the quadrant boundary. 250 bytes survives
150 ppm in every trial, so 250 bytes is what ships.

So bigger bursts are worth roughly a fifth of the session, and clock drift is
the single thing standing in the way.

The receiver already measures the offset from the preamble's four
repetitions, on every candidate (OFDMReceiver.preamble_ppm), and already
resamples to undo it -- but only above CLOCK_FIX_MIN_PPM = 500, because one
frame's estimate is good to about +-100 ppm and two field incidents (DW3TDJ
0.9.53, DV1UK 0.9.58) showed what a wrong correction does: the station goes
deaf to everyone until it is restarted. That floor is the right call for a
single frame.

It is the wrong call for fifty frames from the same station. A sound card's
offset is a constant, not a fluctuation: average n independent estimates and
the error falls as 1/sqrt(n), so fifty frames put a 160 ppm offset well
inside +-20 ppm. This module keeps that average per station.

It CORRECTS NOTHING. It is the measurement that says whether correcting
below the floor -- and then lengthening transmissions -- is safe with a
given station, and it reports the spread so the answer is evidence rather
than hope. The field data decides; nothing here changes what goes on the air.
"""
from __future__ import annotations

import math
import time

# v0.9.167: judge the MEAN, not the scatter.
#
# 0.9.163 required the per-frame spread to be under 40 ppm before calling a
# figure settled, and in the field nothing ever was: DW1IRF's three gateways
# came back at spreads of 73, 91 and 94 ppm over 43 to 294 frames, all
# reported as "disagree too much to trust". But the module's whole premise,
# written in ofdm_core above CLOCK_FIX_MIN_PPM, is that ONE frame is good to
# about +-100 ppm. A spread near 100 ppm is therefore the expected, healthy
# reading -- demanding 40 was demanding that the measurement be something it
# has never been, so the test could never pass and the module could never
# answer the question it exists to answer.
#
# What a correction would act on is the MEAN, and how well the mean is known
# is the standard error. At 294 frames DW1IRF's -19 ppm was known to +-5 ppm,
# which is far better than the 500 ppm floor needs. That is the test.
#
# The spread is still watched, but for what it can actually show: scatter far
# beyond the measurement's own noise means something is wrong with the
# reception, not with the clock.
TRUSTWORTHY_STDERR_PPM = 25.0
IMPLAUSIBLE_SPREAD_PPM = 250.0
# Enough frames for the mean to be tighter than the live correction's floor.
# At +-100 ppm per frame, 25 frames gives a standard error near 20 ppm.
MIN_SAMPLES = 25
# Beyond this a station's figures are stale -- a different radio, a different
# interface, or simply another day.
SESSION_GAP_S = 1800.0


class PeerClock:
    """The running figures for one station."""

    __slots__ = ("call", "n", "_sum", "_sumsq", "first_s", "last_s", "lo", "hi")

    def __init__(self, call: str):
        self.call = call
        self.n = 0
        self._sum = 0.0
        self._sumsq = 0.0
        self.first_s = 0.0
        self.last_s = 0.0
        self.lo = None
        self.hi = None

    def add(self, ppm: float, now: float) -> None:
        if self.n and now - self.last_s > SESSION_GAP_S:
            self.reset()
        self.n += 1
        self._sum += ppm
        self._sumsq += ppm * ppm
        if not self.first_s:
            self.first_s = now
        self.last_s = now
        self.lo = ppm if self.lo is None else min(self.lo, ppm)
        self.hi = ppm if self.hi is None else max(self.hi, ppm)

    def reset(self) -> None:
        self.n = 0
        self._sum = self._sumsq = 0.0
        self.first_s = self.last_s = 0.0
        self.lo = self.hi = None

    @property
    def mean(self) -> float:
        return self._sum / self.n if self.n else 0.0

    @property
    def spread(self) -> float:
        """Standard deviation of the per-frame estimates, in ppm."""
        if self.n < 2:
            return 0.0
        var = (self._sumsq - self._sum * self._sum / self.n) / (self.n - 1)
        return math.sqrt(max(0.0, var))

    @property
    def stderr(self) -> float:
        """How well the MEAN is known -- the figure a correction would use."""
        return self.spread / math.sqrt(self.n) if self.n else 0.0

    @property
    def settled(self) -> bool:
        """Is the MEAN known well enough to act on?

        Not "do the frames agree" -- they never will, by about +-100 ppm
        each. See TRUSTWORTHY_STDERR_PPM.
        """
        return (self.n >= MIN_SAMPLES
                and self.stderr <= TRUSTWORTHY_STDERR_PPM
                and self.spread <= IMPLAUSIBLE_SPREAD_PPM)

    def verdict(self) -> str:
        """One line for the station report, in plain words."""
        if not self.n:
            return "no frames measured"
        m, sp, se = self.mean, self.spread, self.stderr
        rng = (f", range {self.lo:+.0f} to {self.hi:+.0f}"
               if self.lo is not None and self.hi is not None else "")
        head = (f"{m:+.0f} ppm (spread {sp:.0f}, mean known to +-{se:.0f}, "
                f"{self.n} frame{'s' if self.n != 1 else ''}{rng})")
        if self.n < MIN_SAMPLES:
            return f"{head} -- too few frames yet; {MIN_SAMPLES} needed"
        if sp > IMPLAUSIBLE_SPREAD_PPM:
            return (f"{head} -- the figures scatter far beyond what the "
                    f"measurement itself explains; something is wrong with "
                    f"reception here, not with the clock")
        if se > TRUSTWORTHY_STDERR_PPM:
            return (f"{head} -- the mean is not yet known closely enough "
                    f"({se:.0f} ppm, want under {TRUSTWORTHY_STDERR_PPM:.0f}); "
                    f"more frames will tighten it")
        # Settled. Say what it means for transmission length, which is the
        # whole point of measuring it.
        if abs(m) < 20:
            tail = ("these cards agree closely; long transmissions are not "
                    "drift-limited with this station")
        elif abs(m) < 60:
            tail = ("a small offset; longer transmissions would stand a good "
                    "chance once it is corrected")
        else:
            tail = (f"this is what limits transmission length with this "
                    f"station -- at {abs(m):.0f} ppm a burst accumulates about "
                    f"{abs(m) * 1e-6 * 48000:.0f} samples of slip per second")
        return f"{head} -- {tail}"


class ClockStats:
    """Every station heard this session, by base callsign."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.peers: dict[str, PeerClock] = {}

    def note(self, call: str | None, ppm) -> None:
        """One decoded frame from `call` whose preamble measured `ppm`.

        Anything unusable is dropped quietly: diagnostics must never cost a
        frame, and a missing estimate is not an error.
        """
        if not call or ppm is None:
            return
        try:
            v = float(ppm)
        except (TypeError, ValueError):
            return
        if not math.isfinite(v):
            return
        # Beyond the live correction's own ceiling this is noise, not a card.
        if abs(v) > 20000.0:
            return
        call = str(call).strip().upper()
        if not call:
            return
        self.peers.setdefault(call, PeerClock(call)).add(v, self._clock())

    def get(self, call: str | None) -> PeerClock | None:
        if not call:
            return None
        return self.peers.get(str(call).strip().upper())

    def report_lines(self) -> list[str]:
        """For the station report, busiest station first."""
        if not self.peers:
            return []
        out = []
        for p in sorted(self.peers.values(), key=lambda x: -x.n):
            out.append(f"  {p.call:<12s} {p.verdict()}")
        return out
