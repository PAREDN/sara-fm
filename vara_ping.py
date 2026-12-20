"""VARA FM "Ping" through VerityRF (v0.9.203; through a Winlink session's
connection, v0.9.205).

VerityRF has no ping command that SARA FM knows of (its pages list none).
So this is a link test, done the way Winlink Express would do it. Over
VerityRF's VARA host ports: CONNECT to the station, read the S/N and speed
level VerityRF reports, then DISCONNECT. That tells you if the station
answers on VARA FM, how fast the link came up, and how good it is -- in
seconds, with no message sent.

Two ways to reach VerityRF:
  * SocketLink: SARA FM's own connection to VerityRF's command and data
    ports, when no program is using it.
  * DoorLink (v0.9.205, K6IRF: VARA Ping refused while Winlink Express's
    VARA FM session window was open): through the connection the Winlink
    session already holds, which passes through SARA FM (vara_door). While
    the ping runs, VerityRF's answers go to the ping and not to Winlink
    Express, and what Winlink Express sends waits until it is over.

No Tk here: run() in a thread, the result is a dict.
"""
from __future__ import annotations

import queue
import socket
import threading
import time
from typing import Optional

import vara_mode as vm

# v0.9.209: VerityRF reports S/N 3.5 dB below what it measures (verityrf-fm
# arq/adapt.rs SNR_OFFSET_DB = -3.5). VARA FM's own Ping window shows the
# measurement itself: K6IRF's recording of a VARA FM ping to 4I1JKA, decoded
# with VerityRF's receiver, measured 10.7 dB where VARA FM showed +10.8 and
# VerityRF's link reported +7. VARA Ping adds the 3.5 back, so its number is
# on VARA FM's scale.
VARA_SCALE_DB = 3.5
READY_S = 25.0        # VerityRF still starting: keep trying its port this long
CALL_S = 75.0         # CONNECT to CONNECTED or DISCONNECTED (VerityRF retries a few times)
LISTEN_S = 0.0        # v0.9.206: no fixed hold once the S/N is in (0.9.203-205 held 3 s)
SN_WAIT_S = 6.0       # v0.9.207 (K6IRF: 0.9.206 showed no S/N): on the CALLING side VerityRF
                      # gives no S/N with the answer -- it reports one for the first frame the
                      # station sends after our GO (session.rs on_connect_reply, then rx_stats).
                      # So wait for that one SN, then disconnect at once.
BYE_S = 15.0          # DISCONNECT to DISCONNECTED, then ABORT
PING_S = 15.0         # v0.9.210: PING to PINGACK/PINGFAIL (our VerityRF waits 8 s for the reply)


class SocketLink:
    """SARA FM's own connection to VerityRF's VARA ports."""

    def __init__(self, port: int, ready_s: float = READY_S, clock=time.monotonic):
        self.port, self.ready_s, self.clock = int(port), ready_s, clock
        self.cmd = self.data = None
        self._buf = b""

    def _open(self, port, cancel):
        end = self.clock() + self.ready_s
        while not cancel.is_set() and self.clock() < end:
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
                s.settimeout(0.25)
                return s
            except OSError:
                time.sleep(0.3)
        return None

    def start(self, cancel) -> Optional[str]:
        self.cmd = self._open(self.port, cancel)
        if self.cmd is None:
            return f"VerityRF's VARA port {self.port} did not answer"
        self.data = self._open(self.port + 1, cancel)     # Winlink Express holds both; so do we
        return None

    def send(self, text: str):
        self.cmd.sendall((text + "\r").encode("ascii", "replace"))

    def get(self, timeout: float):
        """The next line; "" if none came in time; None if VerityRF closed."""
        end = self.clock() + timeout
        while True:
            if b"\r" in self._buf:
                ln, self._buf = self._buf.split(b"\r", 1)
                t = ln.decode("ascii", "replace").strip()
                if t:
                    return t
                continue
            if self.clock() >= end:
                return ""
            try:
                d = self.cmd.recv(4096)
                if not d:
                    return None
                self._buf += d
            except socket.timeout:
                pass
            except OSError:
                return None
            if self.data is not None:
                try:
                    self.data.recv(4096)                   # nothing should come; keep it drained
                except (socket.timeout, OSError):
                    pass

    def close(self):
        for s in (self.cmd, self.data):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass


