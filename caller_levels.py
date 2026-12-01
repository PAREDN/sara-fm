"""A gateway's RX gain, judged against everyone who actually calls it.

Field (DW1IRF, 2026-11-27), asking how a gateway should be tuned: "do we
again auto tune to just one other Gateway and then it auto tunes per the
stations that connects as it remembers?"

It does not, and it cannot. A gateway has ONE set of levels for all callers,
because the gain has to be set before you know who is calling. Today that one
set comes from a single Auto-Tune against a single partner on a single day,
and then never changes.

For TX level that is sound: TX level is where this station's audio starts to
clip its own modulator, which does not depend on who is listening. RX gain is
not like that at all. It depends on how loud the CALLERS arrive, and callers
arrive at wildly different strengths -- so one ping from one partner is poor
evidence for a figure that governs everyone.

The consequences are not symmetric either, and for an emergency network the
asymmetry runs the wrong way. Too much gain clips the strongest callers; too
little loses the weakest. The stations that need a gateway most are the weak
ones: portable, low power, a wire in a tree, somebody's roof after a storm.

So this watches the level of every station the gateway hears, before its own
gain is applied, and works out the gain that lifts the quietest as far as the
loudest allows. It RECOMMENDS and never applies: a gateway runs unattended,
and a gain that changes itself at three in the morning during an activation
is not something to write lightly.
"""
from __future__ import annotations

import time

import tuning

# The loudest regular caller should land no higher than the top of the
# target window; above that there is no headroom left for a louder one.
CEILING_DBFS = tuning.TARGET_LEVEL_DBFS + tuning.TARGET_WINDOW_DB

# Enough evidence before saying anything: several stations, not one loud
# neighbour, and enough frames that a burst of noise cannot carry it.
MIN_CALLERS = 2
MIN_FRAMES = 30
MIN_FRAMES_PER_CALLER = 5

# Do not fuss over a decibel or two; the operator has better things to do.
WORTH_CHANGING_DB = 3.0

# Older than this and a caller says nothing about today's antenna or today's
# gain setting.
STALE_S = 30 * 24 * 3600.0

# v0.9.173, field (4I1JKA, 2026-11-29). This module recommended +31 dB at a
# station whose idle noise floor already sat at -4 dBFS. Taking that advice
# would have put the floor at 0 dBFS -- hard clipping on nothing but hiss,
# with no headroom left for a signal at all.
#
# The blind spot: callers are measured from frames, and a frame only exists
# if it decoded. The silence BETWEEN frames is never in that sample, so a
# receiver can be drowning in its own noise and the caller figures look
# perfectly healthy. 4I1JKA's raw input floor measured -31 dBFS in two runs a
# day apart, while its callers arrived at -39 and -41 dBFS raw -- both of them
# BELOW the station's own idle noise. That is also why it threw away 2578
# candidates for low preamble S/N, more than every other station combined.
#
# Gain cannot fix that, because gain lifts the noise with the signal. So the
# floor now caps the recommendation, and when the floor is above the callers
# the report says that plainly instead of advising a number.
NOISE_FLOOR_CEILING_DBFS = -20.0


class Caller:
    """What one station sounds like at this gateway, before its RX gain."""

    __slots__ = ("call", "n", "_sum", "lo", "hi", "last_s")

    def __init__(self, call: str):
        self.call = call
        self.n = 0
        self._sum = 0.0
        self.lo = None
        self.hi = None
        self.last_s = 0.0

    def add(self, raw_dbfs: float, now: float) -> None:
        self.n += 1
        self._sum += raw_dbfs
        self.lo = raw_dbfs if self.lo is None else min(self.lo, raw_dbfs)
        self.hi = raw_dbfs if self.hi is None else max(self.hi, raw_dbfs)
        self.last_s = now

    @property
    def mean(self) -> float:
        return self._sum / self.n if self.n else 0.0


