"""Packet radio in SARA FM (v0.9.255): AX.25 at 1200 and 2400 baud on
KISS TCP ports, for Winlink Express (Packet), BPQ32 / LinBPQ and any other
KISS program -- in place of UZ7HO SoundModem on a volunteer's station.

* 1200 baud: Bell 202 AFSK, the packet everyone speaks: UZ7HO 1200, every
  radio with a built-in TNC (the ones a phone reaches over Bluetooth), the
  PAREDN gateways' packet ports.
* 2400 baud: UZ7HO SoundModem's "AFSK AX.25 2400bd" -- two tones 1805 Hz
  apart around UZ7HO's centre frequency (PAREDN: 1700 Hz).

Receive: the Direwolf that APRS already runs (aprs_engine.AprsStation)
decodes both speeds from the radio audio SARA FM reads; every frame comes
here and goes to the programs connected to that speed's port.

Transmit: frames from those programs are sent by SARA FM itself, with its
own PTT, TX level and the radio lock VerityRF shares: never inside a VARA
or SARA session, never over a busy channel. Frames that arrive together (an
AX.25 window) go out in one key-up, as a TNC sends them.

The connected-mode protocol itself (connect, I-frames, acks, retries) is the
KISS program's: SARA FM is the modem, as UZ7HO is.

KISS has no password, so the ports listen on this computer only unless
"allow other computers" is ticked.
"""
from __future__ import annotations

import json
import os
import random
import socket
import threading
import time

import aprs_afsk as afsk
from bpq_bridge import hold_port_exclusively

DEFAULTS = {
    "enabled": False,
    "port_1200": 8101,          # next to UZ7HO's usual 8100
    "use_2400": True,
    "port_2400": 8102,
    "centre_2400": 1700,        # UZ7HO's centre box for the 2400 port
    "tx_level_db": 6.0,         # like APRS: AFSK has no peaks, so louder than SARA's level
    "remote": False,            # listen on other computers' connections too
}
LEVEL_DB = (-20.0, 12.0)
CENTRE_HZ = (1100, 2300)        # tones stay within 200..3200 Hz
GATHER_S = 0.08                 # frames arriving this close together go out together
MAX_BATCH = 7                   # an AX.25 window
ECHO_S = 4.0                    # our own frame decoded back: not handed to the program
MONITOR_MAX = 60
SPEEDS = (1200, 2400)


def describe(frame: bytes) -> str:
    """'DW1IRF>K6IRF-10 SABM' style, for the monitor."""
    try:
        n, i = 0, 0
        calls = []
        while i + 7 <= len(frame):
            c, h, last = afsk.decode_address(frame[i:i + 7])
            calls.append(c + ("*" if (n >= 2 and h) else ""))
            i += 7
            n += 1
            if last:
                break
        if len(calls) < 2 or i >= len(frame):
            return frame[:20].hex()
        ctl = frame[i]
        if ctl & 1 == 0:
            kind = f"I{(ctl >> 1) & 7}{(ctl >> 5) & 7}"
            info = frame[i + 2:]
        elif ctl & 3 == 1:
            kind = {0x01: "RR", 0x05: "RNR", 0x09: "REJ"}.get(ctl & 0x0F, "S") + str((ctl >> 5) & 7)
            info = b""
        else:
            base = ctl & ~0x10
            kind = {0x2F: "SABM", 0x6F: "SABME", 0x43: "DISC", 0x63: "UA", 0x0F: "DM",
                    0x87: "FRMR", 0x03: "UI", 0xAF: "XID", 0xE3: "TEST"}.get(base, f"U{ctl:02X}")
            info = frame[i + 2:] if base == 0x03 else b""
        head = f"{calls[1]}>{calls[0]}" + (("," + ",".join(calls[2:])) if len(calls) > 2 else "")
        txt = ""
        if info:
            t = info[:40].decode("latin-1")
            txt = " " + "".join(ch if 32 <= ord(ch) < 127 else "." for ch in t)
        return f"{head} {kind}{txt}"
    except Exception:
        return frame[:20].hex()