class DoorLink:
    """Through the Winlink session's own connection (vara_door.VaraDoor)."""

    def __init__(self, door):
        self.door = door
        self.q: "queue.Queue" = queue.Queue()

    def start(self, cancel) -> Optional[str]:
        if not self.door.borrow(self.q.put):
            return "the VARA session's connection is not ready"
        return None

    def send(self, text: str):
        self.door.inject(text)

    def get(self, timeout: float):
        try:
            t = self.q.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return ""
        return t.strip() if t is not None else None

    def close(self):
        self.door.give_back()


class VaraPing:
    def __init__(self, port: int, mycall: str, target: str, clock=time.monotonic,
                 ready_s=READY_S, call_s=CALL_S, listen_s=LISTEN_S, bye_s=BYE_S, link=None, drive=None):
        self.port, self.mycall, self.target = int(port or 0), mycall.upper().strip(), target.upper().strip()
        self.drive = drive          # v0.9.218: this station's own VARA drive level (dB), or None
        self.clock = clock
        self.ready_s, self.call_s, self.listen_s, self.bye_s = ready_s, call_s, listen_s, bye_s
        self.link = link
        self.lines: list = []           # what VerityRF said, for the log
        self.notes: list = []
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self) -> dict:
        res = {"ok": False, "target": self.target, "connect_s": None, "snr": None, "level": None,
               "bps": None, "bw": None, "error": None, "method": "link",
               "vu": None, "their_snr": None, "their_vu": None}
        if not self.mycall or not self.target:
            res["error"] = "your callsign and the station to ping are both needed"
            return res
        link = self.link or SocketLink(self.port, self.ready_s, self.clock)
        why = link.start(self._cancel)
        if why:
            res["error"] = why
            link.close()
            return res

        def lines(until):
            while not self._cancel.is_set():
                left = until - self.clock()
                if left <= 0:
                    yield ""
                    return
                t = link.get(min(left, 0.5))
                if t is None:
                    yield None
                    return
                if t:
                    self.lines.append(t)
                    yield t

        def take(t):
            u = t.upper()
            if u.startswith("SN "):
                try:
                    res["snr_verityrf"] = float(t.split()[1])
                    res["snr"] = round(res["snr_verityrf"] + VARA_SCALE_DB, 1)
                except (IndexError, ValueError):
                    pass
            elif u.startswith("BITRATE"):
                lvl, bps = vm.parse_bitrate(t)
                if lvl:
                    res["level"], res["bps"] = lvl, bps

        try:
            if self.link is None:
                link.send(f"MYCALL {self.mycall}")     # the Winlink session has already set it
                if self.drive is not None:             # v0.9.218: the drive saved for this station
                    link.send(f"DRIVELEVEL {int(self.drive)}")
            # v0.9.210: VerityRF's PAREDN build sends VARA FM's real ping: one ping, one pong,
            # both stations' S/N and VU, no link. An unchanged VerityRF answers WRONG: then the
            # short link test below.
            link.send(f"PING {self.mycall} {self.target}")
            self.notes.append(("pinging", self.target))
            fallback = False
            for t in lines(self.clock() + PING_S):
                if t is None:
                    res["error"] = "VerityRF closed the connection"
                    return res
                if t == "":
                    res["error"] = f"no answer to the ping from VerityRF in {PING_S:.0f} s"
                    return res
                u = t.upper()
                if u == "WRONG":
                    fallback = True
                    res["fallback"] = True
                    break
                if u.startswith("PINGACK"):
                    parts = t.split()
                    num = lambda i, f=float: (f(parts[i]) if len(parts) > i and parts[i] != "-" else None)
                    try:
                        res.update(ok=True, method="ping", their_snr=num(2), their_vu=num(3, int),
                                   snr=num(4), vu=num(5, int))
                    except ValueError:
                        res["error"] = f"VerityRF's answer could not be read: {t}"
                        res["ok"] = False
                    return res
                if u.startswith("PINGFAIL"):
                    why = t.split()[2].upper() if len(t.split()) > 2 else ""
                    res["method"] = "ping"
                    res["error"] = (f"{self.target} did not answer the VARA FM ping" if why == "TIMEOUT" else
                                    "VerityRF is busy (a link or a call under way)" if why == "BUSY" else t)
                    return res
            if not fallback:
                return res
            link.send(f"CONNECT {self.mycall} {self.target}")
            self.notes.append(("calling", self.target))
            t0 = self.clock()
            outcome = None
            for t in lines(t0 + self.call_s):
                if t is None:
                    res["error"] = "VerityRF closed the connection"
                    return res
                if t == "":
                    break
                u = t.upper()
                take(t)
                if u.startswith("CONNECTED"):
                    outcome = "up"
                    parts = t.split()
                    res["bw"] = parts[3] if len(parts) > 3 else None
                    break
                if u.startswith("DISCONNECTED"):
                    outcome = "no"
                    break
            if self._cancel.is_set():
                link.send("ABORT")
                res["error"] = "cancelled"
                return res
            if outcome != "up":
                res["error"] = (f"{self.target} did not answer" if outcome == "no" else
                                f"no answer from {self.target} in {self.call_s:.0f} s")
                if outcome is None:
                    link.send("ABORT")
                    for t in lines(self.clock() + 3):            # let its DISCONNECTED go by
                        if not t or t.upper().startswith("DISCONNECTED"):
                            break
                return res
            res["ok"], res["connect_s"] = True, round(self.clock() - t0, 1)
            self.notes.append(("connected", res["connect_s"]))
            hold = self.listen_s if res["snr"] is not None else max(self.listen_s, SN_WAIT_S)
            if hold > 0:
                for t in lines(self.clock() + hold):
                    if not t:
                        break
                    take(t)
                    if res["snr"] is not None and self.listen_s <= 0:
                        break
            link.send("DISCONNECT")
            gone = False
            for t in lines(self.clock() + self.bye_s):
                if t is None or t == "" or t.upper().startswith("DISCONNECTED"):
                    gone = t is not None and t != ""
                    break
                take(t)
            if not gone:
                link.send("ABORT")
                for t in lines(self.clock() + 3):
                    if not t or t.upper().startswith("DISCONNECTED"):
                        break
            return res
        finally:
            link.close()


