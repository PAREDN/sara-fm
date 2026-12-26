"""APRS on SARA FM's own radio (v0.9.248): AX.25 UI frames and the 1200-baud
AFSK signal that carries them.

Receive is Direwolf's job (aprs_engine.py feeds it the radio audio SARA FM
already reads). Transmit is done here, by SARA FM, so a beacon or a message
uses SARA FM's own PTT, TX level and the radio lock it shares with VerityRF:
it never keys over a Winlink session, and nothing else has to open the
sound card -- on the Pi only one program can.

Making the signal is the easy half of a packet modem:

  AX.25 UI frame  ->  + FCS (CRC-16/X.25)  ->  HDLC bit stuffing between
  0x7E flags  ->  NRZI (a 0 bit changes tone, a 1 keeps it)  ->  Bell 202
  AFSK, 1200 baud, mark 1200 Hz / space 2200 Hz, phase-continuous.

Also here: parsing an AX.25 frame back into its parts (for what Direwolf
hands over on its KISS port) and KISS framing.
"""
from __future__ import annotations

import numpy as np

SAMPLE_RATE = 48000
BAUD = 1200
MARK_HZ = 1200.0
SPACE_HZ = 2200.0
FLAG = 0x7E

# KISS (what Direwolf's KISS port speaks)
FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD


# ── AX.25 addresses and frames ──────────────────────────────────────────
def split_call(call: str):
    """'DW3IRF-7' -> ('DW3IRF', 7). Raises ValueError for anything AX.25 can't carry."""
    c = str(call).strip().upper()
    base, _, ssid = c.partition("-")
    if not base or len(base) > 6 or not base.isalnum():
        raise ValueError(f"not an AX.25 callsign: {call!r}")
    n = int(ssid) if ssid else 0
    if not 0 <= n <= 15:
        raise ValueError(f"SSID out of range in {call!r}")
    return base, n


def encode_address(call: str, last: bool, h_bit: bool = False, command: bool = False) -> bytes:
    base, ssid = split_call(call.rstrip("*"))
    out = bytes((ord(ch) << 1) for ch in base.ljust(6))
    b = 0x60 | (ssid << 1)
    if h_bit or command:
        b |= 0x80
    if last:
        b |= 0x01
    return out + bytes([b])


def decode_address(b: bytes):
    """7 address bytes -> (call, h_bit, last)."""
    base = "".join(chr(x >> 1) for x in b[:6]).strip()
    ssid = (b[6] >> 1) & 0x0F
    call = base + (f"-{ssid}" if ssid else "")
    return call, bool(b[6] & 0x80), bool(b[6] & 0x01)


def ui_frame(src: str, dest: str, path, info) -> bytes:
    """An AX.25 UI frame (no FCS): dest, src, digipeater path, 0x03 0xF0, info."""
    path = [p for p in (path or []) if p]
    if len(path) > 8:
        raise ValueError("at most 8 digipeaters")
    if isinstance(info, str):
        info = info.encode("latin-1", errors="replace")
    out = encode_address(dest, last=False, command=True)
    out += encode_address(src, last=not path)
    for i, p in enumerate(path):
        out += encode_address(p, last=i == len(path) - 1, h_bit=p.endswith("*"))
    return out + b"\x03\xf0" + bytes(info)


def parse_frame(frame: bytes):
    """AX.25 frame (no FCS) -> dict(src, dest, path, info) for UI frames, or None."""
    if len(frame) < 16:
        return None
    addrs, i = [], 0
    while i + 7 <= len(frame):
        call, h, last = decode_address(frame[i:i + 7])
        addrs.append((call, h))
        i += 7
        if last:
            break
    else:
        return None
    if len(addrs) < 2 or len(addrs) > 10 or i + 2 > len(frame):
        return None
    if frame[i] & 0xEF != 0x03 or frame[i + 1] != 0xF0:     # UI, no layer 3
        return None
    return {"dest": addrs[0][0], "src": addrs[1][0],
            "path": [c + ("*" if h else "") for c, h in addrs[2:]],
            "info": frame[i + 2:]}