class _Port:
    """One speed: a TCP server and its connected programs."""

    def __init__(self, owner, baud: int):
        self.owner, self.baud = owner, baud
        self.server = None
        self.clients = []           # (socket, KissReader)
        # v0.9.258: the KISS port each program talks on. BPQ32's CHANNEL=B
        # sends (and expects back) KISS port 1 -- UZ7HO's channel B -- so a
        # frame heard goes back to each program on the port it uses.
        self.kport = {}             # socket -> KISS port number
        self.lock = threading.Lock()
        self.queue = []             # frames waiting to go out
        self.event = threading.Event()
        self.rx = self.tx = 0
        self.kiss = {}              # the program's TXDELAY etc. (kept, shown, not needed)
        self.err = ""

    def open(self, port: int, remote: bool) -> str:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # v0.9.257: not SO_REUSEADDR -- on Windows that lets a second program
        # (another SARA FM, UZ7HO) bind the same port without an error, and a
        # Winlink Express connecting lands on either (see bpq_bridge, 0.9.143)
        hold_port_exclusively(s)
        try:
            s.bind(("0.0.0.0" if remote else "127.0.0.1", int(port)))
            s.listen(4)
        except OSError as e:
            s.close()
            self.err = f"port {port} is in use (is UZ7HO or another program on it?)" \
                if getattr(e, "errno", None) in (98, 10048) else str(e)
            return self.err
        s.settimeout(1.0)
        self.server, self.err = s, ""
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._tx_loop, daemon=True).start()
        return ""

    def close(self):
        s, self.server = self.server, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        with self.lock:
            for c, _ in self.clients:
                try:
                    c.close()
                except OSError:
                    pass
            self.clients = []
            self.queue = []
        self.event.set()

    def _accept(self):
        srv = self.server
        while srv is not None and self.server is srv:
            try:
                c, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                self.clients.append((c, afsk.KissReader()))
            self.owner._log(f"Packet {self.baud}: a program connected from {addr[0]}.")
            threading.Thread(target=self._read, args=(c,), daemon=True).start()

    def _read(self, c):
        reader = None
        with self.lock:
            for cc, r in self.clients:
                if cc is c:
                    reader = r
        try:
            c.settimeout(1.0)
            while self.server is not None:
                try:
                    d = c.recv(4096)
                except socket.timeout:
                    continue
                if not d:
                    break
                for kport, cmd, payload in reader.feed_all(d):
                    if cmd in (0, 0x0C, 1, 2, 3, 4, 5):     # BPQ32 sends TXDELAY etc. first
                        self.kport[c] = kport
                    if cmd == 0 and len(payload) >= 15:
                        self.owner._queue(self, payload)
                    elif cmd == 0x0C and len(payload) >= 17:
                        # BPQ's ACKMODE: a 2-byte tag in front; it is sent back
                        # once the frame has gone out on the air
                        self.owner._queue(self, payload[2:], (c, kport, payload[:2]))
                    elif cmd in (1, 2, 3, 4, 5) and payload:
                        self.kiss[{1: "txdelay", 2: "persist", 3: "slottime",
                                   4: "txtail", 5: "fullduplex"}[cmd]] = payload[0]
        except OSError:
            pass
        finally:
            with self.lock:
                self.clients = [(cc, r) for cc, r in self.clients if cc is not c]
                self.kport.pop(c, None)
            try:
                c.close()
            except OSError:
                pass
            if self.server is not None:
                self.owner._log(f"Packet {self.baud}: a program disconnected.")

    def deliver(self, frame: bytes):
        with self.lock:
            clients = [(c, self.kport.get(c, 0)) for c, _ in self.clients]
        for c, kp in clients:
            try:
                c.sendall(afsk.kiss_wrap(frame, kp))
            except OSError:
                pass

    def _tx_loop(self):
        while self.server is not None:
            self.event.wait(1.0)
            self.event.clear()
            while self.server is not None:
                with self.lock:
                    if not self.queue:
                        break
                time.sleep(GATHER_S)            # let the rest of a window arrive
                with self.lock:
                    batch, self.queue = self.queue[:MAX_BATCH], self.queue[MAX_BATCH:]
                if batch:
                    self.owner._send(self, batch)

    def ack(self, tag):
        c, kport, ident = tag
        data = bytes([afsk.FEND, ((kport & 0x0F) << 4) | 0x0C]) + ident + bytes([afsk.FEND])
        try:
            c.sendall(data)
        except OSError:
            pass