def ping_exchange(link, lines, mycall: str, target: str, timeout: float = PING_S) -> dict:
    """v0.9.212: one PING over an open link to VerityRF. -> {"status": "ack" | "fail" |
    "wrong" | "timeout" | "closed", their_snr, their_vu, snr, vu, why}."""
    link.send(f"PING {mycall} {target}")
    out = {"status": "timeout", "their_snr": None, "their_vu": None, "snr": None, "vu": None, "why": ""}
    for t in lines(timeout):
        if t is None:
            out["status"] = "closed"
            return out
        if t == "":
            return out
        u = t.upper()
        if u == "WRONG":
            out["status"] = "wrong"
            return out
        if u.startswith("PINGACK"):
            parts = t.split()

            def num(i, f=float):
                return f(parts[i]) if len(parts) > i and parts[i] != "-" else None
            try:
                out.update(status="ack", their_snr=num(2), their_vu=num(3, int), snr=num(4), vu=num(5, int))
            except ValueError:
                out.update(status="fail", why=f"unreadable answer: {t}")
            return out
        if u.startswith("PINGFAIL"):
            out.update(status="fail", why=(t.split()[2].upper() if len(t.split()) > 2 else ""))
            return out
    return out


class VaraTune:
    """v0.9.212 (K6IRF): VARA Auto-Tune -- the drive level that the far station
    hears best, found the way SARA FM's own Auto-Tune finds levels: pings at a
    row of drive levels, the far station's report (its S/N of each ping, in its
    pong) averaged per level. VerityRF's DRIVELEVEL changes the drive level while
    it runs, so it all happens over one connection, with no restarts.
    Needs VerityRF's PAREDN build (PING)."""

    # v0.9.213 (K6IRF): 5 pings, one per level, up to VerityRF's loudest -- side by side with
    # VARA FM, four gateways heard VerityRF at -12 dB 8-14 dB quieter (VU) than VARA FM at its
    # -18, and 4-8 dB worse S/N; 0.9.212's range stopped at -8 dB. One ping per level is noisy,
    # so the results add up per station across runs (prior=) and the choice uses them all.
    COARSE = (-20, -15, -10, -5, 0)
    PER_LEVEL = 1
    FINE_STEP = 0
    LOWER = (-25, -30)       # v0.9.246: when the quietest step wins, look below it
    PRIOR_MAX_S = 3600.0     # v0.9.246: earlier runs count for an hour

    def __init__(self, port: int, mycall: str, target: str, link=None, clock=time.monotonic, ready_s=READY_S,
                 coarse=None, per_level=None, gap_s: float = 0.5, prior=None, fine_step=None):
        self.port, self.mycall, self.target = int(port or 0), mycall.upper().strip(), target.upper().strip()
        self.link, self.clock, self.ready_s = link, clock, ready_s
        self.coarse = tuple(coarse or self.COARSE)
        self.per_level = per_level or self.PER_LEVEL
        self.gap_s = gap_s
        self.stats = DriveStats()
        if prior is not None:                       # this station's earlier VARA Tune results
            # v0.9.246 (DW3IRF): only recent ones. A run from hours before, with the
            # RA-Board's plug half seated, kept pulling the average away from what the
            # station did now -- after a fix, the old pings outvoted the new.
            cutoff = time.time() - self.PRIOR_MAX_S
            for d, rows in prior.by_drive.items():
                keep = [r for r in rows if len(r) > 3 and r[3] >= cutoff]
                if keep:
                    self.stats.by_drive[d] = keep
        self.fine_step = self.FINE_STEP if fine_step is None else fine_step
        self.progress = ""               # for the window: what it is doing now
        self.lines_log: list = []
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self) -> dict:
        res = {"ok": False, "best": None, "error": None, "summary": [], "replies": 0, "pings": 0, "last": None}
        if not self.mycall or not self.target:
            res["error"] = "your callsign and the station to tune with are both needed"
            return res
        link = self.link or SocketLink(self.port, self.ready_s, self.clock)
        why = link.start(self._cancel)
        if why:
            res["error"] = why
            link.close()
            return res

        def lines(secs):
            until = self.clock() + secs
            while not self._cancel.is_set():
                left = until - self.clock()
                if left <= 0:
                    yield ""
                    return
                t = link.get(min(left, 0.5))
                if t is None:
                    yield None
                    return
                if t:
                    self.lines_log.append(t)
                    yield t

        def drive(d):
            link.send(f"DRIVELEVEL {int(d)}")
            for t in lines(3):                      # its OK
                if not t or t.upper() == "OK":
                    break

        def level(d):
            drive(d)
            for k in range(self.per_level):
                if self._cancel.is_set():
                    return "cancelled"
                self.progress = f"drive {d} dB, ping {k + 1} of {self.per_level}"
                r = ping_exchange(link, lines, self.mycall, self.target)
                res["pings"] += 1
                if r["status"] == "wrong":
                    return "wrong"
                if r["status"] == "closed":
                    return "closed"
                if r["status"] == "ack":
                    res["replies"] += 1
                    one = {"ok": True, "method": "ping", "target": self.target, "their_snr": r["their_snr"],
                           "their_vu": r["their_vu"], "snr": r["snr"], "vu": r["vu"]}
                    self.stats.add(d, one)
                    res["last"] = one
                time.sleep(self.gap_s)
            return "ok"

        try:
            if self.link is None:
                link.send(f"MYCALL {self.mycall}")
            for d in self.coarse:
                s = level(d)
                if s == "wrong":
                    res["error"] = "this VerityRF has no VARA FM ping -- VARA Auto-Tune needs PAREDN's VerityRF"
                    return res
                if s in ("closed", "cancelled"):
                    res["error"] = "VerityRF closed the connection" if s == "closed" else "cancelled"
                    return res
            if res["replies"] == 0:
                res["error"] = f"{self.target} answered none of the {res['pings']} pings"
                return res
            best = self.stats.best()
            # v0.9.246 (DW3IRF): the quietest step won (+25.5 at -15 and at -20), so
            # nothing said whether quieter still was better. Go on down while it is.
            for d in self.LOWER:
                if best != min(self.stats.by_drive) or d >= best or d < -30 or d in self.stats.by_drive:
                    break
                res["lower"] = True
                if level(d) in ("closed", "cancelled", "wrong"):
                    break
                best = self.stats.best()
            if self.fine_step:
                for d in sorted({best - self.fine_step, best, best + self.fine_step}):   # a closer look around it
                    if -30 <= d <= 0 and (d == best or d not in self.stats.by_drive):
                        if level(d) in ("closed", "cancelled", "wrong"):
                            break
                best = self.stats.best()
            drive(best)
            res.update(ok=True, best=best, summary=self.stats.summary(), hint=flat_vu_hint(self.stats))
            return res
        finally:
            link.close()


