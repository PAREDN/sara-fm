"""SARA FM keys the radio for VerityRF (v0.9.226).

DW3IRF (the Pi): SARA FM opens the RA-Board through hidapi's libusb back end,
which takes the board's HID interface from the kernel, so no /dev/hidraw is
left and VerityRF -- which keys a CM108 through hidraw on Linux -- found no
PTT ("PTT device '0d8c:0012' not found") and sat degraded.

So while VerityRF runs for SARA FM, SARA FM answers on a loopback port with
the few commands of rigctld that VerityRF's PTT uses (ptt.method "rigctld"):

    T 1 / T 0   key / release  -> RPRT 0 (or RPRT -1 when the PTT fails)
    t           the PTT state  -> 1 / 0
    anything else              -> RPRT -11 (not implemented, as rigctld says)

VerityRF keeps its own lead and tail (it times the "T 1" its lead ahead of the
audio). Any PTT SARA FM has -- CM108 through libusb, Pi GPIO, RTS/DTR, CI-V,
Hamlib -- then keys VerityRF's transmissions too.

Safety: the radio is released when VerityRF's connection goes, when the
server stops, and after MAX_KEY_S keyed without a release.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Optional

MAX_KEY_S = 35.0          # VerityRF's own limit is 30 s (--ptt-max): this is the backstop
PORT_OFFSET = 30          # the VARA port + 30: 8330 next to 8300


class PttServer:
    def __init__(self, ptt, port: int, log=None, max_key_s: float = MAX_KEY_S):
        self.ptt, self.port, self.log = ptt, int(port), log
        self.max_key_s = max_key_s
        self.keyed = False
        self._keyed_at = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self.commands = 0

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(2)
        s.settimeout(0.3)
        self._sock = s
        threading.Thread(target=self._accept, name="ptt-server", daemon=True).start()
        threading.Thread(target=self._watchdog, name="ptt-server-watchdog", daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._set(False)

    # ── inside ──
    def _note(self, text):
        if self.log:
            try:
                self.log(text)
            except Exception:
                pass

    def _set(self, on: bool) -> bool:
        with self._lock:
            if on == self.keyed and not on:
                return True
            try:
                if on:
                    self.ptt.ptt_on()
                    self._keyed_at = time.monotonic()
                else:
                    self.ptt.ptt_off()
                self.keyed = on
                return True
            except Exception as e:
                self._note(f"VARA mode: SARA FM's PTT {'key' if on else 'release'} for VerityRF failed: {e}")
                if not on:
                    self.keyed = False
                return False

    def _watchdog(self):
        while not self._stop.wait(0.5):
            if self.keyed and time.monotonic() - self._keyed_at > self.max_key_s:
                self._note(f"VARA mode: VerityRF kept the radio keyed over {self.max_key_s:.0f} s -- "
                           f"SARA FM released it.")
                self._set(False)

    def _accept(self):
        while not self._stop.is_set():
            try:
                c, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c: socket.socket):
        c.settimeout(None)
        buf = b""
        try:
            while not self._stop.is_set():
                d = c.recv(1024)
                if not d:
                    break
                buf += d
                while b"\n" in buf:
                    ln, buf = buf.split(b"\n", 1)
                    reply = self.answer(ln.decode("ascii", "replace").strip())
                    if reply is not None:
                        c.sendall(reply.encode("ascii"))
        except OSError:
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass
            self._set(False)              # VerityRF gone: never leave the radio keyed

    def answer(self, cmd: str) -> Optional[str]:
        if not cmd:
            return None
        self.commands += 1
        if cmd in ("T 1", "T1", "\\set_ptt 1"):
            return "RPRT 0\n" if self._set(True) else "RPRT -1\n"
        if cmd in ("T 0", "T0", "\\set_ptt 0"):
            return "RPRT 0\n" if self._set(False) else "RPRT -1\n"
        if cmd in ("t", "\\get_ptt"):
            return "1\n" if self.keyed else "0\n"
        return "RPRT -11\n"