class CallerLevels:
    """Every station heard, and what RX gain would suit all of them."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self.callers: dict[str, Caller] = {}

    def note(self, call: str | None, level_dbfs, rx_gain_db) -> None:
        """One frame from `call`, received at `level_dbfs` with `rx_gain_db`
        applied. What is stored is the level BEFORE the gain -- that is the
        part belonging to the caller and the path, and it is what stays true
        when the gain changes.
        """
        if not call or level_dbfs is None or rx_gain_db is None:
            return
        try:
            raw = float(level_dbfs) - float(rx_gain_db)
        except (TypeError, ValueError):
            return
        if not (-120.0 < raw < 30.0):
            return
        call = str(call).strip().upper()
        if not call:
            return
        self.callers.setdefault(call, Caller(call)).add(raw, self._clock())

    def _fresh(self):
        now = self._clock()
        return [c for c in self.callers.values()
                if c.n >= MIN_FRAMES_PER_CALLER and now - c.last_s <= STALE_S]

    def advice(self, current_gain_db, noise_floor_dbfs=None):
        """(recommended gain or None, lines for the report).

        `noise_floor_dbfs` is the idle floor AFTER `current_gain_db`, as the
        station measures it. When it is known it caps the recommendation:
        see NOISE_FLOOR_CEILING_DBFS.
        """
        fresh = self._fresh()
        total = sum(c.n for c in fresh)
        if len(fresh) < MIN_CALLERS or total < MIN_FRAMES:
            heard = len(self.callers)
            return None, [
                f"  not enough yet: {heard} station{'s' if heard != 1 else ''} heard, "
                f"{sum(c.n for c in self.callers.values())} frames. Needs "
                f"{MIN_CALLERS} stations and {MIN_FRAMES} frames before the gain "
                f"can be judged against real callers."]

        loud = max(fresh, key=lambda c: c.mean)
        quiet = min(fresh, key=lambda c: c.mean)
        peak = max(fresh, key=lambda c: (c.hi if c.hi is not None else -999))

        ideal = CEILING_DBFS - loud.mean

        # The floor is measured after the current gain; undo it to get the
        # part that belongs to the receiver itself, as with the callers.
        raw_floor = None
        try:
            if noise_floor_dbfs is not None and current_gain_db is not None:
                raw_floor = float(noise_floor_dbfs) - float(current_gain_db)
        except (TypeError, ValueError):
            raw_floor = None

        floor_capped = False
        if raw_floor is not None:
            allowed = NOISE_FLOOR_CEILING_DBFS - raw_floor
            if allowed < ideal:
                ideal = allowed
                floor_capped = True

        rec = max(tuning.RX_GAIN_MIN_DB, min(tuning.RX_GAIN_MAX_DB, round(ideal)))

        lines = [f"  {len(fresh)} stations heard, {total} frames. Levels before your RX gain:"]
        for c in sorted(fresh, key=lambda c: -c.mean):
            lines.append(f"    {c.call:<12s} {c.mean:6.0f} dBFS typical "
                         f"({c.lo:.0f} to {c.hi:.0f}, {c.n} frames)")

        try:
            cur = float(current_gain_db)
        except (TypeError, ValueError):
            return rec, lines

        at_loud = loud.mean + cur
        at_quiet = quiet.mean + cur

        # Said before any gain advice: when the receiver's own silence is
        # louder than the stations calling it, no gain figure is the answer.
        if raw_floor is not None and raw_floor > quiet.mean:
            lines.append(f"  Your input's idle noise floor is {raw_floor:.0f} dBFS before "
                         f"gain -- LOUDER than {quiet.call} arriving at {quiet.mean:.0f}. "
                         f"The receiver is listening to its own noise.")
            lines.append("    Gain cannot fix this: it lifts the noise with the signal. "
                         "This is the radio's audio output level, the squelch, or the "
                         "interface input -- turn the radio's volume down and make sure "
                         "squelch is closed between transmissions, then ping again.")
            lines.append(f"    No RX gain is recommended while this is true: with the floor "
                         f"above the callers, every setting is a choice between clipping "
                         f"the noise and burying the signal in it. Fix the input, then "
                         f"this section will have something useful to say.")
            return None, lines
        lines.append(f"  Your RX gain {cur:+.0f} dB puts {loud.call} at {at_loud:.0f} dBFS "
                     f"and {quiet.call} at {at_quiet:.0f} dBFS.")
        if peak.hi is not None and peak.hi + cur > -1.0:
            lines.append(f"    {peak.call} has peaked at {peak.hi + cur:.0f} dBFS -- that is "
                         f"clipping, and a clipped frame is lost however strong it was.")

        if floor_capped:
            lines.append(f"  A higher gain would push that noise floor to "
                         f"{raw_floor + rec:.0f} dBFS, so the gain is held down by the "
                         f"noise, not chosen for the callers.")

        if abs(rec - cur) < WORTH_CHANGING_DB:
            lines.append("  -> this suits the stations that actually call here. Nothing to change.")
            return None, lines

        if rec < cur:
            lines.append(f"  -> {rec:+.0f} dB would be better: it keeps {loud.call}, your "
                         f"loudest caller, off the ceiling. {quiet.call} drops to "
                         f"{quiet.mean + rec:.0f} dBFS, which is the price of not clipping "
                         f"the loud one.")
        else:
            lines.append(f"  -> {rec:+.0f} dB would be better: it lifts {quiet.call}, your "
                         f"quietest caller, from {at_quiet:.0f} to {quiet.mean + rec:.0f} dBFS "
                         f"while still keeping {loud.call} at {loud.mean + rec:.0f}.")
        lines.append("  Nothing has been changed. A gateway runs unattended, so the gain is "
                     "yours to set.")
        return rec, lines
