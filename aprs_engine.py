"""APRS for SARA FM volunteers (v0.9.248).

PAREDN runs its own APRS network on the same frequency and radio as its
Winlink gateways, so a volunteer station can hear APRS on the very audio
SARA FM already listens to. This replaces UZ7HO + PinPoint on a volunteer's
PC or Pi:

* Receive -- Direwolf, started by SARA FM, decodes every 1200-baud packet on
  the channel. It never opens the sound card: SARA FM hands it the radio
  audio it already reads, over UDP on this machine only (on the Pi only one
  program can open the RA-Board). Decoded frames come back on Direwolf's
  KISS port, also on this machine only.
* Transmit -- SARA FM itself (aprs_afsk.py), with its own PTT, TX level and
  the radio lock it shares with VerityRF, only when the channel is clear.
* Messages -- to and from any station, the DX1PRD-1 bot included: numbered,
  acknowledged, retried until the ack comes (or given up after a few tries).
* Position beacon -- a fixed position, sent every interval if switched on.
* Stations heard -- call, last heard, where (position, distance, bearing),
  the path, the comment.

Off until the volunteer switches it on. Settings in aprs.json, next to SARA
FM's own settings.
"""
from __future__ import annotations

import json
import math
import os
import random
import shutil
import socket
import subprocess
import sys
import threading
import time

import numpy as np

import aprs_afsk as afsk

TOCALL = "APZSFM"            # APZ = experimental software; SARA FM
DEFAULTS = {
    "enabled": False,
    "callsign": "",          # e.g. DW3IRF-7; empty = the station's callsign
    "path": "WIDE1-1",
    "beacon": False,
    "lat": None, "lon": None,
    "symbol": "/-",          # table + code: / - is a house
    "comment": "PAREDN SARA FM",
    "interval_min": 30,
    "tx_level_db": 6.0,
    "sounds": True,          # v0.9.252: a beep when heard back, acked, or a message comes in
    "map_icons": True,       # v0.9.253: APRS symbols on the map (False: dots)      # v0.9.250: APRS level from SARA FM's TX level (louder: AFSK has no peaks)
    "udp_port": 8725,        # SARA FM -> Direwolf audio (this machine only)
    "kiss_port": 8726,       # Direwolf -> SARA FM decoded frames
}
MIN_INTERVAL_MIN = 10        # a shared Winlink channel: no 1-minute beacons
MAX_TEXT = 67                # APRS message text
RETRY_S = (15, 30, 60, 120) # message retries until an ack comes (then given up); v0.9.250: 15 s first
                             # -- DX1FLR's igate acks within 2-3 s once it hears a packet
RESEND_S = 10.0              # an ack or beacon the channel never let out: tried again
RESEND_MAX = 3
LEVEL_DB = (-20.0, 12.0)
DUP_WINDOW_S = 1800.0        # the same numbered message again (digipeated copies)
HEARD_MAX = 200
MSG_MAX = 300
UDP_CHUNK = 960              # samples a datagram: Direwolf reads at most 2000 bytes


# ── APRS parsing ───────────────────────────────────────────────────────
def _ddmm(s: str, hemi: str, deg_digits: int):
    s = s.replace(" ", "0")
    v = int(s[:deg_digits]) + float(s[deg_digits:]) / 60.0
    return -v if hemi in "SW" else v


def parse_position(info: bytes, dest: str = ""):
    """(lat, lon, symbol, comment) from an APRS position report, or None.
    Uncompressed (! = / @), compressed, and Mic-E."""
    try:
        t = info.decode("latin-1")
    except Exception:
        return None
    if not t:
        return None
    dti = t[0]
    if dti in "`'" and len(t) >= 9 and len(dest) >= 6:
        return _mic_e(t, dest)
    if dti in "/@":
        t = t[8:]                    # 7-character timestamp after the type
        dti = "!"
    elif dti in "!=":
        t = t[1:]
    else:
        return None
    if len(t) >= 19 and t[0].isdigit():                       # uncompressed
        try:
            lat = _ddmm(t[0:7], t[7], 2)
            lon = _ddmm(t[9:17], t[17], 3)
        except ValueError:
            return None
        return lat, lon, t[8] + t[18], t[19:].strip()
    if len(t) >= 13:                                          # compressed
        try:
            y = sum((ord(c) - 33) * 91 ** (3 - i) for i, c in enumerate(t[1:5]))
            x = sum((ord(c) - 33) * 91 ** (3 - i) for i, c in enumerate(t[5:9]))
        except Exception:
            return None
        lat = 90 - y / 380926.0
        lon = -180 + x / 190463.0
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon, t[0] + t[9], t[13:].strip()
    return None


