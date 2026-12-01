"""Who is actually holding the channel: the station we are talking to, or
somebody else.

Field (DW1IRF + DV1UK, through late November 2026). Carrier sense is doing
its job -- it holds a transmission until the channel is clear -- but the
report only ever said how long it waited, never WHO for. Those two cases
could not be more different:

  - waiting for the station we are working is ordinary half-duplex. Nothing
    is wrong and nothing can be done about it.
  - waiting for a THIRD station is somebody else occupying the frequency,
    and it is costing the session real time that no modem change can win
    back.

Telling them apart took cross-referencing two stations' logs by timestamp,
by hand, several times over several days. The answer was worth it every
time, and the last one was stark: 52 hold-offs at DW1IRF totalling 228
seconds, and ZERO of them within eight seconds of any DV1UK transmission --
nearly four minutes of a twelve-minute test lost to a station that was not
part of the exchange, while the operator reasonably assumed it was normal
contention with their own peer.

A station already knows both halves of this. It knows when carrier sense
held it off, and it knows when it last decoded a frame from the station it
is working. If the channel was busy while the peer was demonstrably not
transmitting, somebody else was on it.

The classification is deliberately generous to the peer: anything close in
time to a peer frame counts as the peer, so the "unidentified" figure is a
floor, not a guess. This measures only; nothing here changes what goes on
the air.
"""
from __future__ import annotations

import time

# A hold that starts within this long after the last decoded peer frame is
# put down to the peer. Generous on purpose: the peer's transmission may
# have continued well past the frame we decoded from it, and over-counting
# a third station would be the worse error.
PEER_WINDOW_S = 8.0

# Below this a hold is ordinary turnaround timing, not somebody occupying
# the channel, and counting it would bury the signal in noise.
MIN_HOLD_S = 0.3


class ChannelShare:
    """Running totals of who held the channel, for the station report."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.peer_n = 0
        self.peer_s = 0.0
        self.other_n = 0
        self.other_s = 0.0
        self.other_level_sum = 0.0
        self.other_level_n = 0
        self.other_level_peak = None
        self.longest_other_s = 0.0

    def note_hold(self, seconds, last_peer_rx_s=None, level_dbfs=None, now=None) -> bool:
        """One carrier-sense hold. Returns True if it looked like a third
        station. Anything unusable is counted as the peer, because a wrong
        accusation is worse than a missed one.
        """
        try:
            secs = float(seconds)
        except (TypeError, ValueError):
            return False
        if not (secs >= MIN_HOLD_S):
            return False
        now = self._clock() if now is None else now
        try:
            gap = None if last_peer_rx_s is None else float(now) - float(last_peer_rx_s)
        except (TypeError, ValueError):
            gap = None

        if gap is not None and 0.0 <= gap <= PEER_WINDOW_S:
            self.peer_n += 1
            self.peer_s += secs
            return False

        self.other_n += 1
        self.other_s += secs
        self.longest_other_s = max(self.longest_other_s, secs)
        try:
            if level_dbfs is not None:
                lv = float(level_dbfs)
                if -120.0 < lv < 30.0:
                    self.other_level_sum += lv
                    self.other_level_n += 1
                    self.other_level_peak = (lv if self.other_level_peak is None
                                             else max(self.other_level_peak, lv))
        except (TypeError, ValueError):
            pass
        return True

    @property
    def other_level_mean(self):
        if not self.other_level_n:
            return None
        return self.other_level_sum / self.other_level_n

    def report_lines(self, session_s=None, peer_name=None) -> list[str]:
        if not (self.peer_n or self.other_n):
            return []
        who = peer_name or "the station being worked"
        out = [f"  waiting for {who}: {self.peer_n} times, {self.peer_s:.0f} s "
               f"-- ordinary half-duplex, nothing to fix"]
        if not self.other_n:
            out.append("  nobody else held the channel this run.")
            return out

        lv = self.other_level_mean
        at = f", arriving at {lv:.0f} dBFS" if lv is not None else ""
        out.append(f"  waiting for SOMEBODY ELSE: {self.other_n} times, "
                   f"{self.other_s:.0f} s{at}")
        out.append(f"    longest single hold {self.longest_other_s:.0f} s. These did not "
                   f"coincide with {who}'s transmissions, so another station was using "
                   f"the frequency.")
        try:
            if session_s and float(session_s) > 0:
                pct = 100.0 * self.other_s / float(session_s)
                if pct >= 1.0:
                    out.append(f"    that is {pct:.0f}% of the time this station was running, "
                               f"lost before a single bit could be sent. No modem setting "
                               f"recovers it -- the frequency has to be clear.")
        except (TypeError, ValueError):
            pass
        if self.other_level_peak is not None and self.other_level_peak > -20.0:
            out.append(f"    it peaked at {self.other_level_peak:.0f} dBFS, which is a strong "
                       f"local signal rather than a distant one.")
        return out
