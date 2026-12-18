"""The VARA port while SARA FM is in an Auto modem mode (v0.9.199).

K6IRF, 2026-12-12: Winlink Express's Packet and VARA FM sessions both
auto-launch the same SARA FM. The modem should follow the session: SARA for
Packet (the KISS port), VerityRF for VARA FM (the VARA port).

So in Auto, SARA FM itself listens on the VARA command and data ports. When
a program connects to the command port, SARA FM is told ("client") and
switches. It stops its own modem and starts VerityRF on an inner port, and
says where (set_target). Until then the program's first commands wait unread
in the connection, so nothing is lost. From then on every byte is passed
through unchanged both ways. When the program leaves the command port
("gone"), SARA FM stops VerityRF and its own modem comes back.

No Tk here; events go to a queue the window reads.

v0.9.225, on call (the Pi): LinBPQ connects to its VARA port when it starts
and stays connected, so "a program arrived" would keep VerityRF on and SARA
FM's modem off for good. With on_call, the door itself answers the program's
setup commands (MYCALL, LISTEN, BW..., remembering them) while SARA FM's
modem runs. Only a CONNECT asks for VerityRF ("call"). Once it is up, the
remembered setup is replayed to it (its answers kept from the program), the
CONNECT goes on, and from then on bytes pass through. When the link has been
down IDLE_AFTER_S ("idle"), SARA FM stops VerityRF and its modem comes back,
with the program still connected. A station on call can't be called on VARA
FM: it is a client.
"""
from __future__ import annotations

import queue
import socket
import threading
import time
from typing import Optional

INNER_OFFSET = 10          # VerityRF behind the door: VARA port + 10 (8310/8311)
READY_TIMEOUT_S = 25.0     # VerityRF starting, sound card and PTT included
READY_TIMEOUT_COLD_S = 60.0  # v0.9.204: opened before the window, a cold start included
CONNECT_RETRY_S = 0.2
IDLE_AFTER_S = 8.0         # v0.9.225 on call: the link down this long -> back to SARA


def inner_port(vara_port: int) -> int:
    return int(vara_port) + INNER_OFFSET


class _Pair:
    """One program connection and its VerityRF counterpart, copied both ways."""

    def __init__(self, client: socket.socket, on_end):
        self.client = client
        self.upstream: Optional[socket.socket] = None
        self._on_end = on_end
        self._lock = threading.Lock()
        self.closed = False
        self.quiet = False            # closed on purpose: no "gone"
        # v0.9.205: VARA Ping borrowing the session's connection
        self.divert = None            # VerityRF's lines go here instead of to the program
        self.hold = False             # the program's bytes wait in held
        self.held = bytearray()
        self.hold_lock = threading.Lock()
        # v0.9.218: the command connection only -- the VARA drive saved for the station called
        self.before_connect = None    # fn(target) -> drive dB or None
        self.swallow = 0              # VerityRF's OKs to our DRIVELEVELs, not for the program
        self.on_note = None

    def _up_lines(self, data: bytes, buf: bytearray, dst) -> None:
        """Program -> VerityRF on the command port, a line at a time, so a
        DRIVELEVEL can go ahead of a CONNECT."""
        buf += data
        while b"\r" in buf:
            i = buf.index(b"\r")
            ln, rest = bytes(buf[:i + 1]), buf[i + 1:]
            buf[:] = rest
            words = ln.decode("ascii", "replace").split()
            if len(words) >= 3 and words[0].upper() == "CONNECT":
                drive = None
                try:
                    drive = self.before_connect(words[2].upper())
                except Exception:
                    drive = None
                if drive is not None:
                    self.swallow += 1
                    dst.sendall(f"DRIVELEVEL {int(drive)}\r".encode("ascii"))
                    if self.on_note:
                        self.on_note(f"VARA drive {int(drive)} dB for {words[2].upper()}")
            dst.sendall(ln)

    def _down_lines(self, data: bytes, buf: bytearray, dst) -> None:
        """VerityRF -> program while an OK of ours is due: that OK is dropped."""
        buf += data
        while b"\r" in buf and self.swallow > 0:
            i = buf.index(b"\r")
            ln = bytes(buf[:i + 1])
            del buf[:i + 1]
            if ln.strip().upper() == b"OK":
                self.swallow -= 1
                continue
            dst.sendall(ln)
        if self.swallow <= 0 and buf:
            dst.sendall(bytes(buf))
            buf.clear()

    def close(self, quiet: bool = False):
        with self._lock:
            if self.closed:
                return
            self.closed = True
            self.quiet = self.quiet or quiet
        for s in (self.client, self.upstream):
            if s is None:
                continue
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self._on_end(self)

    def pump(self, src: socket.socket, dst: socket.socket, upward: bool = True):
        """upward: program -> VerityRF; else VerityRF -> program."""
        lines = b""
        upbuf, downbuf = bytearray(), bytearray()
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                if upward:
                    with self.hold_lock:
                        if self.hold:
                            self.held += data
                            continue
                    if self.before_connect is not None:      # v0.9.218
                        self._up_lines(data, upbuf, dst)
                    else:
                        dst.sendall(data)
                    continue
                fn = self.divert
                if fn is None:
                    lines = b""
                    if self.swallow > 0 or downbuf:          # v0.9.218
                        self._down_lines(data, downbuf, dst)
                    else:
                        dst.sendall(data)
                    continue
                lines += data
                while b"\r" in lines:
                    ln, lines = lines.split(b"\r", 1)
                    try:
                        fn(ln.decode("ascii", "replace"))
                    except Exception:
                        pass
        except OSError:
            pass
        fn = self.divert
        if fn is not None:
            try:
                fn(None)                    # the borrower hears the connection went
            except Exception:
                pass
        self.close()