FLAT_SPAN_DB = 15      # drive levels at least this far apart...
FLAT_VU_DB = 4         # ...whose far-end VU moved less than this


def flat_vu_hint(stats) -> str:
    """v0.9.246 (DW3IRF, 19 Dec 2026): over a whole day the far station's VU
    for this Pi sat at -16 (K6IRF-10) and -42 (N3LO-10) at every drive from
    -25 to -5, and its S/N would not rise above ~+10 whatever was changed.
    Reseating the RA-Board's USB plug ended it: the VU followed the drive again
    and S/N went to +25. A receiver that hears the same level whatever you send
    is being sent something squashed flat -- a limiter, or a bad contact in the
    transmit audio. Nothing in SARA FM's settings fixes that, so say where to
    look. "" when the VU did follow the drive (or there is too little to tell)."""
    pts = []
    for d, rows in stats.by_drive.items():
        vus = [r[1] for r in rows if r[1] is not None]
        if vus:
            pts.append((d, sum(vus) / len(vus)))
    if len(pts) < 3:
        return ""
    span = max(d for d, _ in pts) - min(d for d, _ in pts)
    vu_moved = max(v for _, v in pts) - min(v for _, v in pts)
    if span < FLAT_SPAN_DB or vu_moved >= FLAT_VU_DB:
        return ""
    return (f"VARA Auto-Tune: the far station heard you at the same level (VU within {vu_moved:.0f} dB) over "
            f"{span} dB of drive -- your transmit audio isn't following the drive level. Something between "
            f"the sound card and the radio is squashing it: reseat the interface's USB plug and the cable to "
            f"the radio first (at DW3IRF that was the whole fix), then check the radio's mic gain or any "
            f"mic processing.")


