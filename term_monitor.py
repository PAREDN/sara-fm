# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""SARA Terminal's Monitor and MHeard (v0.9.261), like UZ7HO EasyTerm's.

Field (DW1IRF): "a monitor channel where we can see raw SARA FM activity
data. Mheard ..."

Every AX.25 frame SARA FM decodes off the air, and every one it sends, is
handed here (App._monitor) -- other stations' sessions too, not only the
terminal's. The Monitor shows them EasyTerm style:

    12:34:56 RX Fm DW1IRF To DX1PRD-10 Via DW3IRF* <I S2 R1 P> S/N +24 QPSK
        [WL2K-5.0-B2FWIHJM$]

MHeard keeps who was heard: first and last time, frames, best and last S/N,
the mode, and whether direct or through a digipeater. No tkinter here.
"""
from __future__ import annotations

import threading
import time
from collections import deque

import ax25_term as A

MAX_LINES = 1500


def control_text(control: int, command: bool) -> str:
    pf = bool(control & A.PF)
    if control & 1 == 0:
        return f"I S{(control >> 1) & 7} R{(control >> 5) & 7}" + (" P" if pf and command else " F" if pf else "")
    if control & 3 == 1:
        name = {A.RR: "RR", A.RNR: "RNR", A.REJ: "REJ"}.get(control & 0x0F, "S?")
        return f"{name} R{(control >> 5) & 7}" + (" P" if pf and command else " F" if pf else "")
    base = control & ~A.PF & 0xFF
    name = {A.SABM: "SABM", A.DISC: "DISC", A.UA: "UA", A.DM: "DM", A.FRMR: "FRMR",
            A.UI: "UI", 0x6F: "SABME", 0xAF: "XID", 0xE3: "TEST"}.get(base, f"U{base:02X}")
    return name + (" P" if pf and command else " F" if pf else "")


def _hops(frame: bytes):
    """[(call, repeated)] for the digipeater fields."""
    out, pos = [], 14
    if len(frame) < 14 or frame[13] & 1:
        return out
    while pos + 7 <= len(frame):
        call, h, last = A.dec_addr(frame[pos:pos + 7])
        out.append((A.norm(call), h))
        pos += 7
        if last:
            break
    return out


def printable(info: bytes, limit: int = 300) -> str:
    t = A.strip_colours(info[:limit].decode("utf-8", "replace"))
    t = "".join(ch if (32 <= ord(ch) < 127 or ord(ch) > 160 or ch == "\n") else "." for ch in t)
    return t.rstrip("\n")


def format_frame(frame: bytes, direction: str, note: str = "", when=None) -> list:
    """-> [(text, kind)] lines: the header line, then the info, indented."""
    p = A.parse(frame)
    ts = time.strftime("%H:%M:%S", time.localtime(when or time.time()))
    if not p:
        return [(f"{ts} {direction} ({len(frame)} bytes, not AX.25)", direction)]
    hops = _hops(frame)
    via = (" Via " + ",".join(c + ("*" if h else "") for c, h in hops)) if hops else ""
    head = (f"{ts} {direction} Fm {p['src']} To {p['dest']}{via} "
            f"<{control_text(p['control'], p['command'])}>" + (f"  {note}" if note else ""))
    lines = [(head, direction)]
    if p["info"]:
        for ln in printable(p["info"]).split("\n"):
            lines.append(("    " + ln, "info"))
    return lines


class Monitor:
    def __init__(self):
        self._lock = threading.Lock()
        self.lines = deque(maxlen=MAX_LINES)     # (seq, text, kind)
        self.seq = 0
        self.heard = {}                          # call -> dict
        self.enabled = True

    def add(self, direction: str, frames, snr=None, mode: str = "", when=None):
        if not self.enabled:
            return
        note = " ".join(x for x in ((f"S/N {snr:+.0f} dB" if snr is not None else ""), mode) if x)
        now = when or time.time()
        with self._lock:
            for f in frames:
                for text, kind in format_frame(f, direction, note, now):
                    self.seq += 1
                    self.lines.append((self.seq, text, kind))
                if direction == "RX":
                    self._heard(f, snr, mode, now)

    def note(self, text: str, kind: str = "sys"):
        with self._lock:
            self.seq += 1
            self.lines.append((self.seq, time.strftime("%H:%M:%S ") + text, kind))

    def _heard(self, frame: bytes, snr, mode, now):
        p = A.parse(frame)
        if not p:
            return
        hops = _hops(frame)
        src = p["src"]
        e = self.heard.get(src)
        if e is None:
            e = self.heard[src] = {"call": src, "first": now, "frames": 0, "best": None}
        e["last"] = now
        e["frames"] += 1
        e["to"] = p["dest"]
        e["via"] = ",".join(c for c, h in hops) if hops else ""
        if snr is not None:
            e["snr"] = snr
            e["best"] = snr if e["best"] is None else max(e["best"], snr)
        if mode:
            e["mode"] = mode
        # a digipeater that repeated it was heard too
        for c, h in hops:
            if h:
                d = self.heard.setdefault(c, {"call": c, "first": now, "frames": 0, "best": None})
                d["last"] = now
                d["digi"] = True

    def since(self, seq: int):
        with self._lock:
            return [l for l in self.lines if l[0] > seq]

    def mheard(self):
        with self._lock:
            return sorted(self.heard.values(), key=lambda e: e.get("last", 0), reverse=True)

    def clear_heard(self):
        with self._lock:
            self.heard.clear()