class VaraDoor:
    def __init__(self, port: int, bind: str = "127.0.0.1", ready_timeout: float = READY_TIMEOUT_S):
        self.port, self.bind = int(port), bind
        self.ready_timeout = ready_timeout
        self.events: "queue.Queue" = queue.Queue()
        self._target: Optional[int] = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._listeners: list = []
        self._cmd: Optional[_Pair] = None
        self._data: list = []
        self._lock = threading.Lock()
        self.peer: Optional[str] = None
        self.before_connect = None    # v0.9.218: fn(target) -> VARA drive dB or None
        self.on_call = False          # v0.9.225: VerityRF only for a CONNECT (LinBPQ on the Pi)
        self._oc: Optional["_OnCall"] = None
        self._oc_data: list = []      # the program's data connections (on call)
        self.idle_after_s = IDLE_AFTER_S

    # ── life ──
    def start(self):
        """Listen on the command and data ports. OSError if either is taken."""
        made = []
        try:
            for p in (self.port, self.port + 1):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):          # Windows: no sharing a port
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((self.bind, p))
                s.listen(4)
                s.settimeout(0.3)
                made.append(s)
        except OSError:
            for s in made:
                s.close()
            raise
        self._listeners = made
        for s, kind in zip(made, ("cmd", "data")):
            threading.Thread(target=self._accept, args=(s, kind), name=f"vara-door-{kind}", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        self._ready.set()                 # wake anyone waiting for VerityRF
        for s in self._listeners:
            try:
                s.close()
            except OSError:
                pass
        self.drop(quiet=True)

    @property
    def active(self) -> bool:
        """A program is on the command port."""
        oc = self._oc
        if oc is not None and not oc.closed:
            return True
        c = self._cmd
        return c is not None and not c.closed

    @property
    def calling(self) -> bool:
        """v0.9.225: on call, VerityRF is wanted (a call being made or on)."""
        oc = self._oc
        return oc is not None and not oc.closed and oc.state != "idle"

    # ── told by SARA FM ──
    def set_target(self, port: int):
        """VerityRF is up on port (command) and port+1 (data)."""
        self._target = int(port)
        self._ready.set()

    def clear_target(self):
        self._target = None
        self._ready.clear()

    # ── v0.9.205: VARA Ping through the session's connection ──
    def borrow(self, on_line) -> bool:
        """VerityRF's answers go to on_line(text) (None: connection gone)
        instead of to the program; the program's bytes wait. False if there
        is no session connected through to VerityRF."""
        p = self._cmd
        if p is None or p.closed or p.upstream is None:
            return False
        with p.hold_lock:
            p.hold = True
        p.divert = on_line
        self._borrowed = p
        return True

    def inject(self, text: str):
        p = getattr(self, "_borrowed", None)
        if p is None or p.upstream is None:
            raise OSError("not borrowed")
        p.upstream.sendall((text + "\r").encode("ascii", "replace"))

    def give_back(self):
        """The program's own traffic again; what it sent meanwhile goes on now."""
        p, self._borrowed = getattr(self, "_borrowed", None), None
        if p is None:
            return
        p.divert = None
        with p.hold_lock:
            data, p.held = bytes(p.held), bytearray()
            p.hold = False
            if data and p.upstream is not None and not p.closed:
                try:
                    p.upstream.sendall(data)
                except OSError:
                    pass

    def refuse_call(self):
        """v0.9.225: on call, the CONNECT can't go ahead: the program hears
        DISCONNECTED and stays connected; SARA FM carries on."""
        oc = self._oc
        if oc is None:
            return
        with oc.lock:
            oc.state, oc.pending = "idle", []
        _send(oc.client, "DISCONNECTED")

    def drop(self, quiet: bool = False):
        """Close every connection: a refusal, VerityRF gone, or Stop."""
        with self._lock:
            pairs = ([self._cmd] if self._cmd else []) + list(self._data)
            oc, ocd = self._oc, list(self._oc_data)
            self._oc, self._oc_data = None, []
        for p in pairs:
            p.close(quiet=quiet)
        if oc is not None:
            oc.close()
        for d in ocd:
            d.close()

    # ── inside ──
    def _accept(self, lst: socket.socket, kind: str):
        while not self._stop.is_set():
            try:
                c, addr = lst.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.settimeout(None)
            try:
                c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            if self.on_call:                              # v0.9.225
                self._new_on_call(c, addr, kind)
            elif kind == "cmd":
                self._new_cmd(c, addr)
            else:
                p = _Pair(c, self._ended)
                with self._lock:
                    self._data.append(p)
                threading.Thread(target=self._join, args=(p, 1), daemon=True).start()

    def _new_on_call(self, c, addr, kind):
        if kind == "cmd":
            with self._lock:
                old, self._oc = self._oc, _OnCall(self, c, addr)
                oc = self._oc
            if old is not None:
                old.close()
            self.peer = f"{addr[0]}:{addr[1]}"
            self.events.put(("note", f"a VARA program is on the VARA port ({addr[0]}); SARA FM answers it "
                                     f"until it makes a call"))
            oc.start()
        else:
            d = _OnCallData(self, c)
            with self._lock:
                self._oc_data.append(d)
            d.start()

    def _new_cmd(self, c, addr):
        with self._lock:
            old = self._cmd
            p = _Pair(c, self._ended)
            p.before_connect = self.before_connect
            p.on_note = lambda t: self.events.put(("note", t))
            self._cmd = p
        if old is not None and not old.closed:
            # a new program replaces the old one (VerityRF's own new_client
            # = "replace"); the session goes on, so no "gone"
            old.close(quiet=True)
            self.events.put(("note", f"a new program on the VARA port ({addr[0]}) replaced the old one"))
        else:
            self.peer = f"{addr[0]}:{addr[1]}"
            self.events.put(("client", self.peer))
        threading.Thread(target=self._join, args=(p, 0), daemon=True).start()

    def _join(self, p: _Pair, offset: int):
        deadline = time.monotonic() + self.ready_timeout
        up = None
        while not p.closed and not self._stop.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if not self._ready.wait(min(left, 0.5)) or self._target is None:
                continue
            try:
                up = socket.create_connection(("127.0.0.1", self._target + offset), timeout=2.0)
                up.settimeout(None)
                break
            except OSError:
                time.sleep(CONNECT_RETRY_S)        # VerityRF still opening its ports
        if up is None:
            if not p.closed and not self._stop.is_set() and offset == 0:
                self.events.put(("failed", f"VerityRF did not open its VARA port within "
                                           f"{self.ready_timeout:.0f} s"))
            p.close(quiet=offset != 0)
            return
        try:
            up.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        p.upstream = up
        if p.closed:                   # closed while connecting
            try:
                up.close()
            except OSError:
                pass
            return
        threading.Thread(target=p.pump, args=(up, p.client, False), daemon=True).start()
        p.pump(p.client, up, True)

    def _ended(self, p: _Pair):
        with self._lock:
            if p in self._data:
                self._data.remove(p)
                return
            is_cmd = p is self._cmd
            if is_cmd:
                self._cmd = None
                data = list(self._data)
        if not is_cmd:
            return
        for d in data:                 # the session is over: its data connection too
            d.close(quiet=True)
        if not p.quiet and not self._stop.is_set():
            self.events.put(("gone", self.peer))


# ── v0.9.225: on call ───────────────────────────────────────────────────

def _send(sock, text: str) -> bool:
    try:
        sock.sendall((text + "\r").encode("ascii", "replace"))
        return True
    except OSError:
        return False


class _OnCallData:
    """The program's data connection: kept while SARA FM's modem runs, joined
    to VerityRF's data port while a call is on."""

    def __init__(self, door: "VaraDoor", client: socket.socket):
        self.door, self.client = door, client
        self.up: Optional[socket.socket] = None
        self.closed = False
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._from_program, daemon=True).start()
        oc = self.door._oc
        if oc is not None and oc.state == "through" and self.door._target is not None:
            self.attach(self.door._target + 1)

    def attach(self, port: int) -> bool:
        try:
            up = socket.create_connection(("127.0.0.1", port), timeout=2.0)
            up.settimeout(None)
        except OSError:
            return False
        with self._lock:
            old, self.up = self.up, up
        if old is not None:
            _close(old)
        threading.Thread(target=self._from_verityrf, args=(up,), daemon=True).start()
        return True

    def detach(self):
        with self._lock:
            up, self.up = self.up, None
        if up is not None:
            _close(up)

    def _from_program(self):
        try:
            while True:
                data = self.client.recv(65536)
                if not data:
                    break
                up = self.up
                if up is not None:
                    try:
                        up.sendall(data)
                    except OSError:
                        pass
        except OSError:
            pass
        self.close()

    def _from_verityrf(self, up):
        try:
            while True:
                data = up.recv(65536)
                if not data:
                    break
                self.client.sendall(data)
        except OSError:
            pass

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.detach()
        _close(self.client)
        with self.door._lock:
            if self in self.door._oc_data:
                self.door._oc_data.remove(self)