def tune_text(r: dict) -> str:
    if not r.get("ok"):
        return f"VARA Auto-Tune: {r.get('error') or 'failed'}."
    return (f"VARA Auto-Tune: best drive level {r['best']} dB ({r['replies']} of {r['pings']} pings answered) "
            f"-- now set in Settings > Devices > Modem.")


def result_text(r: dict) -> str:
    if r.get("ok") and r.get("method") == "ping":
        def sn(v):
            return "--" if v is None else f"{v:+.1f} dB"

        def vu(v):
            return "" if v is None else f" (VU {v} dB)"
        return (f"{r['target']} answered the VARA FM ping: they hear you S/N {sn(r.get('their_snr'))}"
                f"{vu(r.get('their_vu'))}, you hear them S/N {sn(r.get('snr'))}{vu(r.get('vu'))}.")
    if r.get("ok"):
        bits = [f"{r['target']} answered on VARA FM in {r['connect_s']:.1f} s"]
        if r.get("bw"):
            bits.append(str(r["bw"]).lower())
        if r.get("snr") is not None:
            bits.append(f"S/N {r['snr']:+.0f} dB")
        if r.get("level"):
            bits.append(f"level {r['level']} ({r['bps']} bps)")
        return ", ".join(bits) + "."
    return f"VARA Ping {r.get('target') or ''}: {r.get('error') or 'failed'}."


class DriveStats:
    """v0.9.211 (K6IRF, tuning VerityRF's drive level by VARA Ping): one ping's
    S/N swings +-4 dB with the path, more than the effect of a few dB of
    drive. So the pings are kept per drive level and averaged."""

    def __init__(self):
        self.by_drive = {}            # drive dB -> [(their_snr, their_vu, our_snr)]

    def add(self, drive, r: dict):
        if drive is None or not r.get("ok") or r.get("method") != "ping" or r.get("their_snr") is None:
            return False
        self.by_drive.setdefault(int(drive), []).append((r["their_snr"], r.get("their_vu"), r.get("snr"),
                                                         time.time()))
        return True

    @staticmethod
    def _avg(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None

    def line(self, drive) -> str:
        rows = self.by_drive.get(int(drive), [])
        sn, vu = self._avg([r[0] for r in rows]), self._avg([r[1] for r in rows])
        return (f"drive {int(drive)} dB: they hear you S/N {sn:+.1f} dB" + (f", VU {vu:.0f} dB" if vu is not None else "")
                + f" (average of {len(rows)} ping{'s' if len(rows) != 1 else ''})")

    def best(self):
        """The drive level with the highest average far-end S/N; a tie goes to the quieter."""
        if not self.by_drive:
            return None
        return max(sorted(self.by_drive), key=lambda d: (round(self._avg([r[0] for r in self.by_drive[d]]), 1), -d))

    def summary(self) -> list:
        """Each drive level tried, best (highest average S/N at the far end) marked."""
        if not self.by_drive:
            return []
        best = self.best()
        out = [self.line(d) + ("   <- best so far" if d == best and len(self.by_drive) > 1 else "")
               for d in sorted(self.by_drive, reverse=True)]
        return out