def _mic_e(t: str, dest: str):
    d = dest.split("-")[0].ljust(6)[:6]
    digits, north, west, off100 = "", True, False, False
    for i, c in enumerate(d):
        if c.isdigit():
            digits += c
        elif "A" <= c <= "J":
            digits += str(ord(c) - ord("A"))
        elif "P" <= c <= "Y":
            digits += str(ord(c) - ord("P"))
        elif c in "KLZ":
            digits += "0"
        else:
            return None
        custom = "P" <= c <= "Z"
        if i == 3:
            north = custom
        if i == 4:
            off100 = custom
        if i == 5:
            west = custom
    lat = int(digits[0:2]) + float(digits[2:4] + "." + digits[4:6]) / 60.0
    if not north:
        lat = -lat
    deg = ord(t[1]) - 28 + (100 if off100 else 0)
    if 180 <= deg <= 189:
        deg -= 80
    elif 190 <= deg <= 199:
        deg -= 190
    mins = ord(t[2]) - 28
    if mins >= 60:
        mins -= 60
    hund = ord(t[3]) - 28
    lon = deg + (mins + hund / 100.0) / 60.0
    if west:
        lon = -lon
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    sym = t[8] + t[7] if len(t) > 8 else "//"
    return lat, lon, sym, t[9:].strip()


def parse_message(info: bytes):
    """(addressee, text, msgno) for an APRS message, or None. An ack is
    ("CALL", "ackNN", None); text keeps it, so the caller can tell."""
    try:
        t = info.decode("latin-1")
    except Exception:
        return None
    if len(t) < 11 or t[0] != ":" or t[10] != ":":
        return None
    to = t[1:10].strip().upper()
    body = t[11:]
    num = None
    if "{" in body and not body.startswith(("ack", "rej")):
        body, _, num = body.rpartition("{")
        num = num.split("}")[0].strip()[:5] or None
    return to, body.rstrip("\r\n"), num


def fmt_position(lat: float, lon: float, symbol: str, comment: str) -> str:
    """'=' position (this station takes messages), uncompressed."""
    la, lo = abs(lat), abs(lon)
    lat_s = f"{int(la):02d}{(la - int(la)) * 60:05.2f}{'N' if lat >= 0 else 'S'}"
    lon_s = f"{int(lo):03d}{(lo - int(lo)) * 60:05.2f}{'E' if lon >= 0 else 'W'}"
    sym = (symbol or "/-") + "-"
    return f"={lat_s}{sym[0]}{lon_s}{sym[1]}{comment[:43]}"


def fmt_message(to: str, text: str, num: str | None = None) -> str:
    out = f":{to.upper()[:9]:<9}:{text[:MAX_TEXT]}"
    return out + (f"{{{num}" if num else "")


def distance_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def third_party(info: bytes):
    """'}SRC>DEST,PATH:info' -- a packet an igate brought from the internet
    (the DX1PRD-1 bot's acks and replies come this way, through DX1FLR-7).
    Returns (src, dest, path list, inner info) or None. Nested ones too."""
    for _ in range(3):
        if not info.startswith(b"}"):
            return None
        head, sep, inner = info[1:].partition(b":")
        if not sep or b">" not in head:
            return None
        try:
            h = head.decode("latin-1")
        except Exception:
            return None
        src, _, rest = h.partition(">")
        parts = rest.split(",")
        out = (src.strip().upper(), parts[0].strip().upper(), [x.strip() for x in parts[1:] if x.strip()], inner)
        if not inner.startswith(b"}"):
            return out
        info = inner
    return None


def same_station(a: str, b: str) -> bool:
    return a.upper().rstrip("*") == b.upper().rstrip("*")


# ── APRS symbols (v0.9.253) ─────────────────────────────────────────────
# The aprs.fi symbol set (github.com/hessu/aprs-symbols), 24 px sprites, 16
# across: sheet 0 the primary table "/", sheet 1 the secondary table "\",
# sheet 2 the overlay characters (a digit or letter in the table position).
SYMBOL_FILES = ("aprs-symbols-24-0.png", "aprs-symbols-24-1.png", "aprs-symbols-24-2.png",
                "aprs-symbols-24-0@2x.png", "aprs-symbols-24-1@2x.png", "aprs-symbols-24-2@2x.png")


def symbols_dir() -> str:
    base = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "aprs_symbols")