def _close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


class _OnCall:
    """The program's command connection on call. States: "idle" (SARA FM
    answers), "calling" (VerityRF starting), "through" (bytes pass both ways)."""

    REPLAYED = ("MYCALL", "LISTEN", "BW500", "BW2300", "BW2750", "CHAT", "COMPRESSION", "WINLINK", "P2P",
                "PUBLIC", "CWID", "RETRIES", "GATEWAY", "CQFRAME", "ENCRYPTION")

    def __init__(self, door: "VaraDoor", client: socket.socket, addr):
        self.door, self.client = door, client
        self.state = "idle"
        self.setup: dict = {}         # first word -> the program's latest such line
        self.pending: list = []       # its lines while VerityRF starts
        self.up: Optional[socket.socket] = None
        self.swallow = 0              # VerityRF's answers to the replayed setup
        self.linked = False
        self.closed = False
        self.lock = threading.RLock()
        self._idle_timer: Optional[threading.Timer] = None
        self.target: Optional[str] = None

    def start(self):
        threading.Thread(target=self._from_program, daemon=True).start()

    # ── the program ──
    def _from_program(self):
        buf = b""
        try:
            while True:
                data = self.client.recv(65536)
                if not data:
                    break
                buf += data
                while b"\r" in buf:
                    ln, buf = buf.split(b"\r", 1)
                    self._line(ln.decode("ascii", "replace").strip())
        except OSError:
            pass
        self.close(left=True)

    def _line(self, ln: str):
        if not ln:
            return
        words = ln.split()
        w0 = words[0].upper()
        with self.lock:
            if self.state == "through":
                self._to_verityrf(ln, words)
                return
            if self.state == "calling":
                self.pending.append(ln)
                return
            if w0 == "CONNECT" and len(words) >= 3:
                self.state, self.pending, self.target = "calling", [ln], words[2].upper()
                self.door.events.put(("call", self.target))
                threading.Thread(target=self._go_through, daemon=True).start()
                return
        # idle: SARA FM answers as VerityRF would
        if w0 == "VERSION":
            _send(self.client, "VERSION VerityRF FM (SARA FM on call)")
            return
        if w0 in ("DISCONNECT", "ABORT"):
            _send(self.client, "OK")
            return
        if w0 in ("DRIVELEVEL", "CLEANTXBUFFER", "PING"):
            _send(self.client, "OK")
            return
        key = w0 if w0 not in ("BW500", "BW2300", "BW2750") else "BW"
        with self.lock:
            self.setup[key] = ln
        _send(self.client, "OK")
        if w0 == "MYCALL" and len(words) > 1:
            _send(self.client, "REGISTERED " + " ".join(w.upper() for w in words[1:]))
            _send(self.client, "ENCRYPTION DISABLED")

    def _to_verityrf(self, ln: str, words: list):
        """Through: on to VerityRF, the station's own drive level ahead of a CONNECT."""
        up = self.up
        if up is None:
            return
        if words[0].upper() == "CONNECT" and len(words) >= 3:
            self._cancel_idle()
            self._drive_for(words[2].upper(), up)
        if words[0].upper() not in ("CONNECT", "DISCONNECT", "ABORT"):
            key = words[0].upper() if words[0].upper() not in ("BW500", "BW2300", "BW2750") else "BW"
            self.setup[key] = ln
        _send(up, ln)

    def _drive_for(self, target: str, up):
        fn = self.door.before_connect
        if fn is None:
            return
        try:
            drive = fn(target)
        except Exception:
            drive = None
        if drive is not None:
            self.swallow += 1
            _send(up, f"DRIVELEVEL {int(drive)}")
            self.door.events.put(("note", f"VARA drive {int(drive)} dB for {target}"))

    # ── VerityRF ──
    def _go_through(self):
        door = self.door
        deadline = time.monotonic() + READY_TIMEOUT_COLD_S
        up = None
        while not self.closed and not door._stop.is_set() and time.monotonic() < deadline:
            if not door._ready.wait(0.5) or door._target is None:
                continue
            try:
                up = socket.create_connection(("127.0.0.1", door._target), timeout=2.0)
                up.settimeout(None)
                break
            except OSError:
                time.sleep(CONNECT_RETRY_S)
        if up is None:
            with self.lock:
                self.state = "idle"
            if not self.closed:
                _send(self.client, "DISCONNECTED")
                door.events.put(("failed", "VerityRF did not open its VARA port in time for the call"))
                door.events.put(("idle", None))
            return
        for d in list(door._oc_data):
            d.attach(door._target + 1)
        with self.lock:
            self.up = up
            threading.Thread(target=self._from_verityrf, args=(up,), daemon=True).start()
            for ln in self.setup.values():
                self.swallow += 1
                _send(up, ln)
            self.state = "through"
            pending, self.pending = self.pending, []
            for ln in pending:
                self._to_verityrf(ln, ln.split())

    def _from_verityrf(self, up):
        buf = b""
        try:
            while True:
                data = up.recv(65536)
                if not data:
                    break
                buf += data
                while b"\r" in buf:
                    ln, buf = buf.split(b"\r", 1)
                    self._verityrf_line(ln.decode("ascii", "replace").strip())
        except OSError:
            pass
        with self.lock:
            gone = self.up is up and self.state == "through"
        if gone and not self.closed:
            # VerityRF went away under a call
            if self.linked:
                _send(self.client, "DISCONNECTED")
            self.linked = False
            self._to_idle()

    def _verityrf_line(self, ln: str):
        if not ln:
            return
        w0 = ln.split()[0].upper()
        with self.lock:
            if self.swallow > 0 and (w0 in ("OK", "WRONG") or w0 == "VERSION"):
                self.swallow -= 1
                return
        if w0 == "CONNECTED":
            self.linked = True
            self._cancel_idle()
        elif w0 == "DISCONNECTED":
            self.linked = False
            self._arm_idle()
        _send(self.client, ln)

    # ── back to SARA ──
    def _arm_idle(self):
        self._cancel_idle()
        t = threading.Timer(self.door.idle_after_s, self._idle_due)
        t.daemon = True
        self._idle_timer = t
        t.start()

    def _cancel_idle(self):
        t, self._idle_timer = self._idle_timer, None
        if t is not None:
            t.cancel()

    def _idle_due(self):
        with self.lock:
            if self.linked or self.state != "through" or self.closed:
                return
        self._to_idle()

    def _to_idle(self):
        with self.lock:
            if self.state == "idle":
                return
            self.state = "idle"
            up, self.up = self.up, None
            self.swallow = 0
        self._cancel_idle()
        if up is not None:
            _close(up)
        for d in list(self.door._oc_data):
            d.detach()
        self.door.clear_target()
        self.door.events.put(("idle", None))

    def close(self, left: bool = False):
        if self.closed:
            return
        self.closed = True
        was = self.state
        self._cancel_idle()
        with self.lock:
            up, self.up = self.up, None
            self.state = "idle"
        if up is not None:
            _close(up)
        _close(self.client)
        for d in list(self.door._oc_data):
            d.close()
        with self.door._lock:
            if self.door._oc is self:
                self.door._oc = None
        if left and was != "idle":
            self.door.clear_target()
            self.door.events.put(("idle", None))