def fcs(data: bytes) -> int:
    """CRC-16/X.25, as AX.25 sends it (low byte first)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def with_fcs(frame: bytes) -> bytes:
    c = fcs(frame)
    return frame + bytes([c & 0xFF, c >> 8])


# ── HDLC, NRZI and AFSK ─────────────────────────────────────────────────
def _byte_bits(b: int):
    return [(b >> k) & 1 for k in range(8)]          # LSB first, as AX.25 sends


def hdlc_bits(frame_with_fcs: bytes, lead_flags: int, tail_flags: int = 2):
    bits = []
    for _ in range(lead_flags):
        bits += _byte_bits(FLAG)
    ones = 0
    for byte in frame_with_fcs:
        for bit in _byte_bits(byte):
            bits.append(bit)
            if bit:
                ones += 1
                if ones == 5:               # stuff a 0 after five 1s
                    bits.append(0)
                    ones = 0
            else:
                ones = 0
    for _ in range(tail_flags):
        bits += _byte_bits(FLAG)
    return bits


def nrzi(bits, start_mark: bool = True):
    """0 = change tone, 1 = keep it. Returns tones as True (mark) / False (space)."""
    tone, out = start_mark, []
    for b in bits:
        if not b:
            tone = not tone
        out.append(tone)
    return out


def afsk(tones, sample_rate: int = SAMPLE_RATE, amplitude: float = 0.5) -> np.ndarray:
    """Phase-continuous Bell 202 AFSK. Symbol edges follow the exact 1200-baud
    clock (40 samples a bit at 48 kHz)."""
    n_total = int(round(len(tones) * sample_rate / BAUD))
    freq = np.empty(n_total, dtype=np.float64)
    for k, t in enumerate(tones):
        a = int(round(k * sample_rate / BAUD))
        b = int(round((k + 1) * sample_rate / BAUD))
        freq[a:b] = MARK_HZ if t else SPACE_HZ
    phase = 2 * np.pi * np.cumsum(freq) / sample_rate
    return (amplitude * np.sin(phase)).astype(np.float32)


def modulate(frame: bytes, lead_ms: float = 300.0, tail_flags: int = 3,
             sample_rate: int = SAMPLE_RATE, amplitude: float = 0.5) -> np.ndarray:
    """One AX.25 frame (no FCS) -> audio, with lead_ms of flags in front so the
    far receiver locks on (and the transmitter has keyed up) before the data."""
    lead_flags = max(4, int(round(lead_ms / 1000.0 * BAUD / 8)))
    bits = hdlc_bits(with_fcs(frame), lead_flags, tail_flags)
    return afsk(nrzi(bits), sample_rate, amplitude)


# ── KISS ────────────────────────────────────────────────────────────────
def kiss_wrap(frame: bytes, port: int = 0) -> bytes:
    body = bytearray([(port & 0x0F) << 4])
    for b in frame:
        if b == FEND:
            body += bytes([FESC, TFEND])
        elif b == FESC:
            body += bytes([FESC, TFESC])
        else:
            body.append(b)
    return bytes([FEND]) + bytes(body) + bytes([FEND])


class KissReader:
    """Feed it bytes from a KISS TCP port; it returns the data frames found."""

    def __init__(self):
        self._buf = bytearray()
        self._in = False

    def feed(self, data: bytes):
        out = []
        for b in data:
            if b == FEND:
                if self._in and len(self._buf) > 1:
                    if self._buf[0] & 0x0F == 0:            # data frame
                        out.append(bytes(self._buf[1:]))
                self._buf.clear()
                self._in = True
                continue
            if not self._in:
                continue
            self._buf.append(b)
        # undo the escapes on what was found
        return [_unescape(f) for f in out]


def _unescape(f: bytes) -> bytes:
    out, esc = bytearray(), False
    for b in f:
        if esc:
            out.append(FEND if b == TFEND else FESC if b == TFESC else b)
            esc = False
        elif b == FESC:
            esc = True
        else:
            out.append(b)
    return bytes(out)