def symbol_cell(symbol: str):
    """'/-' -> (sheet, row, col, overlay) where overlay is (row, col) on sheet
    2 or None. None for anything that isn't a symbol."""
    if not symbol or len(symbol) < 2:
        return None
    table, code = symbol[0], symbol[1]
    i = ord(code) - 33
    if not 0 <= i < 94:
        return None
    sheet, overlay = (0, None) if table == "/" else (1, None)
    if table not in "/\\":
        j = ord(table) - 33
        if not (table.isdigit() or "A" <= table <= "Z") or not 0 <= j < 94:
            return None
        overlay = divmod(j, 16)
    row, col = divmod(i, 16)
    return sheet, row, col, overlay


# ── Direwolf ───────────────────────────────────────────────────────────
def find_direwolf(app_dir: str) -> str:
    """Bundled on Windows (direwolf\\direwolf.exe next to SARA FM); on the Pi,
    Raspberry Pi OS's own package (sudo apt install direwolf)."""
    for p in (os.path.join(app_dir, "direwolf", "direwolf.exe"),
              os.path.join(app_dir, "direwolf", "direwolf")):
        if os.path.isfile(p):
            return p
    return shutil.which("direwolf") or ""


def _port_free(port: int, kind) -> bool:
    s = socket.socket(socket.AF_INET, kind)
    try:
        s.bind(("0.0.0.0", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def free_direwolf_ports(udp: int, kiss: int, tries: int = 10, step: int = 10):
    """(udp, kiss): the given pair if both are free, else the next pair up
    (+10 each time) that is. Direwolf takes ports up to 49151 only."""
    for i in range(tries):
        u, k = udp + i * step, kiss + i * step
        if k > 49151:
            break
        if _port_free(u, socket.SOCK_DGRAM) and _port_free(k, socket.SOCK_STREAM):
            return u, k
    return udp, kiss


def direwolf_conf(udp_port: int, kiss_port: int, sample_rate: int = 48000,
                  centre_2400: float | None = None) -> str:
    # Receive only. Output "null": Direwolf insists on naming an output
    # device, but never sends -- SARA FM transmits. On Windows an unknown
    # name falls back to the default output, opened and never used.
    # v0.9.255: with packet 2400 on, a second channel decodes UZ7HO's
    # "AFSK AX.25 2400bd" from the same audio (SARA FM sends it as stereo,
    # the same samples on both sides); its frames come back on KISS port 1.
    lines = ["# Written by SARA FM -- changes here are replaced at the next start.",
             f"ADEVICE udp:{udp_port} null",
             f"ARATE {sample_rate}",
             f"ACHANNELS {2 if centre_2400 else 1}",
             "CHANNEL 0",
             "MYCALL NOCALL",
             "MODEM 1200"]
    if centre_2400:
        lo, hi = afsk.tones_for(2400, float(centre_2400))
        lines += ["CHANNEL 1", "MYCALL NOCALL", f"MODEM 2400 {int(round(lo))}:{int(round(hi))}"]
    lines += ["AGWPORT 0", f"KISSPORT {kiss_port}", ""]
    return "\n".join(lines)


class AprsStation:
    def __init__(self, folder: str, app_dir: str, log, station_call, transmit, now=time.time):
        """transmit(make_audio) -> bool sends audio the way SARA FM sends (see
        AudioEngine.transmit_audio). station_call() gives SARA FM's callsign."""
        self.folder, self.app_dir = folder, app_dir
        self._log, self._station_call, self._transmit, self._now = log, station_call, transmit, now
        self.path = os.path.join(folder, "aprs.json")
        self.cfg = dict(DEFAULTS)
        self.msgs = []                # {"dir","peer","text","num","t","state","tries","next"}
        self.heard = {}               # call -> dict
        self._seen = {}               # (src, num) -> t (duplicate copies)
        self._num = random.randint(1, 900)
        self._lock = threading.RLock()
        self._proc = None
        self._udp = None
        self._stop = threading.Event()
        self._threads = []
        self._tx_q = []
        self._later = []              # v0.9.250: (when, info, why) acks/beacons to try again
        self._tx_event = threading.Event()
        self.status = "off"
        self.unread = 0
        self.events = {"digi": 0, "ack": 0, "msg": 0}   # v0.9.252: counted for the sounds
        # v0.9.255: packet radio (packet_kiss.PacketPorts) shares this Direwolf:
        # it gets every frame decoded, and asks for the 2400 channel
        self.packet = None
        self._dw_centre = None
        self.next_beacon = 0.0
        self.load()

    # ── settings ──
    def load(self):
        try:
            with open(self.path) as fh:
                st = json.load(fh)
            if isinstance(st, dict):
                self.cfg.update({k: st[k] for k in DEFAULTS if k in st})
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self.cfg, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError as e:
            self._log(f"APRS: could not save {self.path}: {e}")

    def mycall(self) -> str:
        c = str(self.cfg.get("callsign") or "").strip().upper()
        if not c:
            c = str(self._station_call() or "").strip().upper()
        return c

    def set(self, **kw) -> str:
        """Change settings; returns '' or what was wrong."""
        with self._lock:
            new = dict(self.cfg)
            for k, v in kw.items():
                if k not in DEFAULTS:
                    continue
                new[k] = v
            if new.get("callsign"):
                try:
                    afsk.split_call(new["callsign"])
                except ValueError as e:
                    return str(e)
                new["callsign"] = str(new["callsign"]).strip().upper()
            try:
                for p in str(new.get("path") or "").split(","):
                    if p.strip():
                        afsk.split_call(p.strip())
            except ValueError:
                return "path: digipeaters like WIDE1-1 or WIDE1-1,WIDE2-1"
            for k in ("lat", "lon"):
                if new.get(k) in ("", None):
                    new[k] = None
                else:
                    try:
                        new[k] = float(new[k])
                    except (TypeError, ValueError):
                        return f"{k}: a number in degrees (e.g. 14.6901)"
            if new["lat"] is not None and not -90 <= new["lat"] <= 90:
                return "lat: -90 to 90"
            if new["lon"] is not None and not -180 <= new["lon"] <= 180:
                return "lon: -180 to 180"
            try:
                new["interval_min"] = max(MIN_INTERVAL_MIN, int(new["interval_min"]))
            except (TypeError, ValueError):
                return "interval: minutes"
            try:
                new["tx_level_db"] = max(LEVEL_DB[0], min(LEVEL_DB[1], float(new.get("tx_level_db", 6.0))))
            except (TypeError, ValueError):
                return "APRS TX level: dB, -20 to +12"
            sym = str(new.get("symbol") or "/-")
            new["symbol"] = (sym + "-")[:2] if len(sym) >= 1 else "/-"
            new["comment"] = str(new.get("comment") or "")[:43]
            new["sounds"] = new.get("sounds") not in (False, "false", "0", 0, "off")
            new["map_icons"] = new.get("map_icons", True) not in (False, "false", "0", 0, "off", "dots")
            was = self.cfg
            self.cfg = new
            self.save()
            if new.get("beacon") and not was.get("beacon"):
                self.next_beacon = self._now() + 15
        return ""

    # ── running ──
    def start(self) -> str:
        """Start Direwolf and the listeners. Returns '' or why not."""
        if self._proc is not None:
            return ""
        if self.cfg.get("enabled") and not self.mycall():
            self.status = "no callsign"
            return "APRS needs a callsign (Setup, or the APRS callsign)."
        exe = find_direwolf(self.app_dir)
        if not exe:
            self.status = "Direwolf not installed"
            hint = ("sudo apt install direwolf" if sys.platform.startswith("linux")
                    else "reinstall SARA FM (Direwolf comes with it)")
            return f"APRS: Direwolf not found -- {hint}."
        work = os.path.join(self.folder, "aprs")
        os.makedirs(work, exist_ok=True)
        # v0.9.259 (DX1PRD): two copies of SARA FM on one PC (VHF and UHF) both
        # gave their Direwolf 8725 / 8726. The second Direwolf could not bind and
        # quit, and both copies sent their radio's audio to the first one -- two
        # radios chopped together, nothing decoded. Take the first free pair.
        u0, k0 = int(self.cfg["udp_port"]), int(self.cfg["kiss_port"])
        u, k = free_direwolf_ports(u0, k0)
        if (u, k) != (u0, k0):
            self._log(f"Direwolf: ports {u0}/{k0} are taken on this PC (another copy of SARA FM's Direwolf?) "
                      f"-- this copy uses {u}/{k}.")
            self.cfg["udp_port"], self.cfg["kiss_port"] = u, k
        conf = os.path.join(work, "direwolf.conf")
        with open(conf, "w") as fh:
            self._dw_centre = self.wanted_centre()
            fh.write(direwolf_conf(int(self.cfg["udp_port"]), int(self.cfg["kiss_port"]),
                                   centre_2400=self._dw_centre))
        logf = open(os.path.join(work, "direwolf.log"), "w")
        flags = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW
        try:
            self._proc = subprocess.Popen([exe, "-t", "0", "-q", "hd", "-c", conf],
                                          cwd=work, stdout=logf, stderr=subprocess.STDOUT,
                                          stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            self.status = "Direwolf did not start"
            return f"APRS: Direwolf did not start: {e}"
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._stop.clear()
        for fn in (self._kiss_loop, self._timer_loop, self._tx_loop):
            th = threading.Thread(target=fn, daemon=True)
            th.start()
            self._threads.append(th)
        self.status = "starting"
        self._dw_started = self._now()
        if self.cfg.get("beacon"):
            self.next_beacon = self._now() + 30
        if self.cfg.get("enabled"):
            self._log(f"APRS: on as {self.mycall()} -- Direwolf decoding the radio audio, "
                      f"SARA FM sending (path {self.cfg['path'] or 'none'}).")
        else:
            self._log("Direwolf decoding the radio audio for packet"
                      + (" 1200 and 2400." if self._dw_centre else " 1200."))
        return ""

    # v0.9.255: Direwolf runs while APRS or packet needs it
    def wanted_centre(self):
        p = self.packet
        try:
            return p.centre_2400() if p is not None else None
        except Exception:
            return None

    def needed(self) -> bool:
        p = self.packet
        return bool(self.cfg.get("enabled")) or bool(p is not None and p.enabled())

    def needs_restart(self) -> bool:
        """Running, but with the wrong channels (2400 switched on/off or moved)."""
        return self.running() and self.wanted_centre() != self._dw_centre

    def stop(self):
        self._stop.set()
        self._tx_event.set()
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        if self._udp is not None:
            try:
                self._udp.close()
            except OSError:
                pass
            self._udp = None
        self._threads = []
        self.status = "off"

    def _start_again(self):
        time.sleep(0.5 + random.random())
        self.stop()
        self.cfg["udp_port"] = int(self.cfg["udp_port"]) + 10
        self.cfg["kiss_port"] = int(self.cfg["kiss_port"]) + 10
        self._log(f"Direwolf quit as it started -- trying again on ports "
                  f"{self.cfg['udp_port']}/{self.cfg['kiss_port']}.")
        err = self.start()
        if err:
            self._log(err)

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def feed(self, samples):
        """Radio audio (float, -1..1) from SARA FM's receive path -> Direwolf."""
        u = self._udp
        if u is None:
            return
        # v0.9.249: Direwolf wants its input louder than SARA FM's own working
        # level ("Audio input level is too low" at -30 dBFS on DW1IRF). A slow
        # gain, held between 1x and 10x, brings the channel noise and signals
        # to about -16 dBFS RMS; peaks are clipped, which AFSK does not mind.
        x = np.asarray(samples, dtype=np.float32)
        self._note_activity(x)
        if len(x):
            rms = float(np.sqrt(np.mean(x * x)))
            self._feed_rms = 0.98 * getattr(self, "_feed_rms", rms) + 0.02 * rms
            g = min(10.0, max(1.0, 0.16 / max(self._feed_rms, 1e-5)))
            x = x * g
        pcm16 = (np.clip(x, -1.0, 1.0) * 32767).astype("<i2")
        step = UDP_CHUNK * 2
        if self._dw_centre:
            # two channels: the same samples on both sides, interleaved
            pcm16 = np.repeat(pcm16, 2)
            step = (UDP_CHUNK // 2) * 4
        pcm = pcm16.tobytes()
        port = int(self.cfg["udp_port"])
        try:
            for i in range(0, len(pcm), step):
                u.sendto(pcm[i:i + step], ("127.0.0.1", port))
        except OSError:
            pass

    # v0.9.250: is another packet on the channel? SARA FM's own carrier sense
    # ("SARA-PP signals only") does not count APRS. Two signs: the audio's
    # power sits in the AFSK tones (1200 / 2200 Hz) -- true with the squelch
    # open too -- or it is well above the quiet between transmissions.
    AFSK_SHARE = 0.45
    LOUD_DB = 8.0
    BUSY_HOLD_S = 0.4

    def _note_activity(self, x):
        if len(x) < 256:
            return
        now = self._now()
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        f = np.fft.rfftfreq(len(x), 1.0 / 48000)
        band = spec[(f >= 300) & (f <= 3000)].sum() + 1e-12
        tones = spec[((f >= 1050) & (f <= 1350)) | ((f >= 2050) & (f <= 2350))].sum()
        if self._dw_centre:        # v0.9.255: a 2400 packet is a busy channel too
            lo, hi = afsk.tones_for(2400, float(self._dw_centre))
            t24 = spec[((f >= lo - 150) & (f <= lo + 150)) | ((f >= hi - 150) & (f <= hi + 150))].sum()
            tones = max(tones, t24)
        rms = float(np.sqrt(np.mean(x * x))) + 1e-9
        floor = getattr(self, "_quiet_rms", rms)
        # the quiet level: follows a drop at once, a rise only slowly
        self._quiet_rms = rms if rms < floor else floor * 1.002
        is_afsk = tones / band > self.AFSK_SHARE and rms > 1e-4
        loud = 20 * np.log10(rms / max(floor, 1e-9)) > self.LOUD_DB and rms > 0.003
        if is_afsk or loud:
            self._busy_until = now + self.BUSY_HOLD_S

    def channel_busy(self) -> bool:
        return self._now() < getattr(self, "_busy_until", 0.0) or \
            self._now() - getattr(self, "_last_rx_t", -1e9) < 0.5

    def _kiss_loop(self):
        reader = afsk.KissReader()
        while not self._stop.is_set():
            try:
                s = socket.create_connection(("127.0.0.1", int(self.cfg["kiss_port"])), timeout=2)
            except OSError:
                if self._proc is not None and self._proc.poll() is not None:
                    # v0.9.259: quit at once -- most likely its port was taken in
                    # the same moment (both radios' copies starting with Windows)
                    if self._now() - getattr(self, "_dw_started", 0) < 20 and getattr(self, "_dw_retries", 0) < 3:
                        self._dw_retries = getattr(self, "_dw_retries", 0) + 1
                        self.status = "starting"
                        threading.Thread(target=self._start_again, daemon=True).start()
                        return
                    self.status = "Direwolf stopped"
                    self._log("APRS: Direwolf stopped -- see aprs/direwolf.log in SARA FM's folder.")
                    return
                time.sleep(1)
                continue
            self.status = "listening"
            s.settimeout(1.0)
            try:
                while not self._stop.is_set():
                    try:
                        d = s.recv(4096)
                    except socket.timeout:
                        continue
                    if not d:
                        break
                    for port, cmd, f in reader.feed_all(d):
                        if cmd != 0 or not f:
                            continue
                        self._last_rx_t = self._now()       # any packet: the channel was busy
                        p = self.packet
                        if p is not None:
                            try:
                                p.on_frame(port, f)
                            except Exception as e:
                                self._log(f"Packet: could not pass on a frame: {e}")
                        if port != 0 or not self.cfg.get("enabled"):
                            continue
                        try:
                            self.on_frame(f)
                        except Exception as e:
                            self._log(f"APRS: could not read a packet: {e}")
            except OSError:
                pass
            finally:
                try:
                    s.close()
                except OSError:
                    pass

    # ── receiving ──
    def on_frame(self, frame: bytes):
        p = afsk.parse_frame(frame)
        if p is None:
            return
        now = self._now()
        self._last_rx_t = now
        me = self.mycall()
        src, info = p["src"], p["info"]
        path = ",".join(p["path"])
        if same_station(src, me):
            self._own_echo(p)
            return
        via = ""
        tp = third_party(info)
        if tp is not None:                       # v0.9.249: unwrap what an igate brought in
            via = src
            src, dest_in, inner_path, info = tp
            p = {"src": src, "dest": dest_in, "path": inner_path, "info": info}
            path = ",".join(inner_path) + f" (internet, via {via})"
            if same_station(src, me):
                return
        try:
            shown = info.decode("latin-1", errors="replace").strip()
        except Exception:
            shown = ""
        self._log(f"APRS RX {src}" + (f" via {via}" if via else "") + f": {shown[:80]}")
        with self._lock:
            h = self.heard.setdefault(src, {"call": src, "count": 0})
            h["count"] += 1
            h["t"] = now
            h["path"] = path
            h["direct"] = not via and not any(x.endswith("*") for x in p["path"])
            pos = parse_position(info, p["dest"])
            if pos:
                h["lat"], h["lon"], h["symbol"], h["comment"] = pos[0], pos[1], pos[2], pos[3][:60]
            if len(self.heard) > HEARD_MAX:
                old = min(self.heard.values(), key=lambda x: x.get("t", 0))
                self.heard.pop(old["call"], None)
        m = parse_message(info)
        if m is None:
            return
        to, text, num = m
        if not same_station(to, me):
            return
        if text.startswith(("ack", "rej")) and num is None:
            self._got_ack(src, text[3:].strip()[:5], text.startswith("rej"))
            return
        if num:
            self._queue_tx(fmt_message(src, "ack" + num), why=f"ack to {src}")
            key = (src.upper(), num)
            with self._lock:
                if now - self._seen.get(key, -1e9) < DUP_WINDOW_S:
                    return                       # a digipeated copy: acked again, shown once
                self._seen[key] = now
        with self._lock:
            self.msgs.append({"dir": "in", "peer": src, "text": text, "num": num, "t": now,
                              "state": "received"})
            del self.msgs[:-MSG_MAX]
            self.unread += 1
            self.events["msg"] += 1
        self._log(f"APRS message from {src}: {text}")

    def _got_ack(self, src: str, num: str, rejected: bool):
        with self._lock:
            for m in reversed(self.msgs):
                if m["dir"] == "out" and m.get("num") == num and same_station(m["peer"], src):
                    if m["state"] not in ("acked", "rejected"):
                        m["state"] = "rejected" if rejected else "acked"
                        if not rejected:
                            self.events["ack"] += 1
                        self._log(f"APRS: {src} {'rejected' if rejected else 'got'} your message "
                                  f"\"{m['text'][:30]}\".")
                    return

    def _own_echo(self, p):
        """Our own packet heard back: through a digipeater means it got out."""
        if not any(x.endswith("*") for x in p["path"]):
            return
        m = parse_message(p["info"])
        with self._lock:
            if m and m[2]:
                for x in reversed(self.msgs):
                    if x["dir"] == "out" and x.get("num") == m[2] and x["state"] == "sent":
                        x["state"] = "digipeated"
                        break
            by = next((c.rstrip("*") for c in p["path"] if c.endswith("*") and "WIDE" not in c.upper()), "") \
                or next((c.rstrip("*") for c in reversed(p["path"]) if c.endswith("*")), "")
            key = bytes(p["info"])
            fresh = self._now() - getattr(self, "_digi_seen", {}).get(key, -1e9) > 20.0
            self._digi_seen = {k: t for k, t in getattr(self, "_digi_seen", {}).items()
                               if self._now() - t < 300}
            self._digi_seen[key] = self._now()
            self.last_digi = {"t": self._now(), "by": by}
            if fresh:                         # one beep per packet, not one per digipeater copy
                self.events["digi"] += 1
        if fresh:
            self._log(f"APRS: heard back through {by or 'a digipeater'} -- your packet got out.")

    # ── sending ──
    def send_message(self, to: str, text: str) -> str:
        to = str(to).strip().upper()
        text = " ".join(str(text).split())
        try:
            afsk.split_call(to)
        except ValueError:
            return "To: a callsign, like DX1PRD-1"
        if not text:
            return "nothing to send"
        if len(text) > MAX_TEXT:
            return f"at most {MAX_TEXT} characters in one APRS message"
        if any(c in text for c in "|~{"):
            return "APRS messages can't carry | ~ or {"
        with self._lock:
            self._num = self._num % 999 + 1
            num = str(self._num)
            m = {"dir": "out", "peer": to, "text": text, "num": num, "t": self._now(),
                 "state": "waiting", "tries": 0, "next": self._now()}
            self.msgs.append(m)
            del self.msgs[:-MSG_MAX]
        self._tx_event.set()
        return ""

    def beacon_now(self, lat=None, lon=None) -> str:
        """v0.9.254: the position typed or tapped in, if given, is saved first
        (DW1IRF: the boxes showed grey example numbers, which aren't a
        position, so 'Send position now' kept refusing)."""
        if lat not in (None, "") and lon not in (None, ""):
            err = self.set(lat=lat, lon=lon)
            if err:
                return err
        if self.cfg.get("lat") is None or self.cfg.get("lon") is None:
            return ("no position saved yet -- tap your location on the map (or type latitude and "
                    "longitude), then press Send position now again")
        if not self.running():
            return "APRS is not running -- switch it on and press Start"
        self._queue_tx(self._position_info(), why="position beacon")
        self.next_beacon = self._now() + 60 * int(self.cfg["interval_min"])
        return ""

    def _position_info(self) -> str:
        return fmt_position(self.cfg["lat"], self.cfg["lon"], self.cfg["symbol"], self.cfg["comment"])

    def _queue_tx(self, info: str, why: str = "", msg=None):
        with self._lock:
            self._tx_q.append((info, why, msg))
        self._tx_event.set()

    def _timer_loop(self):
        while not self._stop.wait(1.0):
            self.tick()

    def tick(self):
        now = self._now()
        with self._lock:
            due = [x for x in self._later if x[0] <= now]
            self._later = [x for x in self._later if x[0] > now]
            for _, info, why in due:
                self._tx_q.append((info, why, None))
            if due:
                self._tx_event.set()
            for m in self.msgs:
                if m["dir"] != "out" or m["state"] not in ("waiting", "sent", "digipeated"):
                    continue
                if now < m.get("next", 0):
                    continue
                if m["tries"] > len(RETRY_S):
                    m["state"] = "no ack"
                    self._log(f"APRS: no ack from {m['peer']} for \"{m['text'][:30]}\" after "
                              f"{m['tries']} tries -- given up.")
                    continue
                m["next"] = now + RETRY_S[min(m["tries"], len(RETRY_S) - 1)]
                m["tries"] += 1
                self._tx_q.append((fmt_message(m["peer"], m["text"], m["num"]),
                                   f"message to {m['peer']} (try {m['tries']})", m))
                self._tx_event.set()
        if (self.cfg.get("enabled") and self.cfg.get("beacon") and self.cfg.get("lat") is not None
                and self.cfg.get("lon") is not None and now >= self.next_beacon):
            self.next_beacon = now + 60 * int(self.cfg["interval_min"])
            self._queue_tx(self._position_info(), why="position beacon")

    def _tx_loop(self):
        while not self._stop.is_set():
            self._tx_event.wait(1.0)
            self._tx_event.clear()
            while not self._stop.is_set():
                with self._lock:
                    if not self._tx_q:
                        break
                    info, why, msg = self._tx_q.pop(0)
                self._send_now(info, why, msg)

    def _send_now(self, info: str, why: str, msg=None) -> bool:
        try:
            path = [p.strip() for p in str(self.cfg.get("path") or "").split(",") if p.strip()]
            frame = afsk.ui_frame(self.mycall(), TOCALL, path, info)
        except ValueError as e:
            self._log(f"APRS: not sent ({e}).")
            return False
        k = 10 ** (float(self.cfg.get("tx_level_db", 6.0)) / 20.0)
        def make(lead_ms, amp, tail_ms=150.0):
            tail_flags = max(3, int(round(float(tail_ms) / 1000.0 * afsk.BAUD / 8)))
            return afsk.modulate(frame, lead_ms=max(150.0, lead_ms), tail_flags=tail_flags,
                                 amplitude=min(0.95, amp * k))
        try:
            ok = bool(self._transmit(make))
        except Exception as e:
            self._log(f"APRS: not sent -- {e}")
            ok = False
        if ok:
            self._log(f"APRS TX {why}: {info}")
            if msg is not None:
                with self._lock:
                    if msg["state"] == "waiting":
                        msg["state"] = "sent"
        elif msg is not None:
            self._log(f"APRS: {why} not sent -- no clear channel; the next try is on its way.")
        else:
            # v0.9.250: acks and beacons have no retry of their own -- give them one
            # (DW1IRF: two dropped acks made the bot send the same message 3 times)
            n = getattr(self, "_resends", {}).get(info, 0) + 1
            self._resends = getattr(self, "_resends", {})
            if n <= RESEND_MAX:
                self._resends[info] = n
                with self._lock:
                    self._later.append((self._now() + RESEND_S, info, why))
                self._log(f"APRS: {why} not sent -- no clear channel; again in {RESEND_S:.0f} s.")
            else:
                self._resends.pop(info, None)
                self._log(f"APRS: {why} not sent after {RESEND_MAX} tries -- the channel never came clear.")
        if ok:
            getattr(self, "_resends", {}).pop(info, None)
        return ok

    # ── for the pages ──
    def mark_read(self):
        self.unread = 0

    def snapshot(self) -> dict:
        now = self._now()
        lat, lon = self.cfg.get("lat"), self.cfg.get("lon")
        with self._lock:
            heard = []
            for h in sorted(self.heard.values(), key=lambda x: -x.get("t", 0)):
                e = {"call": h["call"], "ago": int(now - h.get("t", now)), "count": h["count"],
                     "path": h.get("path", ""), "direct": h.get("direct", False),
                     "comment": h.get("comment", ""), "sym": h.get("symbol", "")}
                if h.get("lat") is not None:
                    e["lat"], e["lon"] = round(h["lat"], 4), round(h["lon"], 4)
                    if lat is not None and lon is not None:
                        e["km"] = round(distance_km(lat, lon, h["lat"], h["lon"]), 1)
                        e["deg"] = int(round(bearing_deg(lat, lon, h["lat"], h["lon"])))
                heard.append(e)
            msgs = [{"dir": m["dir"], "peer": m["peer"], "text": m["text"],
                     "ago": int(now - m["t"]), "state": m["state"]} for m in self.msgs[-100:]]
        cfg = {k: self.cfg[k] for k in ("enabled", "callsign", "path", "beacon", "lat", "lon",
                                        "symbol", "comment", "interval_min", "tx_level_db", "sounds", "map_icons")}
        nb = int(self.next_beacon - now) if self.cfg.get("beacon") and self.running() else None
        ld = getattr(self, "last_digi", None)
        return {"cfg": cfg, "mycall": self.mycall(), "status": self.status,
                "events": dict(self.events),
                "last_digi": ({"by": ld["by"], "ago": int(now - ld["t"])} if ld else None),
                "running": self.running(), "unread": self.unread, "msgs": msgs,
                "heard": heard[:60], "next_beacon_s": nb}