class PacketPorts:
    def __init__(self, folder: str, log, transmit, decoder=None, now=time.time):
        """transmit(make_audio, busy_ok=True) -> bool sends the way SARA FM sends
        (AudioEngine.transmit_audio). decoder: the AprsStation whose Direwolf
        decodes the radio audio."""
        self.folder, self._log, self._transmit, self._now = folder, log, transmit, now
        self.path = os.path.join(folder, "packet.json")
        self.cfg = dict(DEFAULTS)
        self.ports = {b: _Port(self, b) for b in SPEEDS}
        self.monitor = []           # (t, "RX"/"TX", baud, text)
        self._sent = []             # (t, frame) for the echo check
        self._lock = threading.Lock()
        self.decoder = decoder
        if decoder is not None:
            decoder.packet = self
        self.load()

    # ── settings ──
    def load(self):
        self._ports_saved = False
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            self._ports_saved = "port_1200" in d
            for k in DEFAULTS:
                if k in d:
                    self.cfg[k] = d[k]
        except (OSError, ValueError):
            pass

    def save(self):
        if not self._ports_saved:          # role defaults stay defaults until chosen
            keep = {k: v for k, v in self.cfg.items() if k not in ("port_1200", "port_2400")}
        else:
            keep = self.cfg
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(keep, fh, indent=1)
            os.replace(tmp, self.path)
        except OSError as e:
            self._log(f"Packet: settings not saved ({e}).")

    def set(self, **kw) -> str:
        new = dict(self.cfg)
        for k, v in kw.items():
            if k in DEFAULTS:
                new[k] = v
        def flag(v):
            return v not in (False, "false", "0", 0, "off", "", None)
        new["enabled"], new["use_2400"], new["remote"] = flag(new["enabled"]), flag(new["use_2400"]), flag(new["remote"])
        try:
            for k in ("port_1200", "port_2400"):
                new[k] = int(new[k])
                if not 1024 <= new[k] <= 65535:
                    return f"{k.replace('_', ' ')}: 1024 to 65535"
        except (TypeError, ValueError):
            return "ports: numbers like 8101"
        if new["use_2400"] and new["port_1200"] == new["port_2400"]:
            return "the 1200 and 2400 ports must be different"
        try:
            new["centre_2400"] = int(round(float(new["centre_2400"])))
        except (TypeError, ValueError):
            return "2400 centre: Hz, e.g. 1700"
        if not CENTRE_HZ[0] <= new["centre_2400"] <= CENTRE_HZ[1]:
            return f"2400 centre: {CENTRE_HZ[0]} to {CENTRE_HZ[1]} Hz"
        try:
            new["tx_level_db"] = max(LEVEL_DB[0], min(LEVEL_DB[1], float(new["tx_level_db"])))
        except (TypeError, ValueError):
            return "packet TX level: dB, -20 to +12"
        reopen = any(new[k] != self.cfg[k] for k in ("port_1200", "port_2400", "use_2400", "remote"))
        if "port_1200" in kw or "port_2400" in kw:
            self._ports_saved = True
        self.cfg = new
        self.save()
        if self.listening() and reopen:
            self.stop()
            self.start()
        return ""

    def use_ports(self, p1200: int, p2400: int) -> bool:
        """v0.9.258: a gateway's packet ports are the ones its BPQ32 already
        uses for UZ7HO (8100 / 8200, the second radio's 8500 / 8600) --
        until the operator saves ports of his own."""
        if self._ports_saved:
            return False
        self.cfg["port_1200"], self.cfg["port_2400"] = int(p1200), int(p2400)
        return True

    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled"))

    def centre_2400(self):
        """What Direwolf needs: the 2400 centre, or None (2400 off)."""
        if self.enabled() and self.cfg.get("use_2400"):
            return float(self.cfg["centre_2400"])
        return None

    # ── ports ──
    def listening(self) -> bool:
        return any(p.server is not None for p in self.ports.values())

    def start(self) -> str:
        """Open the KISS ports. Returns '' or what went wrong."""
        errs = []
        remote = bool(self.cfg.get("remote"))
        for b in SPEEDS:
            p = self.ports[b]
            if p.server is not None:
                continue
            if b == 2400 and not self.cfg.get("use_2400"):
                continue
            port = int(self.cfg[f"port_{b}"])
            e = p.open(port, remote)
            if e:
                errs.append(f"{b}: {e}")
            else:
                self._log(f"Packet {b}: KISS TCP port {port} open"
                          + (" (other computers allowed)." if remote else " (this computer only)."))
        return "; ".join(errs)

    def stop(self):
        for p in self.ports.values():
            p.close()

    # ── receive (from Direwolf) ──
    def on_frame(self, port: int, frame: bytes):
        baud = 1200 if port == 0 else 2400
        p = self.ports.get(baud)
        if p is None or p.server is None:
            return
        now = self._now()
        with self._lock:
            self._sent = [(t, f) for t, f in self._sent if now - t < ECHO_S]
            if any(f == frame for _, f in self._sent):
                return
        p.rx += 1
        self._note("RX", baud, frame)
        p.deliver(frame)

    # ── transmit ──
    def _queue(self, p: _Port, frame: bytes, ack=None):
        with p.lock:
            p.queue.append((frame, ack))
        p.event.set()

    def make_audio(self, frames, baud: int):
        k = 10 ** (float(self.cfg.get("tx_level_db", 6.0)) / 20.0)
        centre = float(self.cfg.get("centre_2400", 1700))

        def make(lead_ms, amp, tail_ms=150.0):
            tail_flags = max(3, int(round(float(tail_ms) / 1000.0 * baud / 8)))
            return afsk.modulate_frames(frames, lead_ms=max(150.0, lead_ms), tail_flags=tail_flags,
                                        amplitude=min(0.95, amp * k), baud=baud, centre_hz=centre)
        return make

    def _send(self, p: _Port, batch):
        frames = [f for f, _ in batch]
        try:
            ok = bool(self._transmit(self.make_audio(frames, p.baud)))
        except Exception as e:
            self._log(f"Packet {p.baud}: not sent -- {e}")
            ok = False
        if not ok:
            # the program's own AX.25 retries send it again
            why = getattr(self, "why_not", "") or "the channel or the radio was busy"
            self._log(f"Packet {p.baud}: {len(frames)} frame(s) not sent -- {why}.")
            return
        now = self._now()
        with self._lock:
            self._sent += [(now, f) for f in frames]
        for f, ack in batch:
            p.tx += 1
            self._note("TX", p.baud, f)
            if ack is not None:
                p.ack(ack)

    def _note(self, d: str, baud: int, frame: bytes):
        text = describe(frame)
        with self._lock:
            self.monitor.append((self._now(), d, baud, text))
            del self.monitor[:-MONITOR_MAX]

    # ── for the pages ──
    def snapshot(self) -> dict:
        now = self._now()
        ports = {}
        for b, p in self.ports.items():
            ports[str(b)] = {"open": p.server is not None, "clients": len(p.clients),
                             "rx": p.rx, "tx": p.tx, "err": p.err,
                             "port": int(self.cfg[f"port_{b}"])}
        with self._lock:
            mon = [{"ago": int(now - t), "dir": d, "baud": b, "text": x} for t, d, b, x in self.monitor[-30:]]
        dec = self.decoder
        return {"cfg": dict(self.cfg), "ports": ports, "monitor": mon[::-1],
                "decoder": bool(dec is not None and dec.running())}
